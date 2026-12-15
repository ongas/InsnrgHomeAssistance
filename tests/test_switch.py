from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.const import CONF_EMAIL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.insnrg.const import DOMAIN
from custom_components.insnrg.switch import (
    InsnrgPoolSelectProxySwitch,
    InsnrgPoolSwitch,
    async_setup_entry,
)


@pytest.fixture
def mock_coordinator():
    """Mock the DataUpdateCoordinator."""
    coordinator = MagicMock()
    coordinator.data = {
        "SPA": {"name": "Spa", "switchStatus": "OFF"},
        "VF_SETTING_SET_HEATER_MODE": {"name": "Heater", "switchStatus": "OFF"},
    }
    coordinator.insnrg_pool = AsyncMock()
    return coordinator


@pytest.fixture
def mock_config_entry():
    """Mock the ConfigEntry."""
    entry = MagicMock()
    entry.entry_id = "test_entry_id"
    entry.data = {CONF_EMAIL: "test@example.com"}
    return entry


async def test_async_setup_entry(hass: HomeAssistant, mock_coordinator, mock_config_entry):
    """Test the switch setup entry."""
    hass.data[DOMAIN] = {mock_config_entry.entry_id: mock_coordinator}
    # Use MagicMock instead of AsyncMock for non-awaited callbacks
    async_add_entities = MagicMock()

    await async_setup_entry(hass, mock_config_entry, async_add_entities)

    assert async_add_entities.call_count == 1
    entities = async_add_entities.call_args[0][0]
    assert len(entities) == 1
    assert any(isinstance(e, InsnrgPoolSwitch) for e in entities)
    # Check that we have the expected entity names (order doesn't matter)
    entity_names = {e.name for e in entities}
    assert entity_names == {"InsnrgPool Heater Switch"}


@patch("custom_components.insnrg.switch.PollingMixin._async_poll_for_state_change", new_callable=AsyncMock)
@patch("custom_components.insnrg.switch.PollingMixin._async_animate_icon", new_callable=AsyncMock)
@patch("asyncio.sleep", new_callable=AsyncMock)
async def test_switch_turn_on(mock_sleep, mock_animate, mock_poll, hass: HomeAssistant, mock_coordinator):
    """Test turning the switch on."""
    description = SwitchEntityDescription(key="SPA", name="Spa Switch")
    switch = InsnrgPoolSwitch(mock_coordinator, "test@example.com", description, "SPA", hass)
    switch.hass = hass
    switch.async_write_ha_state = MagicMock()

    # Initial state is off
    assert not switch.is_on

    # Mock API call success
    mock_coordinator.insnrg_pool.turn_the_switch = AsyncMock(return_value=True)
    # Mock polling success
    mock_poll.return_value = True

    await switch.async_turn_on()

    # 1. Optimistic update
    assert switch.is_on
    # 2. API call is made
    mock_coordinator.insnrg_pool.turn_the_switch.assert_called_once_with("ON", "SPA")
    # 3. Polling is initiated
    mock_poll.assert_called_once()
    # 4. Animation is started
    mock_animate.assert_called_once()


@patch("custom_components.insnrg.switch.PollingMixin._async_poll_for_state_change", new_callable=AsyncMock)
@patch("custom_components.insnrg.switch.PollingMixin._async_animate_icon", new_callable=AsyncMock)
@patch("asyncio.sleep", new_callable=AsyncMock)
async def test_switch_turn_off_api_fail(mock_sleep, mock_animate, mock_poll, hass: HomeAssistant, mock_coordinator):
    """Test turning the switch off with an API failure and state reversion."""
    # Set initial state to ON
    mock_coordinator.data["SPA"]["switchStatus"] = "ON"

    description = SwitchEntityDescription(key="SPA", name="Spa Switch")
    switch = InsnrgPoolSwitch(mock_coordinator, "test@example.com", description, "SPA", hass)
    switch.hass = hass
    switch.async_write_ha_state = MagicMock()

    assert switch.is_on

    # Mock API call failure
    mock_coordinator.insnrg_pool.turn_the_switch = AsyncMock(return_value=False)

    await switch.async_turn_off()

    # The switch should be ON at the end, because the API call failed
    # and the state should have been reverted by the `else` block.
    assert switch.is_on

    # Check that the API call was made
    mock_coordinator.insnrg_pool.turn_the_switch.assert_called_once_with("OFF", "SPA")

    # Check that polling was NOT initiated on API failure
    mock_poll.assert_not_called()

    # Check that state was written multiple times (optimistic OFF, then revert to ON)
    assert switch.async_write_ha_state.call_count >= 2


@patch("custom_components.insnrg.switch.PollingMixin._async_poll_for_state_change", new_callable=AsyncMock)
@patch("custom_components.insnrg.switch.PollingMixin._async_animate_icon", new_callable=AsyncMock)
@patch("asyncio.sleep", new_callable=AsyncMock)
async def test_select_proxy_switch_turn_on(mock_sleep, mock_animate, mock_poll, hass: HomeAssistant):
    """Test select-backed proxy switch maps turn_on to select.select_option ON."""
    coordinator = MagicMock()
    coordinator.data = {
        "MODE": {"name": "Filter Pump", "switchStatus": "OFF", "toggleStatus": "OFF"}
    }

    mock_hass = MagicMock()
    mock_hass.services.async_call = AsyncMock()
    mock_hass.states.get = MagicMock(return_value=MagicMock(state="ON"))

    description = SwitchEntityDescription(key="MODE", name="Filter Pump Switch")
    switch = InsnrgPoolSelectProxySwitch(
        coordinator,
        "test@example.com",
        description,
        "MODE",
        mock_hass,
    )
    switch.hass = mock_hass
    switch._get_linked_select_entity_id = MagicMock(return_value="select.insnrgpool_filter_pump")
    switch.async_write_ha_state = MagicMock()
    mock_poll.return_value = True

    await switch.async_turn_on()

    mock_hass.services.async_call.assert_called_once_with(
        "select",
        "select_option",
        {"entity_id": "select.insnrgpool_filter_pump", "option": "ON"},
        blocking=True,
    )
    mock_poll.assert_called_once()
    assert switch.is_on


def test_switch_uses_toggle_status_fallback(hass: HomeAssistant):
    """Test ON/OFF state falls back to toggleStatus when switchStatus is empty."""
    coordinator = MagicMock()
    coordinator.data = {
        "VF_CONTACT_1": {
            "name": "VF Contact - Heat Pump",
            "switchStatus": "",
            "toggleStatus": "ON",
        }
    }
    description = SwitchEntityDescription(key="VF_CONTACT_1", name="VF Contact - Heat Pump")

    switch = InsnrgPoolSwitch(
        coordinator,
        "test@example.com",
        description,
        "VF_CONTACT_1",
        hass,
    )
    switch.async_write_ha_state = MagicMock()

    assert switch.is_on


def test_proxy_switch_refresh_uses_coordinator_not_stale_select(hass: HomeAssistant):
    coordinator = MagicMock()
    coordinator.data = {"VF_CONTACT_1": {"switchStatus": "ON", "toggleStatus": "OFF"}}
    description = SwitchEntityDescription(key="VF_CONTACT_1", name="Heater")
    switch = InsnrgPoolSelectProxySwitch(
        coordinator, "test@example.com", description, "VF_CONTACT_1", hass
    )
    switch._get_select_option_from_state_machine = MagicMock(return_value="ON")

    assert switch.is_on is True
    coordinator.data["VF_CONTACT_1"]["switchStatus"] = "OFF"
    switch._update_is_on_from_coordinator()
    assert switch.is_on is False
    coordinator.data["VF_CONTACT_1"] = {"switchStatus": "", "toggleStatus": ""}
    switch._update_is_on_from_coordinator()
    assert switch.is_on is None


@pytest.mark.asyncio
@pytest.mark.parametrize("switch_class", [InsnrgPoolSwitch, InsnrgPoolSelectProxySwitch])
async def test_switch_device_disappearance_and_recovery(hass, switch_class):
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {"VF_CONTACT_1": {"switchStatus": "ON", "toggleStatus": "OFF"}}
    coordinator.insnrg_pool.turn_the_switch = AsyncMock()
    hass.services.async_call = AsyncMock()
    switch = switch_class(
        coordinator, "test@example.com", SwitchEntityDescription(key="VF_CONTACT_1"),
        "VF_CONTACT_1", hass,
    )
    switch.async_write_ha_state = MagicMock()
    assert switch.is_on is True
    coordinator.data.clear()
    switch._handle_coordinator_update()
    assert switch.available is False
    assert switch.is_on is None
    if switch_class is InsnrgPoolSelectProxySwitch:
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_off()
    else:
        await switch.async_turn_on()
        await switch.async_turn_off()
    coordinator.insnrg_pool.turn_the_switch.assert_not_awaited()
    hass.services.async_call.assert_not_awaited()
    coordinator.data["VF_CONTACT_1"] = {"switchStatus": "OFF"}
    switch._handle_coordinator_update()
    assert switch.available is True
    assert switch.is_on is False


def test_switch_does_not_report_off_for_missing_state(hass):
    coordinator = MagicMock()
    coordinator.data = {"OUTLET": {"switchStatus": "", "toggleStatus": ""}}
    switch = InsnrgPoolSwitch(
        coordinator, "test@example.com", SwitchEntityDescription(key="OUTLET"),
        "OUTLET", hass,
    )
    assert switch.is_on is None


def test_switch_updates_from_coordinator_refresh(hass: HomeAssistant):
    """Test switch state is refreshed when coordinator data changes."""
    coordinator = MagicMock()
    coordinator.data = {
        "VF_CONTACT_1": {
            "name": "VF Contact - Heat Pump",
            "switchStatus": "OFF",
            "toggleStatus": "",
        }
    }
    description = SwitchEntityDescription(key="VF_CONTACT_1", name="VF Contact - Heat Pump")

    switch = InsnrgPoolSwitch(
        coordinator,
        "test@example.com",
        description,
        "VF_CONTACT_1",
        hass,
    )
    switch.async_write_ha_state = MagicMock()

    assert not switch.is_on

    coordinator.data["VF_CONTACT_1"]["switchStatus"] = "ON"
    switch._handle_coordinator_update()

    assert switch.is_on


@pytest.mark.asyncio
@pytest.mark.parametrize("select_error", [False, True])
async def test_vf_proxy_uses_select_confirmation_once(hass, select_error):
    coordinator = MagicMock()
    coordinator.data = {"VF_CONTACT_1": {"switchStatus": "ON"}}
    mock_hass = MagicMock()
    async def select_call(*args, **kwargs):
        if select_error:
            raise HomeAssistantError("not confirmed")
        coordinator.data["VF_CONTACT_1"]["switchStatus"] = "OFF"
    mock_hass.services.async_call = AsyncMock(side_effect=select_call)
    switch = InsnrgPoolSelectProxySwitch(
        coordinator, "test@example.com",
        SwitchEntityDescription(key="VF_CONTACT_1"), "VF_CONTACT_1", mock_hass,
    )
    switch._get_linked_select_entity_id = MagicMock(return_value="select.heater")
    switch.async_write_ha_state = MagicMock()
    switch._async_poll_for_state_change = AsyncMock()
    with patch("custom_components.insnrg.switch.asyncio.sleep", new=AsyncMock()), \
         patch.object(switch, "_async_animate_icon", new=AsyncMock()):
        if select_error:
            with pytest.raises(HomeAssistantError):
                await switch.async_turn_off()
        else:
            await switch.async_turn_off()
    switch._async_poll_for_state_change.assert_not_awaited()
    assert switch.is_on is select_error
