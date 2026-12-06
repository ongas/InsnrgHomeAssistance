import importlib.util
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.climate import ClimateEntity, ClimateEntityDescription
from homeassistant.components.number import NumberEntityDescription
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, UnitOfTemperature
from homeassistant.util.unit_system import METRIC_SYSTEM

import custom_components.insnrg.climate as climate_module
from custom_components.insnrg.climate import InsnrgPoolClimate
from custom_components.insnrg.number import InsnrgPoolNumber


def _entry():
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "test@example.com", CONF_PASSWORD: "secret"}
    return entry


def test_climate_target_temperature_prefers_gg_pool_set_temperature(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "name": "Water Thermostat",
            "deviceId": "POOL_CONTROL",
            "thermostatStatus": {
                "ggPoolSetTemperature": 30,
                "value": 28,
                "valueMax": 40,
                "valueMin": 10,
            },
            "temperatureSensorStatus": {"value": 26.5},
        }
    }
    description = ClimateEntityDescription(key="POOL_CONTROL", name="Water Thermostat")

    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolClimate(coordinator, hass, _entry(), description)

    assert entity.native_target_temperature == 30
    assert entity.native_current_temperature == 26.5
    assert entity.native_temperature_unit == UnitOfTemperature.CELSIUS
    assert entity.max_temp == 40
    assert entity.min_temp == 10


def test_climate_exposes_legacy_properties_on_older_home_assistant(hass):
    if hasattr(ClimateEntity, "native_target_temperature"):
        pytest.skip("Legacy properties are supplied by newer Home Assistant")
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"value": 10, "valueMin": 10, "valueMax": 40},
            "temperatureSensorStatus": {"value": 22},
        }
    }
    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolClimate(coordinator, hass, _entry(), ClimateEntityDescription(key="POOL_CONTROL"))

    assert entity.target_temperature == 30.5
    assert entity.current_temperature == 22
    assert entity.temperature_unit == UnitOfTemperature.CELSIUS
    hass.config.units = METRIC_SYSTEM
    assert entity.state_attributes["temperature"] == 30.5
    assert entity.state_attributes["current_temperature"] == 22


def test_new_home_assistant_uses_native_properties_without_legacy_overrides():
    spec = importlib.util.spec_from_file_location(
        "custom_components.insnrg._climate_native_test", climate_module.__file__
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.object(ClimateEntity, "native_target_temperature", None, create=True):
        spec.loader.exec_module(module)

    for name in ("temperature_unit", "current_temperature", "target_temperature"):
        assert name not in module.InsnrgPoolClimate.__dict__
    for name in ("native_temperature_unit", "native_current_temperature", "native_target_temperature"):
        assert name in module.InsnrgPoolClimate.__dict__


def test_pool_target_tracks_app_data_and_never_falls_back_to_stale_voice_data(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "name": "Water Thermostat",
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 10,
            "thermostatStatus": {"value": 10, "valueMin": 10, "valueMax": 40},
            "temperatureSensorStatus": {"value": 22},
        }
    }
    description = ClimateEntityDescription(key="POOL_CONTROL", name="Water Thermostat")
    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolClimate(coordinator, hass, _entry(), description)

    assert entity.native_target_temperature == 10
    coordinator.data["POOL_CONTROL"]["appPoolSetTemperature"] = 30.5
    assert entity.native_target_temperature == 30.5
    coordinator.data["POOL_CONTROL"]["appPoolSetTemperature"] = None
    assert entity.native_target_temperature is None


@pytest.mark.asyncio
async def test_failed_pool_command_never_displays_unconfirmed_target(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 10,
            "thermostatStatus": {"value": 10},
        }
    }
    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolClimate(coordinator, hass, _entry(), ClimateEntityDescription(key="POOL_CONTROL"))
    entity.async_write_ha_state = MagicMock()

    async def fail_command(value, device_id):
        assert entity.native_target_temperature == 10
        assert value == 30.5
        return False

    entity.insnrg_pool.set_thermostat_temp = AsyncMock(side_effect=fail_command)
    with patch("custom_components.insnrg.climate.asyncio.sleep", new=AsyncMock()), \
         patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        await entity.async_set_temperature(temperature=30.5)
    assert entity.native_target_temperature == 10


def test_number_entity_reports_slider_bounds_and_steps(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "PH": {
            "name": "pH Sensor",
            "deviceId": "PH",
            "thermostatStatus": {
                "setPoint": 7.4,
                "valueMax": 7.8,
                "valueMin": 7.0,
            },
        },
        "ORP": {
            "name": "ORP Sensor",
            "deviceId": "ORP",
            "thermostatStatus": {
                "setPoint": 650,
                "valueMax": 750,
                "valueMin": 550,
            },
        },
    }

    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        ph_entity = InsnrgPoolNumber(
            coordinator,
            hass,
            _entry(),
            NumberEntityDescription(key="PH", name="Set PH Point"),
        )
        orp_entity = InsnrgPoolNumber(
            coordinator,
            hass,
            _entry(),
            NumberEntityDescription(key="ORP", name="Set ORP Point"),
        )

    assert ph_entity.mode == "slider"
    assert ph_entity.native_value == 7.4
    assert ph_entity.native_step == 0.1
    assert ph_entity.native_min_value == 7.0
    assert ph_entity.native_max_value == 7.8

    assert orp_entity.native_value == 650
    assert orp_entity.native_step == 10

    coordinator.data["PH"]["thermostatStatus"]["setPoint"] = 7.6
    coordinator.data["ORP"]["thermostatStatus"]["setPoint"] = 700
    assert ph_entity.native_value == 7.6
    assert orp_entity.native_value == 700
