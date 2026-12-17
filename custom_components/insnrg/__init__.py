"""The InsnrgPool integration."""

from datetime import timedelta
import asyncio
import logging
import async_timeout
from .call_api import InsnrgPool
from .exceptions import InsnrgPoolError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from .const import (
    ATTRIBUTION, CONF_POLL_INTERVAL, CONF_SYSTEM_ID, DEFAULT_POLL_INTERVAL,
    DOMAIN, LAST_MESSAGE_KEY, TEMPERATURE_TARGETS,
)

PLATFORMS = [Platform.SELECT, Platform.CLIMATE, Platform.SENSOR, Platform.NUMBER, Platform.SWITCH, Platform.BINARY_SENSOR]
_LOGGER = logging.getLogger(__name__)
async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Insnrg Pool from a config entry."""
    insnrg_pool = InsnrgPool(
        aiohttp_client.async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
    )
    auth_valid = await insnrg_pool.test_insnrg_pool_credentials()
    if not auth_valid:
        _LOGGER.error("Invalid authentication")
        return False
    coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.async_on_unload(entry.add_update_listener(coordinator.async_options_updated))
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True
async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
class InsnrgPoolEntity(CoordinatorEntity):
    """Implements a common class elements representing the Insnrg Pool component."""
    _attr_attribution = ATTRIBUTION
    def __init__(self, coordinator, email, description: EntityDescription) -> None:
        """Initialize insnrg pool sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_name = f"InsnrgPool {description.name}"
        self._attr_unique_id = f"{DOMAIN}_{description.key}"
class InsnrgPoolDataUpdateCoordinator(DataUpdateCoordinator):
    """Define an object to hold Insnrg Pool data."""
    def __init__(self, hass, entry):
        """Initialize."""
        self.insnrg_pool = InsnrgPool(
            aiohttp_client.async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
            entry.options.get(CONF_SYSTEM_ID),
        )
        self.hass = hass
        self.entry = entry
        self._system_revision = 0
        self._update_lock = asyncio.Lock()
        super().__init__(
            hass, _LOGGER, name=DOMAIN,
            update_interval=timedelta(minutes=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)),
        )

    async def async_options_updated(self, hass, entry):
        """Apply polling changes without reloading or changing equipment."""
        self.update_interval = timedelta(
            minutes=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )

    @staticmethod
    def _clear_register_readings(data):
        """Discard system-specific readings without mutating an in-flight result."""
        data = dict(data)
        data[LAST_MESSAGE_KEY] = None
        fields = [(key, target["field"]) for key, target in TEMPERATURE_TARGETS.items()]
        fields.append(("VF_CONTACT_1", "contactStatus"))
        for key, field in fields:
            if isinstance(data.get(key), dict):
                data[key] = {**data[key], field: None}
        return data

    async def async_select_system(self, system_id):
        """Persist the selection and refresh without exposing previous readings."""
        if system_id == self.entry.options.get(CONF_SYSTEM_ID):
            return
        self._system_revision += 1
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_SYSTEM_ID: system_id}
        )
        self.async_set_updated_data(self._clear_register_readings(self.data or {}))
        await self.async_request_refresh()

    async def _async_update_data(self):
        """Update data via library."""
        async with self._update_lock:
            revision = self._system_revision
            self.insnrg_pool.select_system(self.entry.options.get(CONF_SYSTEM_ID))
            async with async_timeout.timeout(60):
                try:
                    data = await self.insnrg_pool.get_insnrg_pool_data()
                except InsnrgPoolError as error:
                    _LOGGER.error("Insnrg Pool query did not complete")
                    raise UpdateFailed(error) from error
            if revision != self._system_revision:
                return self._clear_register_readings(data)
            return data
