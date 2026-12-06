from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.select import SelectEntityDescription
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from custom_components.insnrg.select import InsnrgPoolSelect
from custom_components.insnrg.const import DOMAIN


def _entry():
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "secret"}
    return entry


@pytest.mark.parametrize(
    ("device_id", "switch_status", "toggle_status", "expected"),
    [
        ("VF_CONTACT_1", "ON", "OFF", "ON"),
        ("VF_CONTACT_1", "OFF", "ON", "OFF"),
        ("VF_CONTACT_1", "", "ON", "TIMER"),
        ("VF_CONTACT_1", "", "OFF", "OFF"),
        ("VF_CONTACT_1", "", "", None),
        ("MODE", "ON", "ON", "TIMER"),
    ],
)
def test_select_current_option_prefers_switch_status(hass, device_id, switch_status, toggle_status, expected):
    coordinator = MagicMock()
    coordinator.data = {
        device_id: {
            "name": "VF Contact - Heat Pump",
            "deviceId": device_id,
            "switchStatus": switch_status,
            "toggleStatus": toggle_status,
        }
    }
    description = SelectEntityDescription(key=device_id, name="VF Contact - Heat Pump")

    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolSelect(coordinator, hass, _entry(), description)

    assert entity.current_option == expected


@pytest.mark.asyncio
async def test_chlorinator_setup_reported_modes_and_command(hass):
    from custom_components.insnrg.select import async_setup_entry

    entry = _entry()
    entry.entry_id = "entry"
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {
        "CHLORINATOR": {
            "name": "Chlorinator", "deviceId": "CHLORINATOR",
            "modeValue": "Low", "modeList": ["Low", "High"],
        }
    }
    hass.data[DOMAIN] = {"entry": coordinator}
    add_entities = MagicMock()
    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await async_setup_entry(hass, entry, add_entities)
    entity = next(e for e in add_entities.call_args.args[0] if e.entity_description.key == "CHLORINATOR")
    assert entity.unique_id == "insnrg_CHLORINATOR"
    assert entity.available is True
    assert entity.current_option == "Low"
    assert entity.options == ["Low", "High"]
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_pump_value = AsyncMock(return_value=True)
    entity.insnrg_pool.turn_the_switch = AsyncMock()
    entity._async_poll_for_state_change = AsyncMock(return_value=True)
    with patch("custom_components.insnrg.select.asyncio.sleep", new=AsyncMock()), \
         patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        await entity.async_select_option("High")
    entity.insnrg_pool.set_pump_value.assert_awaited_once_with("High", "CHLORINATOR")
    entity.insnrg_pool.turn_the_switch.assert_not_awaited()
    coordinator.data["CHLORINATOR"]["modeValue"] = "High"
    assert entity.current_option == "High"

    await entity.async_select_option("Unreported")
    entity.insnrg_pool.set_pump_value.assert_awaited_once()
    coordinator.data["CHLORINATOR"]["deviceId"] = "PUMP_SPEED"
    assert entity.available is False
    assert entity.current_option is None
    assert entity.options == []
    await entity.async_select_option("High")
    entity.insnrg_pool.set_pump_value.assert_awaited_once()
    entity.insnrg_pool.turn_the_switch.assert_not_awaited()
    coordinator.data.pop("CHLORINATOR")
    assert entity.available is False
    assert entity.current_option is None
    assert entity.options == []
    await entity.async_select_option("High")
    entity.insnrg_pool.set_pump_value.assert_awaited_once()


def test_other_select_is_unavailable_when_device_disappears(hass):
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {"SPA": {"deviceId": "SPA", "switchStatus": "ON"}}
    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolSelect(coordinator, hass, _entry(), SelectEntityDescription(key="SPA"))
    assert entity.available is True
    coordinator.data.clear()
    assert entity.available is False


def test_vf_contact_select_tracks_external_mode_changes(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "VF_CONTACT_1": {
            "deviceId": "VF_CONTACT_1", "switchStatus": "ON", "toggleStatus": "OFF"
        }
    }
    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolSelect(
            coordinator, hass, _entry(), SelectEntityDescription(key="VF_CONTACT_1")
        )
    assert entity.current_option == "ON"
    coordinator.data["VF_CONTACT_1"]["switchStatus"] = "OFF"
    assert entity.current_option == "OFF"
    coordinator.data["VF_CONTACT_1"].update(switchStatus="", toggleStatus="ON")
    assert entity.current_option == "TIMER"


@pytest.mark.asyncio
async def test_select_failure_stops_animation_and_preserves_reported_state(hass):
    coordinator = MagicMock()
    coordinator.data = {"SPA": {"deviceId": "SPA", "switchStatus": "OFF"}}
    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolSelect(coordinator, hass, _entry(), SelectEntityDescription(key="SPA"))
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.turn_the_switch = AsyncMock(return_value=False)
    entity._attr_icon = "mdi:original"
    with patch("custom_components.insnrg.select.asyncio.sleep", new=AsyncMock()), \
         patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        await entity.async_select_option("ON")
    assert entity.current_option == "OFF"
    assert entity._attr_icon == "mdi:original"
