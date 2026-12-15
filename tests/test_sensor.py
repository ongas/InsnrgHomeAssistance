from unittest.mock import MagicMock
from datetime import datetime, timezone

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorEntityDescription, SensorStateClass
from homeassistant.const import CONF_EMAIL, UnitOfElectricPotential

from custom_components.insnrg.const import DOMAIN, LAST_MESSAGE_KEY, TEMP_SENSOR_KEY
from custom_components.insnrg.sensor import (
    LAST_MESSAGE_DESCRIPTION, InsnrgLastMessageSensor, InsnrgPoolSensor,
    InsnrgPoolTempSensor, async_setup_entry,
)


def test_last_message_sensor_exposes_timestamp_without_age_policy():
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    coordinator = MagicMock(data={LAST_MESSAGE_KEY: timestamp})
    sensor = InsnrgLastMessageSensor(coordinator, LAST_MESSAGE_DESCRIPTION)
    assert sensor.native_value == timestamp
    assert sensor.unique_id == "insnrg_LAST_MESSAGE_RECEIVED"
    assert sensor.entity_description.device_class == SensorDeviceClass.TIMESTAMP
    coordinator.data = {}
    assert sensor.native_value is None


def test_sensor_native_value_reads_temperature_sensor_status():
    coordinator = MagicMock()
    coordinator.data = {
        "PH": {"temperatureSensorStatus": {"value": 7.2}},
    }
    description = SensorEntityDescription(key="PH", name="pH Sensor")

    sensor = InsnrgPoolSensor(coordinator, "test@example.com", description)

    assert sensor.native_value == 7.2


def test_temp_sensor_native_value_and_unit():
    coordinator = MagicMock()
    coordinator.data = {
        TEMP_SENSOR_KEY: {"temperatureSensorStatus": {"value": 26.5}},
    }
    description = SensorEntityDescription(key=TEMP_SENSOR_KEY, name="Pool Temperature")

    sensor = InsnrgPoolTempSensor(coordinator, "test@example.com", description)

    assert sensor.native_value == 26.5
    assert sensor.native_unit_of_measurement == "°C"


@pytest.mark.parametrize("data", [
    {}, {"POOL_CONTROL": {}}, {"POOL_CONTROL": {"temperatureSensorStatus": None}},
])
def test_pool_temperature_missing_data_returns_unknown(data):
    coordinator = MagicMock(data=data)
    sensor = InsnrgPoolTempSensor(
        coordinator, "test@example.com", SensorEntityDescription(key=TEMP_SENSOR_KEY)
    )
    assert sensor.native_value is None


@pytest.mark.parametrize("key", ["PH", "ORP"])
@pytest.mark.parametrize(("value", "expected"), [
    ("7.3", 7.3), (650, 650.0), (None, None), ("", None),
    ("   ", None), ("not a number", None), ("NaN", None), ("inf", None),
])
def test_chemistry_values_are_finite_numbers_or_unknown(key, value, expected):
    coordinator = MagicMock()
    coordinator.data = {key: {"temperatureSensorStatus": {"value": value}}}
    sensor = InsnrgPoolSensor(coordinator, "test@example.com", SensorEntityDescription(key=key))
    assert sensor.native_value == expected


@pytest.mark.parametrize("data", [{}, {"PH": {}}, {"PH": {"temperatureSensorStatus": None}}])
def test_ph_missing_data_returns_unknown(data):
    coordinator = MagicMock(data=data)
    sensor = InsnrgPoolSensor(coordinator, "test@example.com", SensorEntityDescription(key="PH"))
    assert sensor.native_value is None


@pytest.mark.asyncio
async def test_chemistry_descriptions_include_sensor_metadata(hass):
    coordinator = MagicMock(data={
        "PH": {"name": "pH", "temperatureSensorStatus": {"value": 7.3}},
        "ORP": {"name": "ORP", "temperatureSensorStatus": {"value": 650}},
    })
    entry = MagicMock(entry_id="entry", data={CONF_EMAIL: "user@example.com"})
    hass.data[DOMAIN] = {"entry": coordinator}
    add_entities = MagicMock()
    await async_setup_entry(hass, entry, add_entities)
    entities = {entity.entity_description.key: entity for entity in add_entities.call_args.args[0]}
    ph = entities["PH"].entity_description
    orp = entities["ORP"].entity_description
    assert ph.device_class == SensorDeviceClass.PH
    assert ph.state_class == SensorStateClass.MEASUREMENT
    assert orp.device_class == SensorDeviceClass.VOLTAGE
    assert orp.state_class == SensorStateClass.MEASUREMENT
    assert orp.native_unit_of_measurement == UnitOfElectricPotential.MILLIVOLT
