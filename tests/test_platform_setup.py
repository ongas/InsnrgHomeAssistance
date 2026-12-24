from unittest.mock import MagicMock, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from custom_components.insnrg.const import DOMAIN, TEMP_SENSOR_KEY


def _entry():
    entry = MagicMock()
    entry.entry_id = "entry-1"
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
    return entry


@pytest.mark.asyncio
async def test_select_setup_creates_expected_entities(hass):
    from custom_components.insnrg import select

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "SPA": {"name": "Spa", "deviceId": "SPA", "switchStatus": "OFF", "toggleStatus": ""},
        "PUMP_SPEED": {"name": "Pump Speed", "deviceId": "PUMP_SPEED", "modeList": ["Default", "1"], "modeValue": "Default"},
        "CHLORINATOR": {"name": "Chlorinator", "deviceId": "CHLORINATOR", "modeList": ["0", "50"], "modeValue": "50"},
        "VF_CONTACT_1": {
            "name": "VF Contact - Heat Pump",
            "deviceId": "VF_CONTACT_1",
            "switchStatus": "ON",
            "toggleStatus": "OFF",
        },
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await select.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 4
    assert any(entity.entity_description.key == "app_system" for entity in entities)
    assert any(entity.entity_description.key == "CHLORINATOR" for entity in entities)
    assert all(entity.entity_description.key != "PUMP_SPEED" for entity in entities)


@pytest.mark.asyncio
async def test_climate_setup_creates_entities_for_spa_and_pool(hass):
    from custom_components.insnrg import climate

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "SPA_CONTROL": {
            "name": "Spa thermostat",
            "deviceId": "SPA_CONTROL",
            "thermostatStatus": {"value": 30, "valueMin": 10, "valueMax": 40},
            "temperatureSensorStatus": {"value": 27},
        },
        "POOL_CONTROL": {
            "name": "Water Thermostat",
            "deviceId": "POOL_CONTROL",
            "thermostatStatus": {"value": 28, "valueMin": 10, "valueMax": 40},
            "temperatureSensorStatus": {"value": 26},
        },
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await climate.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 2


@pytest.mark.asyncio
async def test_number_setup_creates_entities_for_ph_and_orp(hass):
    from custom_components.insnrg import number

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "PH": {"name": "pH", "deviceId": "PH", "thermostatStatus": {"setPoint": 7.4, "valueMin": 7.0, "valueMax": 7.8}},
        "ORP": {
            "name": "ORP",
            "deviceId": "ORP",
            "thermostatStatus": {"setPoint": 650, "valueMin": 550, "valueMax": 750},
        },
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await number.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 2


@pytest.mark.asyncio
async def test_number_setup_adds_pool_target_without_removing_climate_during_migration(hass):
    from custom_components.insnrg import number

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        }
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await number.async_setup_entry(hass, entry, add_entities)
    entities = add_entities.call_args[0][0]
    assert len(entities) == 1
    assert entities[0].unique_id == "insnrg_POOL_CONTROL"
    assert entities[0].native_value == 30.5


@pytest.mark.asyncio
async def test_number_setup_adds_separate_pool_and_spa_targets(hass):
    from custom_components.insnrg import number

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL", "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
        "SPA_CONTROL": {
            "deviceId": "SPA_CONTROL", "appSpaSetTemperature": 34.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await number.async_setup_entry(hass, entry, add_entities)
    entities = {entity.entity_description.key: entity for entity in add_entities.call_args[0][0]}
    assert entities["POOL_CONTROL"].unique_id == "insnrg_POOL_CONTROL"
    assert entities["POOL_CONTROL"].native_value == 30.5
    assert entities["SPA_CONTROL"].unique_id == "insnrg_SPA_CONTROL"
    assert entities["SPA_CONTROL"].native_value == 34.5


@pytest.mark.asyncio
async def test_sensor_setup_creates_pool_temp_and_ph_sensor(hass):
    from custom_components.insnrg import sensor

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        TEMP_SENSOR_KEY: {"name": "Pool Temp", "temperatureSensorStatus": {"value": 25}},
        "PH": {"name": "pH", "temperatureSensorStatus": {"value": 7.3}},
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    await sensor.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 6
    status = next(entity for entity in entities if entity.entity_description.key == "PUMP_SPEED_STATUS")
    assert status.unique_id == "insnrg_PUMP_SPEED_STATUS"


@pytest.mark.asyncio
async def test_switch_setup_creates_entities_for_switch_and_toggle_devices(hass):
    from custom_components.insnrg import switch

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "MODE": {
            "name": "Filter Pump",
            "switchStatus": "OFF",
            "toggleStatus": "OFF",
        },
        "VF_CONTACT_1": {"name": "VF Contact", "switchStatus": "", "toggleStatus": "ON"},
        "CUSTOM_BINARY": {"name": "Custom Binary", "switchStatus": "OFF", "toggleStatus": ""},
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    await switch.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 2
    entity_keys = {entity.entity_description.key for entity in entities}
    assert entity_keys == {"VF_CONTACT_1", "CUSTOM_BINARY"}


@pytest.mark.asyncio
async def test_switch_setup_creates_proxy_for_select_backed_devices(hass):
    from custom_components.insnrg import switch

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "MODE": {
            "name": "Filter Pump",
            "switchStatus": "OFF",
            "toggleStatus": "OFF",
        }
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    await switch.async_setup_entry(hass, entry, add_entities)

    entities = add_entities.call_args[0][0]
    assert len(entities) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected", [("ON", True), ("OFF", False), ("", None)])
async def test_spa_switch_and_select_coexist(hass, status, expected):
    """SPA uses a native switch while its existing selector remains available."""
    from custom_components.insnrg import select, switch

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {
        "SPA": {"name": "Spa Mode", "deviceId": "SPA", "switchStatus": status},
        "MODE": {"name": "Filter", "deviceId": "MODE", "switchStatus": "OFF"},
    }
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_switches, add_selects = MagicMock(), MagicMock()
    await switch.async_setup_entry(hass, entry, add_switches)
    with patch("custom_components.insnrg.select.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        await select.async_setup_entry(hass, entry, add_selects)

    switches = add_switches.call_args[0][0]
    assert len(switches) == 1
    spa = switches[0]
    assert type(spa) is switch.InsnrgPoolSwitch
    assert spa.unique_id == "insnrg_SPA"
    assert spa.is_on is expected
    selector = next(e for e in add_selects.call_args[0][0] if e.entity_description.key == "SPA")
    assert selector.unique_id == "insnrg_SPA"
    assert selector.options == ["ON", "OFF"]
    assert selector.current_option == (status or None)

    coordinator.data["SPA"]["switchStatus"] = "OFF" if status == "ON" else "ON"
    spa._update_is_on_from_coordinator()
    assert spa.is_on == (selector.current_option == "ON")


@pytest.mark.asyncio
async def test_no_spa_switch_when_not_reported(hass):
    from custom_components.insnrg import switch

    entry = _entry()
    coordinator = MagicMock()
    coordinator.data = {"MODE": {"name": "Filter", "switchStatus": "OFF"}}
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()
    await switch.async_setup_entry(hass, entry, add_entities)
    assert add_entities.call_args[0][0] == []
