"""Manual diagnostics for the Insnrg Pool integration."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .call_api import LiveDataResult
from .const import DOMAIN


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Add a live-data request button for this config entry."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities([InsnrgWakeButton(coordinator, config_entry.entry_id)])


class InsnrgWakeButton(CoordinatorEntity, ButtonEntity):
    """Request a live-data update without changing pool equipment settings."""

    _attr_name = "Insnrg Request Live Data"
    _attr_icon = "mdi:cloud-refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_request_live_data"

    @property
    def available(self):
        """Keep recovery available when the latest coordinator update failed."""
        return not self.coordinator._stale_checks_stopped

    @property
    def extra_state_attributes(self):
        """Expose the progress of the latest manual wake-up."""
        return {"request_status": self.coordinator.manual_wake_status}

    async def async_press(self):
        """Send a single wake-up request and report failures."""
        outcome = await self.coordinator.async_request_manual_live_data()
        if outcome != LiveDataResult.ACCEPTED:
            raise HomeAssistantError(
                "Insnrg live-data request was not fully accepted; "
                "some requests may have been delivered."
            )
