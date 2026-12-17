from __future__ import annotations
import asyncio
from .call_api import InsnrgPool
from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import aiohttp_client
from . import InsnrgPoolEntity
from .const import DOMAIN, TEMPERATURE_TARGETS
from .polling_mixin import PollingMixin, STARTER_ICON
import logging
_LOGGER = logging.getLogger(__name__)
KEYS_TO_CHECK = ["PH", "ORP"]

async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Defer number setup to the shared number module."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    number_descriptions = []
    for key in KEYS_TO_CHECK:
        if key in coordinator.data:
            name = coordinator.data[key]['name']
            if coordinator.data[key]["thermostatStatus"]["valueMax"] > 0:
                name =  f"Set {key} Point"
            number_descriptions.append(NumberEntityDescription(
                key=key,
                name=name,
            ))
    entities = [
        InsnrgPoolNumber(coordinator, hass, config_entry, description)
        for description in number_descriptions
    ]
    for key, target in TEMPERATURE_TARGETS.items():
        if key in coordinator.data:
            entities.append(
                InsnrgTemperatureNumber(
                    coordinator,
                    hass,
                    config_entry,
                    NumberEntityDescription(key=key, name=f"{target['name']} Heater Target"),
                )
            )
    async_add_entities(entities, False)


class InsnrgTemperatureNumber(InsnrgPoolEntity, NumberEntity, PollingMixin):
    """Temperature setpoint reported by the selected system's app register."""

    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_step = 0.5

    def __init__(self, coordinator, hass, entry, description):
        super().__init__(coordinator, entry, description)
        self.insnrg_pool = InsnrgPool(
            aiohttp_client.async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
        )
        self.hass = hass
        self._target_field = TEMPERATURE_TARGETS[description.key]["field"]
        self._target_name = TEMPERATURE_TARGETS[description.key]["name"].lower()
        self._command_sequence = 0
        self._command_pending = False
        self._command_send_lock = asyncio.Lock()
        self._command_animation = None
        self._command_original_icon = getattr(self, "_attr_icon", None)
        self._command_revision = None
        self._attr_extra_state_attributes = {"command_status": "idle"}

    @property
    def native_min_value(self):
        return self.coordinator.data[self.entity_description.key]["thermostatStatus"]["valueMin"]

    @property
    def native_max_value(self):
        return self.coordinator.data[self.entity_description.key]["thermostatStatus"]["valueMax"]

    @property
    def native_value(self):
        data = (self.coordinator.data or {}).get(self.entity_description.key, {})
        return data.get(self._target_field)

    def _handle_coordinator_update(self):
        """Recognize a late readback without changing the reported value."""
        attrs = self._attr_extra_state_attributes
        if (
            attrs.get("command_status") == "unconfirmed"
            and self.coordinator.last_update_success
            and self.coordinator._system_revision == self._command_revision
            and self.native_value == attrs.get("requested_value")
        ):
            self._attr_extra_state_attributes = {**attrs, "command_status": "confirmed"}
        super()._handle_coordinator_update()

    async def async_set_native_value(self, value: float) -> None:
        """Send the upstream command and confirm the selected system's readback."""
        if not self.coordinator.last_update_success or self.native_value is None:
            raise HomeAssistantError(f"The selected system's {self._target_name} target is unavailable.")
        if value == self.native_value and not self._command_pending:
            return
        device_id = self.coordinator.data[self.entity_description.key]["deviceId"]
        self._command_sequence += 1
        sequence = self._command_sequence
        self._command_pending = True
        self._attr_extra_state_attributes = {
            "command_status": "pending",
            "requested_value": value,
        }
        revision = self.coordinator._system_revision
        self._command_revision = revision
        is_superseded = lambda: sequence != self._command_sequence

        def selected_system_value():
            if self.coordinator._system_revision != revision:
                raise HomeAssistantError(
                    f"The register system changed while confirming the {self._target_name} target."
                )
            return self.native_value if self.coordinator.last_update_success else None

        if self._command_animation:
            self._command_animation.cancel()
        original_icon = self._command_original_icon
        self._attr_icon = STARTER_ICON
        self.async_write_ha_state()
        animation_task = asyncio.create_task(self._async_animate_icon(self, original_icon))
        self._command_animation = animation_task
        confirmed = False
        try:
            async with self._command_send_lock:
                if is_superseded():
                    return
                if self.coordinator._system_revision != revision:
                    raise HomeAssistantError(
                        f"The register system changed before sending the {self._target_name} target."
                    )
                success = await self.insnrg_pool.set_thermostat_temp(value, device_id)
            if is_superseded():
                return
            if success:
                confirmed = await self._async_poll_for_state_change(
                    self, original_icon, value, selected_system_value,
                    entity_type="target temperature", animation_task=animation_task,
                    is_superseded=is_superseded,
                )
                if not confirmed and not is_superseded():
                    raise HomeAssistantError(
                        f"{self._target_name.title()} target change was not confirmed by the selected system."
                    )
            else:
                _LOGGER.error("Failed to set the temperature for %s.", self.entity_id)
                raise HomeAssistantError(f"{self._target_name.title()} target command failed.")
        except Exception:
            if not is_superseded():
                raise
        finally:
            animation_task.cancel()
            await asyncio.gather(animation_task, return_exceptions=True)
            if not is_superseded():
                self._command_pending = False
                self._command_animation = None
                self._attr_icon = original_icon
                self._attr_extra_state_attributes = {
                    "command_status": "confirmed" if confirmed else "unconfirmed",
                    "requested_value": value,
                }
                self.async_write_ha_state()


class InsnrgPoolNumber(InsnrgPoolEntity, NumberEntity, PollingMixin):
    """Number entity representing Insnrg Pool data."""
    def __init__(self, coordinator, hass, entry, description):
        """Initialize Insnrg Pool number."""
        super().__init__(coordinator, entry, description)
        self.insnrg_pool = InsnrgPool(
            aiohttp_client.async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
        )
        self.hass = hass # Required for polling mixin
    
    @property
    def mode(self) -> str | None:
        """Return the mode."""
        return "slider"

    @property
    def native_max_value(self) -> float | None:
        """Return the current temperature."""
        return self.coordinator.data[self.entity_description.key]["thermostatStatus"]["valueMax"]
    
    @property
    def native_min_value(self) -> float | None:
        """Return the current temperature."""
        return self.coordinator.data[self.entity_description.key]["thermostatStatus"]["valueMin"]

    @property
    def native_step(self) -> float:
        """Return the unit of measurement."""
        if self.entity_description.key == "ORP":
            return 10
        else:
            return 0.1

    @property
    def native_value(self) -> float | None:
        """Return the latest reported chemistry setpoint."""
        device = self.coordinator.data.get(self.entity_description.key, {})
        return device.get("thermostatStatus", {}).get("setPoint")
    
    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        original_icon = getattr(self, '_attr_icon', None) # Capture original icon
        self._attr_icon = STARTER_ICON # Set starter icon
        self.async_write_ha_state()

        deviceId = self.coordinator.data[self.entity_description.key]["deviceId"]
        api_call_task = asyncio.create_task(self.insnrg_pool.set_chemistry(value, deviceId))
        
        await asyncio.sleep(1.0) # Delay for 1 second before starting clock animation

        animation_task = asyncio.create_task(self._async_animate_icon(self, original_icon))
        try:
            success = await api_call_task
            if success:
                await self._async_poll_for_state_change(
                    self, original_icon, value, lambda: self.native_value,
                    entity_type="value", animation_task=animation_task,
                )
            else:
                _LOGGER.error(f"Failed to set the value for {self.entity_id}.")
        finally:
            animation_task.cancel()
            await asyncio.gather(animation_task, return_exceptions=True)
            self._attr_icon = original_icon
            self.async_write_ha_state()
