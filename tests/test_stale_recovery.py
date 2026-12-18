"""Tests for stale-only app live-data recovery and its readback."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.insnrg import InsnrgPoolDataUpdateCoordinator
from custom_components.insnrg.call_api import InsnrgPool, LOGIN_URL, SYSTEM_COMMAND_URL
from custom_components.insnrg.const import (
    CONF_AUTO_STALE_RECOVERY, CONF_STALE_MINUTES, CONF_STALE_RECOVERY,
    CONF_SYSTEM_ID, LAST_MESSAGE_KEY,
)
from custom_components.insnrg.exceptions import InsnrgPoolError


@pytest.fixture(autouse=True)
def skip_readback_delay(monkeypatch):
    """Keep recovery tests fast without changing the production delay."""
    monkeypatch.setattr("custom_components.insnrg.RECOVERY_READBACK_DELAY", 0)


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
async def test_changed_system_during_recovery_does_not_read_back(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
        CONF_SYSTEM_ID: "system-a",
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)

    async def change_system(_still_current):
        coordinator._system_revision += 1
        coordinator.entry.options[CONF_SYSTEM_ID] = "system-b"
        return True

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
async def test_disabling_recovery_skips_readback(hass):
    coordinator = coordinator_for(hass, {
        CONF_STALE_RECOVERY: True, CONF_AUTO_STALE_RECOVERY: True,
    })
    stale = {LAST_MESSAGE_KEY: datetime.now(timezone.utc) - timedelta(minutes=6)}
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value=stale)

    async def disable_recovery(_still_current):
        coordinator.entry.options[CONF_STALE_RECOVERY] = False
        return True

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
