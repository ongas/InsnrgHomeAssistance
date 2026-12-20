"""Tests for the manual live-data request."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.exceptions import HomeAssistantError

from custom_components.insnrg import InsnrgPoolDataUpdateCoordinator
from custom_components.insnrg.button import InsnrgWakeButton, async_setup_entry
from custom_components.insnrg.call_api import LiveDataResult
from custom_components.insnrg.const import CONF_SYSTEM_ID, DOMAIN


def coordinator_for(hass, system):
    entry = MagicMock()
    entry.entry_id = system
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
    entry.options = {CONF_SYSTEM_ID: system}
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession"):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    coordinator.insnrg_pool.request_live_data = AsyncMock(
        return_value=LiveDataResult.ACCEPTED
    )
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
