from __future__ import annotations
import asyncio
from .call_api import InsnrgPool
from homeassistant.components.select import (
    SelectEntity,
    SelectEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import aiohttp_client
from . import InsnrgPoolEntity
from .const import CONF_SYSTEM_ID, DOMAIN, SYSTEMS_KEY
from .polling_mixin import PollingMixin, STARTER_ICON
import logging

_LOGGER = logging.getLogger(__name__)
VF_OFF_ATTEMPTS = 3
VF_REQUEST_TIMEOUT = 30
VF_CONFIRM_TIMEOUT = 60
VF_RETRY_DELAY = 5
KEYS_TO_CHECK = [
    "SPA",
    "MODE",
    "PUMP_SPEED",
    "CHLORINATOR",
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
]
LIGHT_MODE_LIST = []


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Defer select setup to the shared select module."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    if not hasattr(coordinator, "data") or not coordinator.data:
        _LOGGER.warning("Insnrg select setup: coordinator.data is missing or empty! Integration will not process any devices.")
        _LOGGER.debug(f"Coordinator object: {coordinator} (type: {type(coordinator)})")
        _LOGGER.debug(f"Coordinator dir: {dir(coordinator)}")
    else:
        device_keys = list(coordinator.data.keys())
        _LOGGER.info(f"Insnrg select setup: coordinator.data keys: {device_keys}")
    select_descriptions = []
    for key in KEYS_TO_CHECK:
        if key in getattr(coordinator, "data", {}) or key == "PUMP_SPEED":
            select_descriptions.append(
                SelectEntityDescription(
                    key=key,
                    name=coordinator.data[key]["name"] if key in coordinator.data else "Pump Speed",
                )
            )
    entities = [
        InsnrgPoolSelect(coordinator, hass, config_entry, description)
        for description in select_descriptions
    ]
    entities.append(InsnrgSystemSelect(coordinator, config_entry))
    async_add_entities(entities, False)


class InsnrgSystemSelect(InsnrgPoolEntity, SelectEntity):
    """Choose the account system used for app register readings only."""

    def __init__(self, coordinator, entry):
        super().__init__(
            coordinator, entry,
            SelectEntityDescription(key="app_system", name="App Register System", icon="mdi:pool"),
        )
        self._entry = entry

    @property
    def options(self):
        systems = (self.coordinator.data or {}).get(SYSTEMS_KEY, [])
        if not isinstance(systems, list):
            return []
        serials = [
            system["serial"] for system in systems
            if isinstance(system, dict) and isinstance(system.get("serial"), str)
            and system["serial"]
        ]
        return [serial for serial in serials if serials.count(serial) == 1]

    @property
    def current_option(self):
        selected = self._entry.options.get(CONF_SYSTEM_ID)
        if selected is not None:
            return selected if selected in self.options else None
        count = (self.coordinator.data or {}).get("_account_system_count")
        return self.options[0] if count == 1 and len(self.options) == 1 else None

    async def async_select_option(self, option: str) -> None:
        if option not in self.options:
            raise ValueError("System is not available")
        await self.coordinator.async_select_system(option)


class InsnrgPoolSelect(InsnrgPoolEntity, SelectEntity, PollingMixin):
    """Select representing Insnrg Pool data."""

    def __init__(self, coordinator, hass, entry, description):
        """Initialize Insnrg Pool select."""
        super().__init__(coordinator, entry, description)
        self.insnrg_pool = InsnrgPool(
            aiohttp_client.async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
        )
        self.hass = hass  # Required for polling mixin
        self._vf_command_lock = asyncio.Lock()
        self._vf_command_generation = 0
        if description.key == "VF_CONTACT_1":
            self._attr_extra_state_attributes = {
                "command_status": "idle",
                "command_attempt": 0,
                "command_max_attempts": 0,
            }

    def _set_vf_command_status(self, status, attempt, max_attempts):
        """Expose command progress separately from the controller-reported mode."""
        self._attr_extra_state_attributes = {
            "command_status": status,
            "command_attempt": attempt,
            "command_max_attempts": max_attempts,
        }
        self.async_write_ha_state()

    async def _async_set_vf_contact(self, option):
        """Confirm the VF contact mode; retry OFF independently of the caller."""
        self._vf_command_generation += 1
        generation = self._vf_command_generation
        max_attempts = VF_OFF_ATTEMPTS if option == "OFF" else 1
        async with self._vf_command_lock:
            if generation != self._vf_command_generation:
                raise HomeAssistantError("VF contact mode request superseded")
            original_icon = getattr(self, "_attr_icon", None)
            attempt = 0
            try:
                for attempt in range(1, max_attempts + 1):
                    if generation != self._vf_command_generation:
                        raise HomeAssistantError("VF contact mode request superseded")
                    device = self.coordinator.data.get("VF_CONTACT_1")
                    if not isinstance(device, dict) or device.get("deviceId") != "VF_CONTACT_1":
                        raise HomeAssistantError("VF contact mode is unavailable")
                    self._attr_icon = "mdi:autorenew" if attempt > 1 else STARTER_ICON
                    self._set_vf_command_status(
                        "retrying" if attempt > 1 else "requesting",
                        attempt, max_attempts,
                    )
                    try:
                        async with asyncio.timeout(VF_REQUEST_TIMEOUT):
                            await self.insnrg_pool.turn_the_switch(option, "VF_CONTACT_1")
                    except Exception:
                        _LOGGER.warning("VF contact mode request timed out or failed", exc_info=True)
                    if generation != self._vf_command_generation:
                        raise HomeAssistantError("VF contact mode request superseded")
                    try:
                        async with asyncio.timeout(VF_CONFIRM_TIMEOUT):
                            confirmed = await self._async_poll_for_state_change(
                                self, original_icon, option,
                                lambda: (
                                    self._get_current_option_from_coordinator()
                                    if self.coordinator.last_update_success else None
                                ),
                                entity_type="option",
                                polling_timeout=VF_CONFIRM_TIMEOUT,
                            )
                    except Exception:
                        _LOGGER.warning("VF contact mode confirmation failed", exc_info=True)
                        confirmed = False
                    if generation != self._vf_command_generation:
                        raise HomeAssistantError("VF contact mode request superseded")
                    if confirmed:
                        self._set_vf_command_status("confirmed", attempt, max_attempts)
                        return
                    if attempt < max_attempts:
                        self._attr_icon = "mdi:autorenew"
                        self._set_vf_command_status("retrying", attempt + 1, max_attempts)
                        await asyncio.sleep(VF_RETRY_DELAY)
                raise HomeAssistantError(
                    f"{self.entity_id} did not confirm {option} after {max_attempts} attempts"
                )
            except HomeAssistantError:
                if generation == self._vf_command_generation:
                    self._set_vf_command_status("failed", attempt, max_attempts)
                raise
            finally:
                self._attr_icon = original_icon
                self.async_write_ha_state()

    def _get_current_option_from_coordinator(self):
        """Helper to get the current option from coordinator data."""
        device = self.coordinator.data.get(self.entity_description.key)
        if not isinstance(device, dict):
            return None
        device_id = device.get("deviceId")
        if self.entity_description.key in ("PUMP_SPEED", "CHLORINATOR") and device_id != self.entity_description.key:
            return None
        if device_id in ("LIGHT_MODE", "PUMP_SPEED", "CHLORINATOR"):
            return device.get("modeValue") or None

        switch_status = str(device.get("switchStatus", "")).strip().upper()
        toggle_status = str(device.get("toggleStatus", "")).strip().upper()

        # MODE is the pool filter pump select where TIMER must be surfaced when
        # timer/toggle is active, even if switchStatus is also ON.
        if device_id == "MODE" and toggle_status == "ON":
            return "TIMER"

        # Prefer explicit power state when available; fall back to toggle for devices
        # that do not populate switchStatus.
        if switch_status == "ON":
            return "ON"
        elif switch_status == "OFF":
            return "OFF"
        elif toggle_status == "ON":
            return "TIMER"
        elif toggle_status == "OFF":
            return "OFF"
        return None

    @property
    def available(self):
        """A select is unavailable when its device is not reported."""
        key = self.entity_description.key
        device = self.coordinator.data.get(key)
        if not super().available or not isinstance(device, dict):
            return False
        if key in ("PUMP_SPEED", "CHLORINATOR"):
            return device.get("deviceId") == key
        return True

    @property
    def current_option(self):
        """Return the current selected option."""
        return self._get_current_option_from_coordinator()

    @property
    def options(self):
        """Return the list of available options."""
        key = self.entity_description.key
        available_keys = list(self.coordinator.data.keys())
        if key in ("PUMP_SPEED", "CHLORINATOR"):
            device = self.coordinator.data.get(key)
            if not isinstance(device, dict) or device.get("deviceId") != key:
                return []
        if key not in self.coordinator.data:
            _LOGGER.error(
                f"Key '{key}' not found in coordinator.data. Available keys: {available_keys}"
            )
            return []
        value = self.coordinator.data[key]
        if not isinstance(value, dict) or "deviceId" not in value:
            _LOGGER.warning(
                f"Key '{key}' found in coordinator.data but missing 'deviceId'. Value: {value}"
            )
            return []
        deviceId = value["deviceId"]
        if deviceId in ("PUMP_SPEED", "CHLORINATOR"):
            return value.get("modeList", [])
        timerDevices = [
            "TIMER_1_STATUS",
            "TIMER_2_STATUS",
            "TIMER_3_STATUS",
            "TIMER_4_STATUS",
            "TIMER_1_CHL",
            "TIMER_2_CHL",
            "TIMER_3_CHL",
            "TIMER_4_CHL",
        ]
        if deviceId == "LIGHT_MODE":
            return value.get("modeList", [])
        elif (
            deviceId == "SPA"
            or deviceId == "TIMERS"
            or any(item == deviceId for item in timerDevices)
        ):
            return ["ON", "OFF"]
        else:
            return ["ON", "OFF", "TIMER"]

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        if self.entity_description.key == "VF_CONTACT_1":
            await self._async_set_vf_contact(option)
            return
        device = self.coordinator.data.get(self.entity_description.key)
        if not isinstance(device, dict) or not device.get("deviceId"):
            _LOGGER.warning("Cannot select option: device %s is unavailable", self.entity_description.key)
            return
        deviceId = device["deviceId"]
        if self.entity_description.key in ("PUMP_SPEED", "CHLORINATOR") and deviceId != self.entity_description.key:
            _LOGGER.warning("Cannot select option: %s device is not reported", self.entity_description.key)
            return
        if deviceId in ("PUMP_SPEED", "CHLORINATOR") and option not in self.options:
            _LOGGER.warning("Ignoring unreported %s preset %r", deviceId, option)
            return
        original_icon = getattr(self, "_attr_icon", None)  # Capture original icon
        self._attr_icon = STARTER_ICON  # Set starter icon
        self.async_write_ha_state()

        if deviceId == "LIGHT_MODE":
            supportCmd = self.coordinator.data[self.entity_description.key][
                "supportCmd"
            ]
            api_call_task = asyncio.create_task(
                self.insnrg_pool.change_light_mode(option, supportCmd)
            )
        elif deviceId in ("PUMP_SPEED", "CHLORINATOR"):
            api_call_task = asyncio.create_task(
                self.insnrg_pool.set_pump_value(option, deviceId)
            )
        else:
            _LOGGER.info({option: option, deviceId: deviceId})
            api_call_task = asyncio.create_task(
                self.insnrg_pool.turn_the_switch(option, deviceId)
            )

        await asyncio.sleep(1.0)  # Delay for 1 second before starting clock animation

        animation_task = asyncio.create_task(
            self._async_animate_icon(self, original_icon)
        )
        try:
            success = await api_call_task
            if success:
                await self._async_poll_for_state_change(
                    self,
                    original_icon,
                    option,
                    lambda: self._get_current_option_from_coordinator(),
                    entity_type="option",
                    animation_task=animation_task,
                )
            else:
                _LOGGER.error(f"Failed to select the option for {self.entity_id}.")
        finally:
            animation_task.cancel()
            await asyncio.gather(animation_task, return_exceptions=True)
            self._attr_icon = original_icon
            self.async_write_ha_state()
