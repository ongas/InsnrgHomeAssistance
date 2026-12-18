"""Switch platform for the Insnrg Pool integration."""
from __future__ import annotations

import asyncio
import logging
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import InsnrgPoolEntity
from .const import DOMAIN
from .polling_mixin import PollingMixin, STARTER_ICON
_LOGGER = logging.getLogger(__name__)

ALLOWED_PROXY_DEVICE_IDS = {
    "VALVE_1",
    "VALVE_2",
    "VF_CONTACT_1",
}

SELECT_BACKED_DEVICE_IDS = {
    "SPA",
    "MODE",
    "TIMERS",
    "OUTLET_1",
    "OUTLET_2",
    "OUTLET_3",
    "OUTLET_HUB_3",
    "OUTLET_HUB_4",
    "OUTLET_HUB_5",
    "OUTLET_HUB_6",
    "VALVE_1",
    "VALVE_2",
    "VALVE_3",
    "VALVE_HUB_1",
    "VALVE_HUB_2",
    "VALVE_HUB_3",
    "VALVE_HUB_4",
    "LIGHT_MODE",
    "TIMER_1_STATUS",
    "TIMER_2_STATUS",
    "TIMER_3_STATUS",
    "TIMER_4_STATUS",
    "TIMER_1_CHL",
    "TIMER_2_CHL",
    "TIMER_3_CHL",
    "TIMER_4_CHL",
    "VF_CONTACT_1",
    "VF_CONTACT_HUB_1",
    "VF_CONTACT_HUB_2",
    "VF_CONTACT_HUB_3",
}


def _is_on_value(value) -> bool | None:
    """Normalize API power/toggle values to an on/off bool."""
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().upper()
    if normalized in {"ON", "TRUE", "1"}:
        return True
    if normalized in {"OFF", "FALSE", "0"}:
        return False
    return None


def _device_has_switch_state(device_data: dict) -> bool:
    """Return True when the device reports either power or toggle state."""
    return bool(device_data.get("switchStatus") or device_data.get("toggleStatus"))


def _device_is_select_backed(device_id: str, device_data: dict) -> bool:
    """Return True when the device should be controlled via select instead of switch."""
    mode_list = device_data.get("modeList")
    return device_id in SELECT_BACKED_DEVICE_IDS or (
        isinstance(mode_list, list) and len(mode_list) > 0
    )


def _device_current_option(device_data: dict) -> str | None:
    """Derive the select-like option from switch/toggle values."""
    switch_status = str(device_data.get("switchStatus", "")).strip().upper()
    toggle_status = str(device_data.get("toggleStatus", "")).strip().upper()

    if switch_status == "ON":
        return "ON"
    if switch_status == "OFF":
        return "OFF"
    if toggle_status == "ON":
        return "TIMER"
    if toggle_status == "OFF":
        return "OFF"
    return None


def _is_proxyable_select_device(device_id: str, device_data: dict) -> bool:
    """Return True when a select-backed device can be exposed as a proxy switch."""
    return _device_is_select_backed(device_id, device_data) and device_id in ALLOWED_PROXY_DEVICE_IDS


def _device_state_value(device_data: dict):
    """Return power state, falling back to toggle state for VF contacts."""
    return device_data.get("switchStatus") or device_data.get("toggleStatus")


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Defer switch setup to the shared switch module."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]

    entities = []

    # Dynamically discover all devices that support switching
    # by checking select-backed capability first, then binary switch/toggle state
    for device_id, device_data in coordinator.data.items():
        if isinstance(device_data, dict):
            if _is_proxyable_select_device(device_id, device_data):
                description = SwitchEntityDescription(
                    key=device_id,
                    name=f'{device_data["name"]} Switch',
                )
                new_switch = InsnrgPoolSelectProxySwitch(
                    coordinator,
                    config_entry.data[CONF_EMAIL],
                    description,
                    device_id,
                    hass,
                )
                entities.append(new_switch)
                _LOGGER.debug(
                    "Created proxy switch entity: %s (%s)",
                    new_switch.entity_id,
                    new_switch.name,
                )
                continue

            # SPA is a binary control even though its legacy select remains
            # available for compatibility. Control it directly, not via select.
            if device_id != "SPA" and _device_is_select_backed(device_id, device_data):
                _LOGGER.debug(
                    "Skipping switch entity for %s (%s): mode-capable device is select-backed",
                    device_id,
                    device_data.get("name", device_id),
                )
                continue

            if device_id != "SPA" and not _device_has_switch_state(device_data):
                continue

            description = SwitchEntityDescription(
                key=device_id,
                name=f'{device_data["name"]} Switch',
            )
            new_switch = InsnrgPoolSwitch(
                coordinator,
                config_entry.data[CONF_EMAIL],
                description,
                device_id,
                hass,
            )
            entities.append(new_switch)
            _LOGGER.debug("Created switch entity: %s (%s)", new_switch.entity_id, new_switch.name)

    _LOGGER.info(f"Insnrg switch setup: created {len(entities)} switch entities")
    # The coordinator already performed its first refresh during entry setup.
    # Updating before add would be mistaken for an explicitly requested refresh.
    async_add_entities(entities, False)


class SwitchCommandStatusMixin:
    """Expose command progress without changing the switch's on/off state."""

    def _init_command_status(self):
        self._command_sequence = 0
        self._active_commands = set()
        self._latest_command_result = "idle"
        self._latest_command_target = None
        self._attr_extra_state_attributes = {"command_status": "idle"}

    def _check_late_confirmation(self):
        """Recognize a requested state reported after an unconfirmed command."""
        if (self._active_commands or self._latest_command_result != "unconfirmed"
                or not self.coordinator.last_update_success):
            return
        device = self.coordinator.data.get(self._device_id)
        if isinstance(device, dict) and _device_current_option(device) == self._latest_command_target:
            self._latest_command_result = "confirmed"
            self._attr_extra_state_attributes = {"command_status": "confirmed"}

    async def _async_track_command(self, command, target):
        self._command_sequence += 1
        sequence = self._command_sequence
        self._latest_command_target = target
        self._active_commands.add(sequence)
        self._attr_extra_state_attributes = {"command_status": "pending"}
        self.async_write_ha_state()
        confirmed = False
        try:
            confirmed = await command
        finally:
            self._active_commands.remove(sequence)
            if sequence == self._command_sequence:
                self._latest_command_result = "confirmed" if confirmed else "unconfirmed"
            if not self._active_commands and self._latest_command_result == "confirmed":
                device = self.coordinator.data.get(self._device_id)
                reported = _device_current_option(device) if isinstance(device, dict) else None
                if not self.coordinator.last_update_success or reported != self._latest_command_target:
                    self._latest_command_result = "unconfirmed"
            status = "pending" if self._active_commands else self._latest_command_result
            self._attr_extra_state_attributes = {"command_status": status}
            self.async_write_ha_state()


class InsnrgPoolSwitch(InsnrgPoolEntity, SwitchEntity, PollingMixin, SwitchCommandStatusMixin):
    """Switch representing Insnrg Pool data."""

    def __init__(self, coordinator, email, description, device_id, hass):
        """Initialize Insnrg Pool switch."""
        super().__init__(coordinator, email, description)
        self._device_id = device_id
        self.hass = hass # Required for polling mixin
        self._init_command_status()
        self._update_is_on_from_coordinator()

    def _update_is_on_from_coordinator(self) -> None:
        """Sync _attr_is_on from latest coordinator data."""
        device = self.coordinator.data.get(self._device_id)
        self._attr_is_on = (
            _is_on_value(_device_state_value(device)) if isinstance(device, dict) else None
        )

    @property
    def available(self) -> bool:
        """A switch is unavailable when its device is no longer reported."""
        return bool(super().available and isinstance(self.coordinator.data.get(self._device_id), dict))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_is_on_from_coordinator()
        self._check_late_confirmation()
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on."""
        # Always return _attr_is_on for optimistic updates
        return self._attr_is_on

    async def async_turn_on(self, **kwargs) -> None:
        """Turn the switch on."""
        await self._async_track_command(self._async_turn_on(), "ON")

    async def _async_turn_on(self) -> bool:
        """Send and confirm an on command."""
        if not isinstance(self.coordinator.data.get(self._device_id), dict):
            _LOGGER.warning("Cannot turn on %s: device is not reported", self.entity_id)
            return False
        # Optimistic update
        self._attr_is_on = True
        self.async_write_ha_state()
        original_icon = getattr(self, '_attr_icon', None) # Capture original icon
        self._attr_icon = STARTER_ICON # Set starter icon
        self.async_write_ha_state()

        api_call_task = asyncio.create_task(
            self.coordinator.insnrg_pool.turn_the_switch("ON", self._device_id)
        )
        
        animation_task = None
        try:
            await asyncio.sleep(1.0) # Delay for 1 second before starting clock animation
            animation_task = asyncio.create_task(self._async_animate_icon(self, original_icon))
            success = await api_call_task
            if success:
                poll_success = await self._async_poll_for_state_change(
                    self,
                    original_icon,
                    "ON",
                    lambda: _device_state_value(self.coordinator.data.get(self._device_id) or {})
                    if self.coordinator.last_update_success else None,
                    entity_type="switchStatus",
                    animation_task=animation_task,
                )
                if not poll_success:
                    self._update_is_on_from_coordinator()
                    self.async_write_ha_state()
                return bool(poll_success)
            else:
                _LOGGER.error("Failed to turn ON %s.", self.entity_id)
                self._update_is_on_from_coordinator()
                self.async_write_ha_state()
                return False
        finally:
            if not api_call_task.done():
                api_call_task.cancel()
                await asyncio.gather(api_call_task, return_exceptions=True)
            if animation_task:
                animation_task.cancel()
                await asyncio.gather(animation_task, return_exceptions=True)
            self._attr_icon = original_icon
            self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        """Turn the switch off."""
        await self._async_track_command(self._async_turn_off(), "OFF")

    async def _async_turn_off(self) -> bool:
        """Send and confirm an off command."""
        if not isinstance(self.coordinator.data.get(self._device_id), dict):
            _LOGGER.warning("Cannot turn off %s: device is not reported", self.entity_id)
            return False
        # Optimistic update
        self._attr_is_on = False
        self.async_write_ha_state()
        original_icon = getattr(self, '_attr_icon', None) # Capture original icon
        self._attr_icon = STARTER_ICON # Set starter icon
        self.async_write_ha_state()

        api_call_task = asyncio.create_task(
            self.coordinator.insnrg_pool.turn_the_switch("OFF", self._device_id)
        )

        animation_task = None
        try:
            await asyncio.sleep(1.0) # Delay for 1 second before starting clock animation
            animation_task = asyncio.create_task(self._async_animate_icon(self, original_icon))
            success = await api_call_task
            if success:
                poll_success = await self._async_poll_for_state_change(
                    self,
                    original_icon,
                    "OFF",
                    lambda: _device_state_value(self.coordinator.data.get(self._device_id) or {})
                    if self.coordinator.last_update_success else None,
                    entity_type="switchStatus",
                    animation_task=animation_task,
                )
                if not poll_success:
                    self._update_is_on_from_coordinator()
                    self.async_write_ha_state()
                return bool(poll_success)
            else:
                _LOGGER.error("Failed to turn OFF %s.", self.entity_id)
                self._update_is_on_from_coordinator()
                self.async_write_ha_state()
                return False
        finally:
            if not api_call_task.done():
                api_call_task.cancel()
                await asyncio.gather(api_call_task, return_exceptions=True)
            if animation_task:
                animation_task.cancel()
                await asyncio.gather(animation_task, return_exceptions=True)
            self._attr_icon = original_icon
            self.async_write_ha_state()


class InsnrgPoolSelectProxySwitch(InsnrgPoolEntity, SwitchEntity, PollingMixin, SwitchCommandStatusMixin):
    """Switch proxy that controls a select-backed Insnrg device."""

    def __init__(self, coordinator, email, description, device_id, hass):
        """Initialize select proxy switch."""
        super().__init__(coordinator, email, description)
        self._device_id = device_id
        self.hass = hass
        self._linked_select_entity_id = None
        self._init_command_status()
        self._update_is_on_from_coordinator()

    def _get_linked_select_entity_id(self):
        """Resolve the select entity_id paired with this proxy switch by unique_id."""
        if self._linked_select_entity_id:
            return self._linked_select_entity_id

        try:
            registry = er.async_get(self.hass)
        except KeyError:
            return None
        for entry in er.async_entries_for_config_entry(registry, self.coordinator.entry.entry_id):
            if (
                entry.domain == "select"
                and entry.unique_id == self.unique_id
                and entry.disabled_by is None
            ):
                self._linked_select_entity_id = entry.entity_id
                return self._linked_select_entity_id

        return None

    def _get_select_option_from_state_machine(self):
        """Return select state option from HA state machine."""
        select_entity_id = self._get_linked_select_entity_id()
        if not select_entity_id:
            return None

        state = self.hass.states.get(select_entity_id)
        if state is None:
            return None

        return str(state.state).strip().upper()

    def _update_is_on_from_coordinator(self) -> None:
        """Sync _attr_is_on from latest coordinator data."""
        device = self.coordinator.data.get(self._device_id)
        current_option = _device_current_option(device) if isinstance(device, dict) else None
        self._attr_is_on = None if current_option is None else current_option == "ON"

    @property
    def available(self) -> bool:
        """A proxy is unavailable when its device is no longer reported."""
        return bool(super().available and isinstance(self.coordinator.data.get(self._device_id), dict))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_is_on_from_coordinator()
        self._check_late_confirmation()
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on."""
        return self._attr_is_on

    async def _async_set_target(self, target_mode: str) -> bool:
        """Set the proxy switch target mode and wait for coordinator confirmation."""
        if not isinstance(self.coordinator.data.get(self._device_id), dict):
            _LOGGER.warning("Cannot set %s: device is not reported", self.entity_id)
            return False
        select_entity_id = self._get_linked_select_entity_id()
        if not select_entity_id:
            _LOGGER.error("No linked select entity found for proxy switch %s.", self.entity_id)
            self._update_is_on_from_coordinator()
            self.async_write_ha_state()
            return False

        self._attr_is_on = target_mode == "ON"
        self.async_write_ha_state()
        original_icon = getattr(self, "_attr_icon", None)
        self._attr_icon = STARTER_ICON
        self.async_write_ha_state()

        api_call_task = asyncio.create_task(
            self.hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": select_entity_id, "option": target_mode},
                blocking=True,
            )
        )
        animation_task = None
        try:
            await asyncio.sleep(1.0)
            animation_task = asyncio.create_task(self._async_animate_icon(self, original_icon))
            try:
                await api_call_task
                success = True
            except Exception as err:
                _LOGGER.error(
                    "Failed to call select.select_option for %s -> %s: %s",
                    select_entity_id,
                    target_mode,
                    err,
                )
                success = False

            if success:
                poll_success = await self._async_poll_for_state_change(
                    self,
                    original_icon,
                    target_mode,
                    lambda: self._get_select_option_from_state_machine()
                    if self.coordinator.last_update_success else None,
                    entity_type="option",
                    animation_task=animation_task,
                )
                if not poll_success:
                    self._update_is_on_from_coordinator()
                    self.async_write_ha_state()
                return bool(poll_success)
            else:
                _LOGGER.error("Failed to set proxy switch %s to %s.", self.entity_id, target_mode)
                self._update_is_on_from_coordinator()
                self.async_write_ha_state()
                return False
        finally:
            if not api_call_task.done():
                api_call_task.cancel()
                await asyncio.gather(api_call_task, return_exceptions=True)
            if animation_task:
                animation_task.cancel()
                await asyncio.gather(animation_task, return_exceptions=True)
            self._attr_icon = original_icon
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        """Turn proxy switch on by setting select mode to ON."""
        await self._async_track_command(self._async_set_target("ON"), "ON")

    async def async_turn_off(self, **kwargs) -> None:
        """Turn proxy switch off by setting select mode to OFF."""
        await self._async_track_command(self._async_set_target("OFF"), "OFF")
