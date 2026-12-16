"""Tests for switch command status, independent of installation-specific IDs."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.switch import SwitchEntityDescription

from custom_components.insnrg.switch import (
    InsnrgPoolSelectProxySwitch,
    InsnrgPoolSwitch,
)


def make_switch(switch_class, device_id, initial):
    coordinator = MagicMock()
    coordinator.data = {device_id: {"switchStatus": initial}}
    coordinator.last_update_success = True
    coordinator.insnrg_pool.turn_the_switch = AsyncMock(return_value=True)
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    switch = switch_class(
        coordinator, "test@example.com",
        SwitchEntityDescription(key=device_id), device_id, hass,
    )
    switch.async_write_ha_state = MagicMock()
    if switch_class is InsnrgPoolSelectProxySwitch:
        switch._get_linked_select_entity_id = MagicMock(return_value="select.test")
    return switch


@pytest.mark.parametrize("switch_class,device_id", [
    (InsnrgPoolSwitch, "OUTLET_A"),
    (InsnrgPoolSwitch, "SPA"),
    (InsnrgPoolSelectProxySwitch, "VALVE_2"),
])
@pytest.mark.parametrize("initial,target", [("OFF", "ON"), ("ON", "OFF")])
@pytest.mark.parametrize("confirmed", [True, False])
async def test_status_while_awaiting_confirmation(switch_class, device_id, initial, target, confirmed):
    switch = make_switch(switch_class, device_id, initial)
    started, finish = asyncio.Event(), asyncio.Event()

    async def poll(*args, **kwargs):
        started.set()
        await finish.wait()
        return confirmed

    switch._async_poll_for_state_change = AsyncMock(side_effect=poll)
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        task = asyncio.create_task(
            switch.async_turn_on() if target == "ON" else switch.async_turn_off()
        )
        await started.wait()
        assert switch.extra_state_attributes["command_status"] == "pending"
        # A coordinator refresh can still report the old state while waiting.
        switch._handle_coordinator_update()
        assert switch.is_on == (initial == "ON")
        assert switch.extra_state_attributes["command_status"] == "pending"
        if confirmed:
            switch.coordinator.data[device_id]["switchStatus"] = target
            switch._update_is_on_from_coordinator()
        finish.set()
        await task
    assert switch.extra_state_attributes["command_status"] == (
        "confirmed" if confirmed else "unconfirmed"
    )
    assert switch.is_on == ((target if confirmed else initial) == "ON")
    if device_id == "SPA":
        switch.coordinator.insnrg_pool.turn_the_switch.assert_awaited_once_with(target, "SPA")
        switch.hass.services.async_call.assert_not_awaited()


@pytest.mark.parametrize("switch_class,device_id", [
    (InsnrgPoolSwitch, "OUTLET_B"),
    (InsnrgPoolSelectProxySwitch, "VALVE_1"),
])
async def test_cancellation_clears_pending(switch_class, device_id):
    switch = make_switch(switch_class, device_id, "OFF")
    started = asyncio.Event()

    async def poll(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    switch._async_poll_for_state_change = AsyncMock(side_effect=poll)
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        task = asyncio.create_task(switch.async_turn_on())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"


async def test_overlapping_commands_keep_pending_and_latest_result():
    switch = make_switch(InsnrgPoolSwitch, "OTHER", "OFF")
    first_started, second_started = asyncio.Event(), asyncio.Event()
    first_done, second_done = asyncio.Event(), asyncio.Event()

    async def command(started, done, result):
        started.set()
        await done.wait()
        return result

    first = asyncio.create_task(switch._async_track_command(command(first_started, first_done, False), "OFF"))
    await first_started.wait()
    second = asyncio.create_task(switch._async_track_command(command(second_started, second_done, True), "ON"))
    await second_started.wait()
    second_done.set()
    switch.coordinator.data["OTHER"]["switchStatus"] = "ON"
    await second
    assert switch.extra_state_attributes["command_status"] == "pending"
    first_done.set()
    await first
    assert switch.extra_state_attributes["command_status"] == "confirmed"


async def test_old_overlapping_command_cannot_leave_stale_confirmation():
    switch = make_switch(InsnrgPoolSwitch, "OTHER", "OFF")
    first_started, second_started = asyncio.Event(), asyncio.Event()
    first_done, second_done = asyncio.Event(), asyncio.Event()

    async def command(started, done, result):
        started.set()
        await done.wait()
        return result

    first = asyncio.create_task(switch._async_track_command(command(first_started, first_done, True), "OFF"))
    await first_started.wait()
    second = asyncio.create_task(switch._async_track_command(command(second_started, second_done, True), "ON"))
    await second_started.wait()
    switch.coordinator.data["OTHER"]["switchStatus"] = "ON"
    second_done.set()
    await second
    switch.coordinator.data["OTHER"]["switchStatus"] = "OFF"
    first_done.set()
    await first
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"


@pytest.mark.parametrize("switch_class,device_id", [
    (InsnrgPoolSwitch, "OUTLET_C"),
    (InsnrgPoolSelectProxySwitch, "VALVE_2"),
])
async def test_failed_refresh_cannot_confirm_stale_state(switch_class, device_id):
    switch = make_switch(switch_class, device_id, "ON")
    switch.coordinator.last_update_success = False
    if switch_class is InsnrgPoolSelectProxySwitch:
        switch._get_select_option_from_state_machine = MagicMock(return_value="ON")

    async def poll(entity, icon, target, current_value_getter, **kwargs):
        assert current_value_getter() is None
        return False

    switch._async_poll_for_state_change = AsyncMock(side_effect=poll)
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        await switch.async_turn_on()
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"


@pytest.mark.parametrize("switch_class,device_id", [
    (InsnrgPoolSwitch, "OUTLET_D"),
    (InsnrgPoolSwitch, "SPA"),
    (InsnrgPoolSelectProxySwitch, "VALVE_1"),
])
async def test_failed_request_is_unconfirmed(switch_class, device_id):
    switch = make_switch(switch_class, device_id, "OFF")
    if switch_class is InsnrgPoolSwitch:
        switch.coordinator.insnrg_pool.turn_the_switch.return_value = False
    else:
        switch.hass.services.async_call.side_effect = RuntimeError("service failed")
    switch._async_poll_for_state_change = AsyncMock()
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        await switch.async_turn_on()
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"
    assert switch.is_on is False
    switch._async_poll_for_state_change.assert_not_awaited()


@pytest.mark.parametrize("switch_class,device_id", [
    (InsnrgPoolSwitch, "OUTLET_E"),
    (InsnrgPoolSelectProxySwitch, "VALVE_2"),
])
async def test_late_successful_refresh_confirms_requested_state(switch_class, device_id):
    switch = make_switch(switch_class, device_id, "OFF")
    switch._async_poll_for_state_change = AsyncMock(return_value=False)
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        await switch.async_turn_on()
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"
    switch.coordinator.data[device_id]["switchStatus"] = "ON"
    switch.coordinator.last_update_success = False
    switch._handle_coordinator_update()
    assert switch.extra_state_attributes["command_status"] == "unconfirmed"
    switch.coordinator.last_update_success = True
    switch._handle_coordinator_update()
    assert switch.extra_state_attributes["command_status"] == "confirmed"
