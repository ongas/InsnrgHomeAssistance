import importlib.util
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.climate import ClimateEntity, ClimateEntityDescription
from homeassistant.components.number import NumberEntityDescription, NumberMode
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_system import METRIC_SYSTEM

import custom_components.insnrg.climate as climate_module
from custom_components.insnrg.climate import InsnrgPoolClimate
from custom_components.insnrg.number import InsnrgPoolNumber, InsnrgTemperatureNumber as InsnrgPoolTemperatureNumber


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


def test_spa_climate_target_uses_app_data_not_current_temperature(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "SPA_CONTROL": {
            "appSpaSetTemperature": 34.5,
            "thermostatStatus": {"value": 19.5, "ggSpaSetTemperature": 34},
            "temperatureSensorStatus": {"value": 19.5},
        }
    }
    with patch("custom_components.insnrg.climate.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolClimate(
            coordinator, hass, _entry(), ClimateEntityDescription(key="SPA_CONTROL")
        )
    assert entity.native_target_temperature == 34.5
    assert entity.native_current_temperature == 19.5
    coordinator.data["SPA_CONTROL"]["appSpaSetTemperature"] = None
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


def test_pool_temperature_number_tracks_reported_app_target(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "_account_system_count": 1,
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {
                "value": 10, "ggPoolSetTemperature": 10, "valueMin": 10, "valueMax": 40
            },
        }
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )

    assert entity.native_value == 30.5
    assert entity.native_min_value == 10
    assert entity.native_max_value == 40
    assert entity.native_step == 0.5
    assert entity.mode == NumberMode.BOX
    assert entity.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    coordinator.data["POOL_CONTROL"]["appPoolSetTemperature"] = None
    assert entity.native_value is None
    del coordinator.data["POOL_CONTROL"]["appPoolSetTemperature"]
    assert entity.native_value is None


@pytest.mark.asyncio
async def test_pool_temperature_number_does_not_optimistically_change_target(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "_account_system_count": 1,
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        }
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=False)
    with patch("custom_components.insnrg.number.asyncio.sleep", new=AsyncMock()), \
         patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        with pytest.raises(HomeAssistantError, match="command failed"):
            await entity.async_set_native_value(31)
    entity.insnrg_pool.set_thermostat_temp.assert_awaited_once_with(31, "POOL_CONTROL")
    assert entity.native_value == 30.5


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmed", [True, False])
async def test_pool_temperature_number_requires_reported_confirmation(hass, confirmed):
    coordinator = MagicMock()
    coordinator.data = {
        "_account_system_count": 1,
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=True)
    entity._async_poll_for_state_change = AsyncMock(return_value=confirmed)
    with patch("custom_components.insnrg.number.asyncio.sleep", new=AsyncMock()), \
         patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        if confirmed:
            await entity.async_set_native_value(31)
        else:
            with pytest.raises(HomeAssistantError, match="not confirmed"):
                await entity.async_set_native_value(31)
    entity._async_poll_for_state_change.assert_awaited_once()
    assert entity.native_value == 30.5


@pytest.mark.asyncio
async def test_pool_temperature_number_uses_upstream_command_for_multiple_systems(hass):
    coordinator = MagicMock()
    coordinator.data = {
        "_account_system_count": 2,
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=True)
    entity._async_poll_for_state_change = AsyncMock(return_value=True)
    with patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        await entity.async_set_native_value(31)
    entity.insnrg_pool.set_thermostat_temp.assert_awaited_once_with(31, "POOL_CONTROL")
    assert entity.native_value == 30.5


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "update_success", "requested", "error"),
    [(None, True, 31, True), (30.5, False, 31, True), (30.5, True, 30.5, False)],
)
async def test_pool_temperature_number_does_not_send_without_valid_change(
    hass, target, update_success, requested, error
):
    coordinator = MagicMock()
    coordinator.last_update_success = update_success
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": target,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.insnrg_pool.set_thermostat_temp = AsyncMock()
    if error:
        with pytest.raises(HomeAssistantError, match="target is unavailable"):
            await entity.async_set_native_value(requested)
    else:
        await entity.async_set_native_value(requested)
    entity.insnrg_pool.set_thermostat_temp.assert_not_awaited()


@pytest.mark.asyncio
async def test_pool_temperature_number_ignores_readback_after_failed_refresh(hass):
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=True)

    async def poll_after_failed_refresh(*args, **kwargs):
        coordinator.data["POOL_CONTROL"]["appPoolSetTemperature"] = 31
        coordinator.last_update_success = False
        assert args[3]() is None
        return False

    entity._async_poll_for_state_change = AsyncMock(side_effect=poll_after_failed_refresh)
    with patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        with pytest.raises(HomeAssistantError, match="not confirmed"):
            await entity.async_set_native_value(31)


@pytest.mark.asyncio
async def test_pool_temperature_number_does_not_confirm_after_system_change(hass):
    coordinator = MagicMock()
    coordinator._system_revision = 1
    coordinator.data = {
        "POOL_CONTROL": {
            "deviceId": "POOL_CONTROL",
            "appPoolSetTemperature": 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="POOL_CONTROL")
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=True)

    async def poll_after_system_change(*args, **kwargs):
        coordinator._system_revision += 1
        return args[3]()

    entity._async_poll_for_state_change = AsyncMock(side_effect=poll_after_system_change)
    with patch.object(entity, "_async_animate_icon", new=AsyncMock()):
        with pytest.raises(HomeAssistantError, match="register system changed"):
            await entity.async_set_native_value(31)
    assert entity.native_value == 30.5


@pytest.mark.asyncio
@pytest.mark.parametrize("change_system", [False, True])
@pytest.mark.parametrize(
    ("key", "field"),
    [("POOL_CONTROL", "appPoolSetTemperature"), ("SPA_CONTROL", "appSpaSetTemperature")],
)
async def test_temperature_number_polls_real_readback(hass, change_system, key, field):
    coordinator = MagicMock()
    hass.loop.time.return_value = 0
    coordinator._system_revision = 1
    coordinator.last_update_success = True
    coordinator.data = {
        key: {
            "deviceId": key,
            field: 30.5,
            "thermostatStatus": {"valueMin": 10, "valueMax": 40},
        },
    }

    async def refresh():
        if change_system:
            coordinator._system_revision += 1
        coordinator.data[key][field] = 31

    coordinator.async_request_refresh = AsyncMock(side_effect=refresh)
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key=key)
        )
    entity.async_write_ha_state = MagicMock()
    entity.insnrg_pool.set_thermostat_temp = AsyncMock(return_value=True)
    with patch.object(entity, "_async_animate_icon", new=AsyncMock()), \
         patch("custom_components.insnrg.polling_mixin.asyncio.sleep", new=AsyncMock()):
        if change_system:
            with pytest.raises(HomeAssistantError, match="register system changed"):
                await entity.async_set_native_value(31)
        else:
            await entity.async_set_native_value(31)
    coordinator.async_request_refresh.assert_awaited_once()
    entity.insnrg_pool.set_thermostat_temp.assert_awaited_once_with(31, key)


@pytest.mark.asyncio
async def test_spa_target_unknown_never_sends_command(hass):
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {
        "SPA_CONTROL": {
            "deviceId": "SPA_CONTROL",
            "appSpaSetTemperature": None,
            "thermostatStatus": {"value": 19.5, "valueMin": 10, "valueMax": 40},
        }
    }
    with patch("custom_components.insnrg.number.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        entity = InsnrgPoolTemperatureNumber(
            coordinator, hass, _entry(), NumberEntityDescription(key="SPA_CONTROL")
        )
    entity.insnrg_pool.set_thermostat_temp = AsyncMock()
    assert entity.native_value is None
    with pytest.raises(HomeAssistantError, match="spa target is unavailable"):
        await entity.async_set_native_value(35)
    entity.insnrg_pool.set_thermostat_temp.assert_not_awaited()
