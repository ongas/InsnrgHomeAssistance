"""Controller-reported VF contact status, separate from its operating mode."""
from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    if "VF_CONTACT_1" in coordinator.data:
        async_add_entities([InsnrgVFContactStatus(coordinator)])


class InsnrgVFContactStatus(CoordinatorEntity, BinarySensorEntity):
    """Report controller contact status, not the operation of connected equipment."""

    entity_description = BinarySensorEntityDescription(
        key="VF_CONTACT_1_STATUS",
        name="InsnrgPool VF Contact - Heat Pump Status",
    )
    _attr_unique_id = f"{DOMAIN}_VF_CONTACT_1_STATUS"

    @property
    def is_on(self):
        device = self.coordinator.data.get("VF_CONTACT_1", {})
        return device.get("contactStatus")
