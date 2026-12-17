import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.insnrg.polling_mixin import PollingMixin


class _DoneTask:
    def __init__(self):
        self.cancel_called = False

    def cancel(self):
        self.cancel_called = True

    def __await__(self):
        async def _done():
            return None

        return _done().__await__()


@pytest.mark.asyncio
async def test_polling_mixin_timeout_returns_false_and_cleans_up_icon():
    mixin = PollingMixin()
    entity = MagicMock()
    entity.entity_id = "switch.test"
    entity._attr_icon = None
    entity.async_write_ha_state = MagicMock()
    entity.coordinator.async_request_refresh = AsyncMock()

    loop = MagicMock()
    loop.time = MagicMock(side_effect=[0, 301])
    entity.hass.loop = loop

    animation_task = _DoneTask()

    success = await mixin._async_poll_for_state_change(
        entity,
        original_icon_from_entity="mdi:orig",
        target_value="ON",
        current_value_getter=lambda: "OFF",
        entity_type="switchStatus",
        animation_task=animation_task,
    )

    assert success is False
    assert animation_task.cancel_called is True
    assert entity._attr_icon == "mdi:orig"
    entity.coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_polling_exception_keeps_original_error_and_cleans_up_icon():
    mixin = PollingMixin()
    entity = MagicMock()
    entity.hass.loop.time.return_value = 0
    entity.coordinator.async_request_refresh = AsyncMock(side_effect=RuntimeError("refresh failed"))
    animation_task = _DoneTask()

    with pytest.raises(RuntimeError, match="refresh failed"):
        await mixin._async_poll_for_state_change(
            entity, "mdi:orig", "ON", lambda: "OFF", "switchStatus", animation_task
        )
    assert animation_task.cancel_called
    assert entity._attr_icon == "mdi:orig"


@pytest.mark.parametrize("entity_id,target", [
    ("select.example_a", "OFF"),
    ("switch.example_b", "ON"),
])
async def test_failed_refresh_does_not_confirm_stale_value(entity_id, target):
    entity = MagicMock()
    entity.entity_id = entity_id
    entity.hass.loop.time.side_effect = [0, 0, 6]
    entity.coordinator.insnrg_pool.turn_the_switch = AsyncMock()
    getter = MagicMock(return_value=target)

    async def refresh():
        entity.coordinator.last_update_success = (
            entity.coordinator.async_request_refresh.await_count == 2
        )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh)
    with patch("custom_components.insnrg.polling_mixin.asyncio.sleep", new=AsyncMock()):
        confirmed = await PollingMixin()._async_poll_for_state_change(
            entity, None, target, getter, "state"
        )

    assert confirmed is True
    assert entity.coordinator.async_request_refresh.await_count == 2
    getter.assert_called_once()
    entity.coordinator.insnrg_pool.turn_the_switch.assert_not_awaited()


@pytest.mark.parametrize("error", [
    ClientConnectionError("offline"),
    TimeoutError("timed out"),
    UpdateFailed("temporary failure"),
])
async def test_transient_read_error_is_retried_without_resending(error):
    entity = MagicMock()
    entity.entity_id = "select.example"
    entity.hass.loop.time.side_effect = [0, 0, 6]
    entity.coordinator.last_update_success = True
    entity.coordinator.async_request_refresh = AsyncMock(side_effect=[error, None])
    entity.coordinator.insnrg_pool.turn_the_switch = AsyncMock()
    getter = MagicMock(return_value="OFF")

    with patch("custom_components.insnrg.polling_mixin.asyncio.sleep", new=AsyncMock()):
        confirmed = await PollingMixin()._async_poll_for_state_change(
            entity, None, "OFF", getter, "state"
        )

    assert confirmed is True
    assert entity.coordinator.async_request_refresh.await_count == 2
    getter.assert_called_once()
    entity.coordinator.insnrg_pool.turn_the_switch.assert_not_awaited()


async def test_failed_reads_time_out_without_confirming_stale_state():
    entity = MagicMock()
    entity.entity_id = "select.example"
    entity.hass.loop.time.side_effect = [0, 0, 6, 301]
    entity.coordinator.last_update_success = False
    entity.coordinator.async_request_refresh = AsyncMock()
    getter = MagicMock(return_value="OFF")
    with patch("custom_components.insnrg.polling_mixin.asyncio.sleep", new=AsyncMock()):
        confirmed = await PollingMixin()._async_poll_for_state_change(
            entity, "mdi:orig", "OFF", getter, "state"
        )
    assert confirmed is False
    assert entity.coordinator.async_request_refresh.await_count == 2
    getter.assert_not_called()
    assert entity._attr_icon == "mdi:orig"


async def test_cancellation_is_not_retried():
    entity = MagicMock()
    entity.entity_id = "switch.example"
    entity.hass.loop.time.side_effect = [0, 0]
    entity.coordinator.async_request_refresh = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await PollingMixin()._async_poll_for_state_change(
            entity, "mdi:orig", "OFF", lambda: "OFF", "state"
        )
    assert entity.coordinator.async_request_refresh.await_count == 1
    assert entity._attr_icon == "mdi:orig"
