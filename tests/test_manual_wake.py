"""Tests for the manual live-data request."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.exceptions import HomeAssistantError

from custom_components.insnrg import InsnrgPoolDataUpdateCoordinator
from custom_components.insnrg.button import InsnrgWakeButton, async_setup_entry
from custom_components.insnrg.call_api import LiveDataResult
from custom_components.insnrg.const import CONF_SYSTEM_ID, DOMAIN, LAST_MESSAGE_KEY


@pytest.fixture(autouse=True)
def skip_readback_delay(monkeypatch):
    """Exercise readback without waiting in the unit suite."""
    monkeypatch.setattr("custom_components.insnrg.RECOVERY_READBACK_DELAY", 0)
    monkeypatch.setattr("custom_components.insnrg.MANUAL_READBACK_DELAYS", (0,))


def coordinator_for(hass, system):
    hass.async_create_task.side_effect = asyncio.create_task
    entry = MagicMock()
    entry.entry_id = system
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
    entry.options = {CONF_SYSTEM_ID: system}
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession"):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    coordinator.insnrg_pool.request_live_data = AsyncMock(
        return_value=LiveDataResult.ACCEPTED
    )
    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(return_value={})
    return coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["system-one", "different-system"])
async def test_button_uses_its_entry_and_requests_live_data(hass, system):
    coordinator = coordinator_for(hass, system)
    hass.data[DOMAIN] = {system: coordinator}
    entry = MagicMock(entry_id=system)
    added = MagicMock()
    await async_setup_entry(hass, entry, added)
    button = added.call_args.args[0][0]
    assert button.unique_id == f"{system}_request_live_data"
    await button.async_press()
    await coordinator._manual_wake_task
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    assert coordinator._last_recovery_attempt is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [LiveDataResult.FAILED, LiveDataResult.PARTIAL, LiveDataResult.DELIVERY_UNKNOWN],
)
async def test_incomplete_request_is_not_reported_as_success(hass, outcome):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.insnrg_pool.request_live_data.return_value = outcome
    with pytest.raises(HomeAssistantError):
        await InsnrgWakeButton(coordinator, "system-one").async_press()
    if coordinator._manual_wake_task:
        await coordinator._manual_wake_task


@pytest.mark.asyncio
async def test_concurrent_manual_presses_do_not_queue_duplicate_wakeups(hass):
    coordinator = coordinator_for(hass, "system-one")
    started, finish = asyncio.Event(), asyncio.Event()

    async def request(still_current):
        started.set()
        await finish.wait()
        return LiveDataResult.ACCEPTED

    coordinator.insnrg_pool.request_live_data.side_effect = request
    first = asyncio.create_task(coordinator.async_request_manual_live_data())
    await started.wait()
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.FAILED
    finish.set()
    assert await first == LiveDataResult.ACCEPTED
    await coordinator._manual_wake_task
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_system_change_invalidates_inflight_request(hass):
    coordinator = coordinator_for(hass, "system-one")

    async def request(still_current):
        assert still_current()
        coordinator.entry.options[CONF_SYSTEM_ID] = "system-two"
        assert not still_current()
        return LiveDataResult.ACCEPTED

    coordinator.insnrg_pool.request_live_data.side_effect = request
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.DELIVERY_UNKNOWN


@pytest.mark.asyncio
async def test_unloaded_entry_does_not_send_request(hass):
    coordinator = coordinator_for(hass, "system-one")
    coordinator._stop_stale_checks()
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.FAILED
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_queued_request_does_not_move_to_a_different_system(hass):
    coordinator = coordinator_for(hass, "system-one")
    await coordinator._update_lock.acquire()
    request = asyncio.create_task(coordinator.async_request_manual_live_data())
    await asyncio.sleep(0)
    coordinator.entry.options[CONF_SYSTEM_ID] = "system-two"
    coordinator._update_lock.release()
    assert await request == LiveDataResult.FAILED
    coordinator.insnrg_pool.request_live_data.assert_not_awaited()


def test_button_remains_available_after_a_failed_poll(hass):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.last_update_success = False
    button = InsnrgWakeButton(coordinator, "system-one")
    assert button.available
    coordinator._stop_stale_checks()
    assert not button.available


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["system-one", "different-system"])
async def test_manual_wake_reads_and_publishes_newer_message_without_recovery_enabled(hass, system):
    coordinator = coordinator_for(hass, system)
    now = datetime.now(timezone.utc)
    coordinator.data = {LAST_MESSAGE_KEY: now - timedelta(minutes=5)}
    newer = {LAST_MESSAGE_KEY: now}
    coordinator.insnrg_pool.get_insnrg_pool_data.return_value = newer
    coordinator.async_set_updated_data = MagicMock()

    assert await coordinator.async_request_manual_live_data() == LiveDataResult.ACCEPTED
    assert coordinator.manual_wake_status == "waiting"
    await coordinator._manual_wake_task
    assert coordinator.manual_wake_status == "updated"
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()
    coordinator.async_set_updated_data.assert_called_once_with(newer)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [LiveDataResult.PARTIAL, LiveDataResult.DELIVERY_UNKNOWN])
async def test_uncertain_delivery_still_reads_back_without_resending(hass, outcome):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.insnrg_pool.request_live_data.return_value = outcome
    coordinator.data = {LAST_MESSAGE_KEY: None}
    newer = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    coordinator.insnrg_pool.get_insnrg_pool_data.return_value = newer
    coordinator.async_set_updated_data = MagicMock()

    assert await coordinator.async_request_manual_live_data() == outcome
    await coordinator._manual_wake_task
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_awaited_once()
    coordinator.async_set_updated_data.assert_called_once_with(newer)


@pytest.mark.asyncio
async def test_old_or_missing_readback_does_not_publish_a_new_timestamp(hass):
    coordinator = coordinator_for(hass, "system-one")
    now = datetime.now(timezone.utc)
    coordinator.data = {LAST_MESSAGE_KEY: now}
    coordinator.insnrg_pool.get_insnrg_pool_data.return_value = {
        LAST_MESSAGE_KEY: now - timedelta(minutes=1)
    }
    coordinator.async_set_updated_data = MagicMock()

    assert await coordinator.async_request_manual_live_data() == LiveDataResult.ACCEPTED
    await coordinator._manual_wake_task
    assert coordinator.manual_wake_status == "no_new_message"
    coordinator.async_set_updated_data.assert_not_called()


@pytest.mark.asyncio
async def test_readback_ignores_data_if_system_changes_during_cloud_read(hass):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.data = {LAST_MESSAGE_KEY: None}
    coordinator.async_set_updated_data = MagicMock()

    async def read():
        coordinator.entry.options[CONF_SYSTEM_ID] = "system-two"
        return {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}

    coordinator.insnrg_pool.get_insnrg_pool_data.side_effect = read
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.ACCEPTED
    await coordinator._manual_wake_task
    assert coordinator.manual_wake_status == "idle"
    coordinator.async_set_updated_data.assert_not_called()


@pytest.mark.asyncio
async def test_failed_request_does_not_read_back(hass):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.insnrg_pool.request_live_data.return_value = LiveDataResult.FAILED
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.FAILED
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_and_duplicate_press_while_waiting(hass):
    coordinator = coordinator_for(hass, "system-one")
    coordinator.data = {LAST_MESSAGE_KEY: datetime.now(timezone.utc)}
    started, finish = asyncio.Event(), asyncio.Event()

    async def read():
        started.set()
        await finish.wait()
        return {LAST_MESSAGE_KEY: coordinator.data[LAST_MESSAGE_KEY] + timedelta(seconds=1)}

    coordinator.insnrg_pool.get_insnrg_pool_data.side_effect = read
    coordinator.async_set_updated_data = MagicMock()
    button = InsnrgWakeButton(coordinator, "system-one")
    await button.async_press()
    task = coordinator._manual_wake_task
    await started.wait()
    assert button.extra_state_attributes["request_status"] == "waiting"
    assert await coordinator.async_request_manual_live_data() == LiveDataResult.FAILED
    finish.set()
    await task
    assert button.extra_state_attributes["request_status"] == "updated"
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_cloud_read_retries_do_not_resend_wake(hass, monkeypatch):
    monkeypatch.setattr("custom_components.insnrg.MANUAL_READBACK_DELAYS", (0, 0, 0))
    coordinator = coordinator_for(hass, "system-one")
    now = datetime.now(timezone.utc)
    coordinator.data = {LAST_MESSAGE_KEY: now}
    newer = {LAST_MESSAGE_KEY: now + timedelta(seconds=1)}
    coordinator.insnrg_pool.get_insnrg_pool_data.side_effect = [
        OSError("read failed"),
        {LAST_MESSAGE_KEY: now},
        newer,
    ]
    coordinator.async_set_updated_data = MagicMock()
    await coordinator.async_request_manual_live_data()
    await coordinator._manual_wake_task
    assert coordinator.manual_wake_status == "updated"
    assert coordinator.insnrg_pool.get_insnrg_pool_data.await_count == 3
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()
    coordinator.async_set_updated_data.assert_called_once_with(newer)


@pytest.mark.asyncio
async def test_unload_cancels_waiting_readback(hass):
    coordinator = coordinator_for(hass, "system-one")
    started = asyncio.Event()

    async def read():
        started.set()
        await asyncio.Event().wait()

    coordinator.insnrg_pool.get_insnrg_pool_data.side_effect = read
    await coordinator.async_request_manual_live_data()
    task = coordinator._manual_wake_task
    await started.wait()
    coordinator._stop_stale_checks()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not coordinator._manual_wake_pending
    coordinator.insnrg_pool.request_live_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_regular_poll_can_finish_waiting_status(hass):
    coordinator = coordinator_for(hass, "system-one")
    now = datetime.now(timezone.utc)
    coordinator.data = {LAST_MESSAGE_KEY: now}
    coordinator.manual_wake_status = "waiting"
    coordinator._manual_wake_baseline = now
    coordinator.insnrg_pool.get_insnrg_pool_data.return_value = {
        LAST_MESSAGE_KEY: now + timedelta(seconds=1)
    }
    await coordinator._async_update_data()
    assert coordinator.manual_wake_status == "updated"


@pytest.mark.asyncio
async def test_readback_wait_for_lock_has_a_deadline(hass, monkeypatch):
    monkeypatch.setattr("custom_components.insnrg.MANUAL_READBACK_TIMEOUT", 0.02)
    coordinator = coordinator_for(hass, "system-one")
    await coordinator.async_request_manual_live_data()
    task = coordinator._manual_wake_task
    async with coordinator._update_lock:
        await asyncio.wait_for(task, timeout=1)
    assert coordinator.manual_wake_status == "no_new_message"
    coordinator.insnrg_pool.get_insnrg_pool_data.assert_not_awaited()
