"""Tests for stale-only app live-data recovery and its readback."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.insnrg import InsnrgPoolDataUpdateCoordinator
from custom_components.insnrg.call_api import (
    InsnrgPool, LiveDataResult, LOGIN_URL, SYSTEM_COMMAND_URL,
)
from custom_components.insnrg.const import (
    CONF_AUTO_STALE_RECOVERY, CONF_RECOVERY_COOLDOWN, CONF_STALE_MINUTES, CONF_STALE_RECOVERY,
    CONF_SYSTEM_ID, LAST_MESSAGE_KEY,
)
from custom_components.insnrg.exceptions import InsnrgPoolError


@pytest.fixture(autouse=True)
def skip_readback_delay(monkeypatch):
    """Keep recovery tests fast without changing the production delay."""
    monkeypatch.setattr("custom_components.insnrg.RECOVERY_READBACK_DELAY", 0)


@pytest.fixture(autouse=True)
def clean_up_stale_timers(monkeypatch):
    """Clean up coordinators created with a mock config entry."""
    coordinators = []
    original = InsnrgPoolDataUpdateCoordinator.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        coordinators.append(self)

    monkeypatch.setattr(InsnrgPoolDataUpdateCoordinator, "__init__", init)
    yield
    for coordinator in coordinators:
        coordinator._stop_stale_checks()


def response(status, payload):
    result = MagicMock(status=status)
    result.json = AsyncMock(return_value=payload)
    return result


def coordinator_for(hass, options):
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
    entry.options = options
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession"):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    coordinator.insnrg_pool.request_live_data = AsyncMock(return_value=True)
    return coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["alpha", "another-system"])
async def test_deadline_reads_cloud_then_recovers_only_if_still_stale(hass, system):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: system, CONF_STALE_MINUTES: 1,
    })
    hass.async_create_task.side_effect = asyncio.create_task
    almost_stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(seconds=59.9)}
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=2)}
    fresh = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(
        side_effect=[almost_stale, stale, fresh]
    )
    coordinator.insnrg_pool.select_system = MagicMock()
    finished = asyncio.Event()

    async def refresh():
        coordinator.data = await coordinator._async_update_data()
        finished.set()

    coordinator.async_refresh = refresh
    await coordinator._async_update_data()
    await asyncio.wait_for(finished.wait(), 2)
    assert coordinator.data == fresh
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 3
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    assert coordinator.insnrg_pool.select_system.call_args.args == (system,)
    assert coordinator._stale_check is not None


@pytest.mark.asyncio
async def test_deadline_new_cloud_message_avoids_recovery(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_STALE_MINUTES: 1,
    })
    hass.async_create_task.side_effect = asyncio.create_task
    old = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(seconds=59.9)}
    new = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=[old, new])
    finished = asyncio.Event()

    async def refresh():
        coordinator.data = await coordinator._async_update_data()
        finished.set()

    coordinator.async_refresh = refresh
    await coordinator._async_update_data()
    await asyncio.wait_for(finished.wait(), 2)
    assert coordinator.data == new
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()
    assert coordinator._stale_check is not None


@pytest.mark.asyncio
async def test_new_poll_replaces_old_message_deadline(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_STALE_MINUTES: 1,
    })
    old = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(seconds=45)}
    new = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=[old, new])
    await coordinator._async_update_data()
    first_handle = coordinator._stale_check
    await coordinator._async_update_data()
    assert first_handle.cancelled()
    assert coordinator._stale_check.when() - first_handle.when() > 40
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_stale_deadline_does_not_loop_on_unchanged_data(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)
    await coordinator._async_update_data()
    assert coordinator._stale_check is None
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", [None, "bad", datetime(2020, 1, 1)])
async def test_unknown_timestamp_does_not_schedule_deadline(hass, timestamp):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    coordinator._schedule_stale_check({LAST_MESSAGE_KEY: timestamp})
    assert coordinator._stale_check is None


@pytest.mark.asyncio
async def test_options_reschedule_and_disabling_cancels_deadline(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_STALE_MINUTES: 5,
    })
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator._schedule_stale_check(coordinator.data)
    old = coordinator._stale_check
    coordinator.entry.options[CONF_STALE_MINUTES] = 2
    await coordinator.async_options_updated(hass, coordinator.entry)
    assert old.cancelled()
    assert 110 < coordinator._stale_check.when() - asyncio.get_running_loop().time() <= 120
    new = coordinator._stale_check
    coordinator.entry.options[CONF_AUTO_STALE_RECOVERY] = False
    await coordinator.async_options_updated(hass, coordinator.entry)
    assert new.cancelled()
    assert coordinator._stale_check is None


@pytest.mark.asyncio
async def test_unload_cancels_deadline_and_prevents_rescheduling(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator._schedule_stale_check(data)
    handle = coordinator._stale_check
    coordinator._stop_stale_checks()
    assert handle.cancelled()
    coordinator._schedule_stale_check(data)
    assert coordinator._stale_check is None


@pytest.mark.asyncio
async def test_changed_system_invalidates_deadline(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "first",
    })
    data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator._schedule_stale_check(data)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.async_set_updated_data = MagicMock()
    handle = coordinator._stale_check
    await coordinator.async_select_system("second")
    assert handle.cancelled()
    assert coordinator._stale_check is None
    hass.async_create_task.assert_not_called()


@pytest.mark.asyncio
async def test_options_enable_schedules_one_check_for_already_stale_data(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1)}
    coordinator.entry.options[CONF_AUTO_STALE_RECOVERY] = True
    await coordinator.async_options_updated(hass, coordinator.entry)
    assert coordinator._stale_check is not None
    assert coordinator._stale_check.when() - asyncio.get_running_loop().time() <= 0.01
    coordinator._stop_stale_checks()


@pytest.mark.asyncio
async def test_failed_deadline_read_does_not_request_or_reschedule(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_STALE_MINUTES: 1,
    })
    hass.async_create_task.side_effect = asyncio.create_task
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=[
        {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(seconds=59.9)},
        InsnrgPoolError(500, "Server error"),
    ])
    finished = asyncio.Event()

    async def refresh():
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        finished.set()

    coordinator.async_refresh = refresh
    await coordinator._async_update_data()
    await asyncio.wait_for(finished.wait(), 2)
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()
    assert coordinator._stale_check is None


@pytest.mark.asyncio
async def test_disabling_auto_during_request_invalidates_automatic_guard(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })

    async def request(still_current):
        assert still_current()
        coordinator.entry.options[CONF_AUTO_STALE_RECOVERY] = False
        assert not still_current()
        return False

    coordinator.insnrg_pool.request_live_data.side_effect = request
    await coordinator._async_update_data()
    assert coordinator._stale_check is None


@pytest.mark.asyncio
@pytest.mark.parametrize("options,age,expected", [
    ({}, 20, 0),
    ({CONF_STALE_RECOVERY: True}, 1, 0),
    ({CONF_STALE_RECOVERY: True}, 6, 1),
    ({CONF_STALE_RECOVERY: True, CONF_STALE_MINUTES: 20}, 6, 0),
])
async def test_requested_refresh_only_when_stale(hass, options, age, expected):
    coordinator = coordinator_for(hass, options)
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=age),
    })
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)):
        await coordinator.async_request_refresh()
    assert coordinator.insnrg_pool.request_live_data.await_count == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", [None, "2020-01-01", datetime(2020, 1, 1)])
async def test_unknown_timestamp_never_requests_data(hass, timestamp):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={LAST_MESSAGE_KEY: timestamp})
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)):
        await coordinator.async_request_refresh()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_cooldown_prevents_concurrent_retries(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)):
        await asyncio.gather(coordinator.async_request_refresh(), coordinator.async_request_refresh())
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_regular_poll_does_not_request_live_data(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    await coordinator._async_update_data()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("options", "age", "expected"), [
    ({CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True}, 6, 1),
    ({CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True}, 1, 0),
    ({CONF_STALE_RECOVERY: True}, 60, 0),
    ({CONF_AUTO_STALE_RECOVERY: True}, 60, 0),
    ({CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
      CONF_STALE_MINUTES: 20}, 6, 0),
])
async def test_poll_recovery_requires_opt_in_and_stale_read(hass, options, age, expected):
    coordinator = coordinator_for(hass, options)
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=age),
    })
    await coordinator._async_update_data()
    assert coordinator.insnrg_pool.request_live_data.await_count == expected
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 1 + expected


@pytest.mark.asyncio
async def test_successful_recovery_reads_new_data_without_another_request(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "system-a",
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    fresh = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=[stale, fresh])

    assert await coordinator._async_update_data() == fresh
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 2
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("readback", [
    None,
    "bad timestamp",
    datetime(2000, 1, 1, tzinfo=timezone.utc),
])
async def test_unusable_recovery_readback_keeps_successful_data(hass, readback):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(
        side_effect=[stale, {LAST_MESSAGE_KEY: readback}]
    )
    assert await coordinator._async_update_data() == stale
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    InsnrgPoolError(500, "Server error"), ClientError("network error"), TimeoutError(),
])
async def test_failed_recovery_readback_keeps_successful_data(hass, error):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=[stale, error])
    assert await coordinator._async_update_data() == stale
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_recovery_does_not_read_back(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)
    coordinator.insnrg_pool.request_live_data.return_value = False
    assert await coordinator._async_update_data() == stale
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [
    LiveDataResult.ACCEPTED, LiveDataResult.PARTIAL, LiveDataResult.DELIVERY_UNKNOWN,
])
async def test_changed_system_during_recovery_does_not_read_back(hass, outcome):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "system-a",
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)

    async def change_system(_still_current):
        coordinator._system_revision += 1
        coordinator.entry.options[CONF_SYSTEM_ID] = "system-b"
        return outcome

    coordinator.insnrg_pool.request_live_data.side_effect = change_system
    result = await coordinator._async_update_data()
    assert result[LAST_MESSAGE_KEY] is None
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_changed_system_during_readback_clears_old_data(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "system-a",
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    fresh = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    first_read, readback_started, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def read_data():
        if not first_read.is_set():
            first_read.set()
            return stale
        readback_started.set()
        await finish.wait()
        return fresh

    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(side_effect=read_data)
    task = asyncio.create_task(coordinator._async_update_data())
    await asyncio.wait_for(readback_started.wait(), timeout=1)
    coordinator._system_revision += 1
    coordinator.entry.options[CONF_SYSTEM_ID] = "system-b"
    finish.set()
    assert (await task)[LAST_MESSAGE_KEY] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [
    LiveDataResult.ACCEPTED, LiveDataResult.PARTIAL, LiveDataResult.DELIVERY_UNKNOWN,
])
async def test_disabling_recovery_skips_readback(hass, outcome):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)

    async def disable_recovery(_still_current):
        coordinator.entry.options[CONF_STALE_RECOVERY] = False
        return outcome

    coordinator.insnrg_pool.request_live_data.side_effect = disable_recovery
    assert await coordinator._async_update_data() == stale
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_poll_recovery_respects_cooldown_after_failure(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "system-b",
    })
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    coordinator.insnrg_pool.request_live_data.return_value = False
    with patch("custom_components.insnrg.monotonic", side_effect=[100, 399, 400]):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        await coordinator._async_update_data()
    assert coordinator.insnrg_pool.request_live_data.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("options", "boundary"), [
    ({}, 300),
    ({CONF_RECOVERY_COOLDOWN: 2}, 120),
    ({CONF_RECOVERY_COOLDOWN: 7}, 420),
])
async def test_recovery_cooldown_is_per_entry_and_includes_failures(hass, options, boundary):
    coordinator = coordinator_for(hass, {
        **options, CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    coordinator.insnrg_pool.request_live_data.return_value = False
    with patch("custom_components.insnrg.monotonic", side_effect=[1000, 1000 + boundary - 1, 1000 + boundary]):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        await coordinator._async_update_data()
    assert coordinator.insnrg_pool.request_live_data.await_count == 2


@pytest.mark.asyncio
async def test_cooldown_change_uses_time_since_existing_attempt(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    coordinator.insnrg_pool.request_live_data.return_value = False
    with patch("custom_components.insnrg.monotonic", side_effect=[1000, 1120, 1120]):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        assert coordinator.insnrg_pool.request_live_data.await_count == 1
        coordinator.entry.options[CONF_RECOVERY_COOLDOWN] = 2
        await coordinator._async_update_data()
    assert coordinator.insnrg_pool.request_live_data.await_count == 2


@pytest.mark.asyncio
async def test_failed_poll_never_recovers_from_cached_data(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(
        side_effect=InsnrgPoolError(500, "Server error")
    )
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("device_types", "selected", "devices", "expected"), [
    ({"chlorinator"}, None, [{"serial": "one"}], [("chlorinator", "GET_LIVE_DATA")]),
    ({"expansion"}, "two", [{"serial": "one"}, {"serial": "two"}],
     [("expansion", "GET_LIVE_DATA_EXP")]),
    ({"chlorinator", "expansion"}, "two", [{"serial": "one"}, {"serial": "two"}],
     [("chlorinator", "GET_LIVE_DATA"), ("expansion", "GET_LIVE_DATA_EXP")]),
    ({"chlorinator"}, None, [{"serial": "one"}, {"serial": "two"}], []),
    (set(), None, [{"serial": "one"}], []),
])
async def test_request_targets_only_selected_system_and_observed_types(
    device_types, selected, devices, expected
):
    session = MagicMock()
    session.post = AsyncMock(return_value=response(200, {
        "devices": devices, "auth": {"idToken": "token"},
    }))
    pool = InsnrgPool(session, "user", "password", system_id=selected)
    pool._live_system_id = selected or "one"
    pool._live_device_types = device_types

    await pool.request_live_data(lambda: True)

    commands = [
        call.kwargs["json"] for call in session.post.await_args_list
        if call.args[0] == SYSTEM_COMMAND_URL
    ]
    assert [(c["deviceType"], c["payloads"][0]["cmd"]) for c in commands] == expected
    assert all(c["systemId"] == (selected or "one") for c in commands)
    assert all(c["payloads"][0]["valArgument"] == [""] for c in commands)
    assert all(call.args[0] in (LOGIN_URL, SYSTEM_COMMAND_URL) for call in session.post.await_args_list)


@pytest.mark.asyncio
async def test_changed_selection_prevents_sending_after_login():
    session = MagicMock()
    session.post = AsyncMock(return_value=response(200, {
        "devices": [{"serial": "one"}], "auth": {"idToken": "token"},
    }))
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator"}
    current = iter([True, False])
    assert not await pool.request_live_data(lambda: next(current))
    assert session.post.await_count == 1


@pytest.mark.asyncio
async def test_changed_selection_stops_remaining_requests():
    session = MagicMock()
    session.post = AsyncMock(return_value=response(200, {
        "devices": [{"serial": "one"}], "auth": {"idToken": "token"},
    }))
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator", "expansion"}
    current = iter([True, True, True, False])
    assert not await pool.request_live_data(lambda: next(current))
    assert session.post.await_count == 2
    assert session.post.await_args_list[-1].kwargs["json"]["payloads"][0]["cmd"] == "GET_LIVE_DATA"


@pytest.mark.asyncio
async def test_network_failure_does_not_raise():
    session = MagicMock()
    session.post = AsyncMock(side_effect=ClientError("network error"))
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator"}
    assert not await pool.request_live_data(lambda: True)


@pytest.mark.asyncio
async def test_invalid_login_response_does_not_raise():
    session = MagicMock()
    session.post = AsyncMock(return_value=response(200, []))
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator"}
    assert not await pool.request_live_data(lambda: True)


@pytest.mark.asyncio
async def test_command_http_failure_is_reported():
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        response(200, {"devices": [{"serial": "one"}], "auth": {"idToken": "token"}}),
        response(503, {}),
    ])
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator"}
    assert not await pool.request_live_data(lambda: True)
    assert session.post.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "during_command", "expected", "outcome"), [
    (TimeoutError("secret-password"), False, "login timed out", LiveDataResult.FAILED),
    (TimeoutError("secret-password"), True, "chlorinator live-data request timed out",
     LiveDataResult.DELIVERY_UNKNOWN),
    (ClientError("secret-password"), False, "login failed due to a network error",
     LiveDataResult.FAILED),
    (OSError("secret-password"), True, "chlorinator live-data request failed due to a network error",
     LiveDataResult.DELIVERY_UNKNOWN),
    (ValueError("secret-password"), False, "login failed due to an invalid response",
     LiveDataResult.FAILED),
])
async def test_recovery_error_logs_stage_without_sensitive_details(
    caplog, failure, during_command, expected, outcome
):
    login = response(200, {
        "devices": [{"serial": "secret-system"}], "auth": {"idToken": "secret-token"},
    })
    session = MagicMock()
    session.post = AsyncMock(side_effect=[login, failure] if during_command else [failure])
    pool = InsnrgPool(session, "secret-user", "secret-password", system_id="secret-system")
    pool._live_system_id = "secret-system"
    pool._live_device_types = {"chlorinator"}
    assert await pool.request_live_data(lambda: True) == outcome
    assert expected in caplog.text
    for value in ("secret-user", "secret-password", "secret-system", "secret-token"):
        assert value not in caplog.text
    assert session.post.await_count == (2 if during_command else 1)


@pytest.mark.asyncio
async def test_recovery_partial_acceptance_is_reported_without_retry(caplog):
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        response(200, {"devices": [{"serial": "one"}], "auth": {"idToken": "token"}}),
        response(200, {}),
        response(503, {}),
    ])
    pool = InsnrgPool(session, "user", "password", system_id="one")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator", "expansion"}
    assert await pool.request_live_data(lambda: True) == LiveDataResult.PARTIAL
    assert "expansion live-data request failed: HTTP 503" in caplog.text
    assert "recovery was incomplete; 1 request(s) accepted" in caplog.text
    assert session.post.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["alpha", "another-system"])
@pytest.mark.parametrize(("command_results", "expect_readback", "expected_log"), [
    ([response(200, {}), TimeoutError()], True, "delivery unknown"),
    ([TimeoutError()], True, "delivery unknown"),
    ([OSError()], True, "delivery unknown"),
    ([response(200, {}), response(503, {})], True, "partially accepted"),
    ([response(503, {}), response(503, {})], False, "Unable to request"),
])
async def test_recovery_outcomes_control_readback_without_retry(
    hass, caplog, system, command_results, expect_readback, expected_log
):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: system,
    })
    pool = coordinator.insnrg_pool
    pool.request_live_data = InsnrgPool.request_live_data.__get__(pool)
    pool._live_system_id = system
    pool._live_device_types = {"chlorinator", "expansion"}
    pool._session = MagicMock()
    pool._session.post = AsyncMock(side_effect=[
        response(200, {"devices": [{"serial": system}], "auth": {"idToken": "token"}}),
        *command_results,
    ])
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    fresh = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    pool.get_insnrg_pool_data = AsyncMock(side_effect=[stale, fresh] if expect_readback else [stale])

    assert await coordinator._async_update_data() == (fresh if expect_readback else stale)
    assert pool.get_insnrg_pool_data.await_count == (2 if expect_readback else 1)
    assert pool._session.post.await_count == 1 + len(command_results)
    assert expected_log in caplog.text


@pytest.mark.asyncio
async def test_automatic_recovery_disabled_during_uncertain_request_skips_readback(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)

    async def disable_automatic(_still_current):
        coordinator.entry.options[CONF_AUTO_STALE_RECOVERY] = False
        return LiveDataResult.DELIVERY_UNKNOWN

    coordinator.insnrg_pool.request_live_data.side_effect = disable_automatic
    assert await coordinator._async_update_data() == stale
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [LiveDataResult.PARTIAL, LiveDataResult.DELIVERY_UNKNOWN])
async def test_partial_or_uncertain_recovery_obeys_cooldown(hass, outcome):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_RECOVERY_COOLDOWN: 2,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)
    coordinator.insnrg_pool.request_live_data.return_value = outcome
    with patch("custom_components.insnrg.monotonic", side_effect=[1000, 1119, 1120]):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        await coordinator._async_update_data()
    assert coordinator.insnrg_pool.request_live_data.await_count == 2
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 5


@pytest.mark.asyncio
@pytest.mark.parametrize(("system", "types", "current", "expected"), [
    (None, {"chlorinator"}, True, "no verified system"),
    ("one", set(), True, "no observed supported device types"),
    ("one", {"chlorinator"}, False, "selection or recovery setting changed"),
])
async def test_recovery_safety_skip_reason_has_no_cloud_request(
    caplog, system, types, current, expected
):
    session = MagicMock()
    session.post = AsyncMock()
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = system
    pool._live_device_types = types
    assert not await pool.request_live_data(lambda: current)
    assert expected in caplog.text
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_login_http_error_is_reported(caplog):
    session = MagicMock()
    session.post = AsyncMock(return_value=response(401, {}))
    pool = InsnrgPool(session, "user", "password")
    pool._live_system_id = "one"
    pool._live_device_types = {"chlorinator"}
    assert not await pool.request_live_data(lambda: True)
    assert "live-data login failed: HTTP 401" in caplog.text
    session.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_observed_system_never_calls_cloud():
    session = MagicMock()
    session.post = AsyncMock()
    pool = InsnrgPool(session, "user", "password")
    pool._live_device_types = {"chlorinator"}
    assert not await pool.request_live_data(lambda: True)
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_discovered_device_types_are_cleared_after_failed_read():
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        response(200, {"data": [
            {"deviceType": "chlorinator", "updatedAt": "2026-01-01T00:00:00Z"},
            {"deviceType": "expansion", "updatedAt": "bad"},
            {"deviceType": "unknown", "updatedAt": "2026-01-01T00:00:00Z"},
        ]}),
        response(500, {}),
    ])
    pool = InsnrgPool(session, "user", "password")
    login = {"devices": [{"serial": "one"}], "auth": {"idToken": "token"}}
    assert await pool._get_last_message_received(login) is not None
    assert pool._live_system_id == "one"
    assert pool._live_device_types == {"chlorinator"}
    assert await pool._get_last_message_received(login) is None
    assert pool._live_system_id is None
    assert pool._live_device_types == set()


@pytest.mark.asyncio
async def test_failed_attempt_is_also_rate_limited(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True, CONF_SYSTEM_ID: "system-b"})
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    coordinator.insnrg_pool.request_live_data.return_value = False
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)):
        await coordinator.async_request_refresh()
        await coordinator.async_request_refresh()
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_debounced_request_waits_for_new_cloud_read(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc),
    })
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new_callable=AsyncMock):
        await coordinator.async_request_refresh()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()
    await coordinator._async_update_data()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_cloud_read_does_not_use_old_timestamp(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(
        side_effect=InsnrgPoolError(500, "Server error")
    )
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)):
        with pytest.raises(UpdateFailed):
            await coordinator.async_request_refresh()
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_cooldown_expires_for_a_later_explicit_request(hass):
    coordinator = coordinator_for(hass, {CONF_STALE_RECOVERY: True})
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={
        LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(hours=1),
    })
    with patch("homeassistant.helpers.update_coordinator.DataUpdateCoordinator.async_request_refresh", new=AsyncMock(side_effect=coordinator._async_update_data)), patch(
        "custom_components.insnrg.monotonic", side_effect=[100, 399, 400]
    ):
        await coordinator.async_request_refresh()
        await coordinator.async_request_refresh()
        await coordinator.async_request_refresh()
    assert coordinator.insnrg_pool.request_live_data.await_count == 2
