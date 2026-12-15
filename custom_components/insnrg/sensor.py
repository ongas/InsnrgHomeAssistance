"""Sensor platform for the Insnrg Pool sensor."""
from __future__ import annotations
import logging
import math

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_EMAIL,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from . import InsnrgPoolEntity
from .const import DOMAIN, LAST_MESSAGE_KEY, TEMP_SENSOR_KEY

_LOGGER = logging.getLogger(__name__)
KEYS_TO_CHECK = ["PH", "ORP", TEMP_SENSOR_KEY]

TEMP_SENSOR_DESCRIPTION = SensorEntityDescription(
    key=TEMP_SENSOR_KEY,
    name="Pool Temperature",
    icon="mdi:pool-thermometer",
)

PUMP_SPEED_STATUS_DESCRIPTION = SensorEntityDescription(
    key="PUMP_SPEED_STATUS",
    name="Pump Speed Status",
    icon="mdi:pump",
)

LAST_MESSAGE_DESCRIPTION = SensorEntityDescription(
    key=LAST_MESSAGE_KEY,
    name="Last Message Received",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    icon="mdi:clock-check-outline",
)

async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Defer sensor setup to the shared sensor module."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    sersor_descriptions = []
    for key in KEYS_TO_CHECK:
        if key in coordinator.data:
            if key == TEMP_SENSOR_KEY:
                sersor_descriptions.append(TEMP_SENSOR_DESCRIPTION)
            else:
                sersor_descriptions.append(SensorEntityDescription(
                    key=key,
                    name=coordinator.data[key]['name'],
                    icon="mdi:flash" if key == "ORP" else "mdi:coolant-temperature",
                    device_class=SensorDeviceClass.PH if key == "PH" else SensorDeviceClass.VOLTAGE,
                    state_class=SensorStateClass.MEASUREMENT,
                    native_unit_of_measurement=UnitOfElectricPotential.MILLIVOLT if key == "ORP" else None,
                ))
    entities = [
        InsnrgPoolSensor(coordinator, config_entry.data[CONF_EMAIL], description)
        for description in sersor_descriptions if description.key != TEMP_SENSOR_KEY
    ]

    temp_entities = [
        InsnrgPoolTempSensor(coordinator, config_entry.data[CONF_EMAIL], description)
        for description in sersor_descriptions if description.key == TEMP_SENSOR_KEY
    ]

    entities.append(InsnrgPumpSpeedStatusSensor(coordinator, PUMP_SPEED_STATUS_DESCRIPTION))
    entities.append(InsnrgLastMessageSensor(coordinator, LAST_MESSAGE_DESCRIPTION))

    async_add_entities(entities + temp_entities, False)


class InsnrgLastMessageSensor(InsnrgPoolEntity, SensorEntity):
    """Latest live-record update for the selected app register system."""

    def __init__(self, coordinator, description):
        super().__init__(coordinator, None, description)
        self._attr_unique_id = f"{DOMAIN}_LAST_MESSAGE_RECEIVED"

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get(LAST_MESSAGE_KEY)


class InsnrgPumpSpeedStatusSensor(InsnrgPoolEntity, SensorEntity):
    """Always-readable status for reported pump-speed data."""

    def __init__(self, coordinator, description):
        super().__init__(coordinator, None, description)

    @property
    def available(self):
        """Keep diagnostics visible even when a coordinator refresh fails."""
        return True

    @property
    def native_value(self):
        """Describe data availability without inferring pump operation."""
        if not self.coordinator.last_update_success:
            return "Unable to refresh Insnrg data"
        device = self.coordinator.data.get("PUMP_SPEED")
        if isinstance(device, dict) and device.get("deviceId") == "PUMP_SPEED":
            return "Pump speed data available"
        return "Insnrg is not currently reporting pump-speed data"

class InsnrgPoolSensor(InsnrgPoolEntity, SensorEntity):
    """Sensor representing Insnrg Pool data."""
    @property
    def native_value(self):
        """State of the sensor."""
        device = self.coordinator.data.get(self.entity_description.key)
        if not isinstance(device, dict):
            return None
        status = device.get("temperatureSensorStatus")
        if not isinstance(status, dict):
            return None
        value = status.get("value")
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        try:
            numeric_value = float(value)
            if math.isfinite(numeric_value):
                return numeric_value
        except (ValueError, TypeError, OverflowError):
            pass
        _LOGGER.warning("Invalid %s value: %r", self.entity_description.key, value)
        return None

class InsnrgPoolTempSensor(InsnrgPoolEntity, SensorEntity):
    """Sensor representing Insnrg Pool Temperature data."""

    @property
    def native_value(self):
        """State of the sensor."""
        device = self.coordinator.data.get(self.entity_description.key)
        if not isinstance(device, dict):
            return None
        status = device.get("temperatureSensorStatus")
        return status.get("value") if isinstance(status, dict) else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit of measurement."""
        return UnitOfTemperature.CELSIUS
