"""The InsnrgPool integration."""

from datetime import datetime, timedelta, timezone
import asyncio
from inspect import signature
import logging
from time import monotonic
import async_timeout
from aiohttp import ClientError
from .call_api import InsnrgPool, LiveDataResult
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
    ACTIVE_TIMERS_KEY, ATTRIBUTION, CONF_AUTO_STALE_RECOVERY, CONF_POLL_INTERVAL, CONF_RECOVERY_COOLDOWN,
    CONF_STALE_MINUTES, CONF_STALE_RECOVERY, CONF_SYSTEM_ID, DEFAULT_POLL_INTERVAL,
    DEFAULT_RECOVERY_COOLDOWN, DEFAULT_STALE_MINUTES, DOMAIN,
    LAST_MESSAGE_KEY, TEMPERATURE_TARGETS,
)

PLATFORMS = [Platform.SELECT, Platform.CLIMATE, Platform.SENSOR, Platform.NUMBER, Platform.SWITCH, Platform.BINARY_SENSOR, Platform.BUTTON]
_LOGGER = logging.getLogger(__name__)
RECOVERY_READBACK_DELAY = 15
RECOVERY_READBACK_TIMEOUT = 20
MANUAL_READBACK_DELAYS = (15, 15, 30, 25)
MANUAL_READBACK_TIMEOUT = 90
_COORDINATOR_SUPPORTS_ENTRY = "config_entry" in signature(
    DataUpdateCoordinator.__init__
).parameters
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
    entry.async_on_unload(coordinator._stop_stale_checks)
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
        self._explicit_refresh_pending = False
        self._last_recovery_attempt = None
        self._manual_wake_pending = False
        self._manual_wake_task = None
        self.manual_wake_status = "idle"
        self._manual_wake_baseline = None
        self._stale_check = None
        self._stale_checks_stopped = False
        coordinator_options = {"config_entry": entry} if _COORDINATOR_SUPPORTS_ENTRY else {}
        super().__init__(
            hass, _LOGGER, name=DOMAIN,
            update_interval=timedelta(minutes=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)),
            **coordinator_options,
        )

    async def async_options_updated(self, hass, entry):
        """Apply polling changes without reloading or changing equipment."""
        self.update_interval = timedelta(
            minutes=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )
        self._schedule_stale_check(self.data, check_stale_now=True)

    def _cancel_stale_check(self):
        """Cancel the pending one-shot stale check, if any."""
        if self._stale_check is not None:
            self._stale_check.cancel()
            self._stale_check = None

    def _stop_stale_checks(self):
        """Prevent future checks after the config entry is unloaded."""
        self._stale_checks_stopped = True
        self._cancel_stale_check()
        if self._manual_wake_task is not None:
            self._manual_wake_task.cancel()

    async def async_shutdown(self):
        """Stop deadline checks along with the coordinator."""
        self._stop_stale_checks()
        await super().async_shutdown()

    def _schedule_stale_check(self, data, *, check_stale_now=False):
        """Schedule a single cloud read at the observed message's deadline."""
        self._cancel_stale_check()
        if (
            self._stale_checks_stopped
            or not self.entry.options.get(CONF_STALE_RECOVERY, False)
            or not self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False)
            or not isinstance(data, dict)
        ):
            return
        timestamp = data.get(LAST_MESSAGE_KEY)
        if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
            return
        deadline = timestamp + timedelta(
            minutes=self.entry.options.get(CONF_STALE_MINUTES, DEFAULT_STALE_MINUTES)
        )
        delay = (deadline - datetime.now(timezone.utc)).total_seconds()
        if delay <= 0 and not check_stale_now:
            return
        revision = self._system_revision
        selected = self.entry.options.get(CONF_SYSTEM_ID)

        def check():
            self._stale_check = None
            if (
                not self._stale_checks_stopped
                and revision == self._system_revision
                and selected == self.entry.options.get(CONF_SYSTEM_ID)
                and self.entry.options.get(CONF_STALE_RECOVERY, False)
                and self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False)
            ):
                _LOGGER.info("Checking Insnrg cloud data at stale-message deadline")
                self.hass.async_create_task(self.async_refresh())

        self._stale_check = asyncio.get_running_loop().call_later(max(0, delay), check)

    async def async_request_refresh(self):
        """Mark an explicit request, including one deferred by the debouncer."""
        self._explicit_refresh_pending = True
        await super().async_request_refresh()

    async def async_request_manual_live_data(self):
        """Request one live-data update for the currently selected system."""
        if self._manual_wake_pending or self._stale_checks_stopped:
            return LiveDataResult.FAILED
        self._manual_wake_pending = True
        self._set_manual_wake_status("requesting")
        revision = self._system_revision
        selected = self.entry.options.get(CONF_SYSTEM_ID)
        scheduled = False
        try:
            async with self._update_lock:
                def still_current():
                    return (
                        not self._stale_checks_stopped
                        and self._system_revision == revision
                        and self.entry.options.get(CONF_SYSTEM_ID) == selected
                    )

                if not still_current():
                    self._set_manual_wake_status("failed")
                    return LiveDataResult.FAILED
                # A manual wake overrides the stale threshold, but subsequent
                # automatic recovery must still observe the configured cooldown.
                self._last_recovery_attempt = monotonic()
                baseline = (self.data or {}).get(LAST_MESSAGE_KEY)
                self._manual_wake_baseline = baseline
                outcome = await self.insnrg_pool.request_live_data(still_current)
                if still_current() and outcome in (
                    LiveDataResult.ACCEPTED,
                    LiveDataResult.PARTIAL,
                    LiveDataResult.DELIVERY_UNKNOWN,
                ):
                    self._set_manual_wake_status("waiting")
                    self._manual_wake_task = self.hass.async_create_task(
                        self._async_manual_readback(baseline, revision, selected)
                    )
                    scheduled = True
                else:
                    self._set_manual_wake_status("failed")
                return outcome if still_current() else LiveDataResult.DELIVERY_UNKNOWN
        finally:
            if not scheduled:
                self._manual_wake_pending = False
                if self.manual_wake_status == "requesting":
                    self._set_manual_wake_status("failed")

    def _set_manual_wake_status(self, status):
        """Expose progress without changing the reported message timestamp."""
        self.manual_wake_status = status
        self.async_update_listeners()

    @staticmethod
    def _is_newer_message(value, baseline):
        return (
            isinstance(value, datetime)
            and value.utcoffset() is not None
            and (
                not isinstance(baseline, datetime)
                or baseline.utcoffset() is None
                or value > baseline
            )
        )

    async def _async_manual_readback(self, baseline, revision, selected):
        """Read the cloud for a bounded period without resending the wake-up."""
        def still_current():
            return (
                not self._stale_checks_stopped
                and self._system_revision == revision
                and self.entry.options.get(CONF_SYSTEM_ID) == selected
            )

        deadline = asyncio.get_running_loop().time() + MANUAL_READBACK_TIMEOUT
        try:
            for delay in MANUAL_READBACK_DELAYS:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(delay, remaining))
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    async with async_timeout.timeout(remaining):
                        async with self._update_lock:
                            if not still_current():
                                return
                            if self.manual_wake_status == "updated":
                                return
                            if self._is_newer_message(
                                (self.data or {}).get(LAST_MESSAGE_KEY), baseline
                            ):
                                self._set_manual_wake_status("updated")
                                return
                            try:
                                async with async_timeout.timeout(RECOVERY_READBACK_TIMEOUT):
                                    updated = await self.insnrg_pool.get_insnrg_pool_data()
                            except (InsnrgPoolError, ClientError, OSError, TimeoutError):
                                _LOGGER.warning("Insnrg manual readback failed")
                                continue
                            if not still_current():
                                return
                            if isinstance(updated, dict) and self._is_newer_message(
                                updated.get(LAST_MESSAGE_KEY), baseline
                            ):
                                self._schedule_stale_check(updated)
                                self.async_set_updated_data(updated)
                                self._set_manual_wake_status("updated")
                                return
                except TimeoutError:
                    break
            if still_current():
                self._set_manual_wake_status("no_new_message")
        except Exception:
            _LOGGER.exception("Insnrg manual readback stopped unexpectedly")
            if still_current():
                self._set_manual_wake_status("failed")
        finally:
            if self._manual_wake_task is asyncio.current_task():
                if not self._stale_checks_stopped and not still_current():
                    self._set_manual_wake_status("idle")
                self._manual_wake_pending = False
                self._manual_wake_task = None

    async def _async_recover_stale_data(self, data, revision, *, automatic=False):
        """Request live data when a successful cloud read remains stale."""
        if (
            revision != self._system_revision
            or self._stale_checks_stopped
            or not self.entry.options.get(CONF_STALE_RECOVERY, False)
            or (automatic and not self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False))
        ):
            return False
        timestamp = data.get(LAST_MESSAGE_KEY)
        if (
            not isinstance(timestamp, datetime)
            or timestamp.utcoffset() is None
            or datetime.now(timezone.utc) - timestamp
            < timedelta(minutes=self.entry.options.get(
                CONF_STALE_MINUTES, DEFAULT_STALE_MINUTES
            ))
        ):
            return False
        now = monotonic()
        if (
            self._last_recovery_attempt is not None
            and now - self._last_recovery_attempt < 60 * self.entry.options.get(
                CONF_RECOVERY_COOLDOWN, DEFAULT_RECOVERY_COOLDOWN
            )
        ):
            return False
        selected = self.entry.options.get(CONF_SYSTEM_ID)
        self._last_recovery_attempt = now
        def still_current():
            return (
                self._system_revision == revision
                and not self._stale_checks_stopped
                and self.entry.options.get(CONF_SYSTEM_ID) == selected
                and self.entry.options.get(CONF_STALE_RECOVERY, False)
                and (not automatic or self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False))
            )

        outcome = await self.insnrg_pool.request_live_data(still_current)
        if not still_current():
            return False
        if outcome == LiveDataResult.ACCEPTED:
            _LOGGER.info(
                "Requested Insnrg live data after a stale update; checking for a newer message"
            )
        elif outcome == LiveDataResult.PARTIAL:
            _LOGGER.warning(
                "Insnrg live-data request partially accepted; checking for a newer message"
            )
        elif outcome == LiveDataResult.DELIVERY_UNKNOWN:
            _LOGGER.warning(
                "Insnrg live-data request delivery unknown; checking for a newer message"
            )
        else:
            _LOGGER.warning("Unable to request Insnrg live data after a stale update")
        return bool(outcome)

    async def _async_recovery_readback(self, data, revision, *, automatic=False):
        """Read once after recovery without issuing another live-data request."""
        selected = self.entry.options.get(CONF_SYSTEM_ID)
        await asyncio.sleep(RECOVERY_READBACK_DELAY)
        if (
            revision != self._system_revision
            or self._stale_checks_stopped
            or selected != self.entry.options.get(CONF_SYSTEM_ID)
            or not self.entry.options.get(CONF_STALE_RECOVERY, False)
            or (automatic and not self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False))
        ):
            return data
        try:
            async with async_timeout.timeout(RECOVERY_READBACK_TIMEOUT):
                updated = await self.insnrg_pool.get_insnrg_pool_data()
        except (InsnrgPoolError, ClientError, OSError, TimeoutError):
            _LOGGER.warning("Insnrg recovery readback failed; retaining the last successful read")
            return data
        if revision != self._system_revision or selected != self.entry.options.get(CONF_SYSTEM_ID):
            return data
        old_timestamp = data.get(LAST_MESSAGE_KEY)
        new_timestamp = updated.get(LAST_MESSAGE_KEY)
        if (
            isinstance(new_timestamp, datetime)
            and new_timestamp.utcoffset() is not None
            and new_timestamp > old_timestamp
        ):
            _LOGGER.info("Insnrg recovery readback found a newer message")
            return updated
        _LOGGER.info("Insnrg recovery readback did not find a newer message")
        return data

    @staticmethod
    def _clear_register_readings(data):
        """Discard system-specific readings without mutating an in-flight result."""
        data = dict(data)
        data[LAST_MESSAGE_KEY] = None
        data[ACTIVE_TIMERS_KEY] = None
        fields = [(key, target["field"]) for key, target in TEMPERATURE_TARGETS.items()]
        fields.append(("VF_CONTACT_1", "contactStatus"))
        fields.append(("PUMP_SPEED", "speedTarget"))
        for key, field in fields:
            if isinstance(data.get(key), dict):
                data[key] = {**data[key], field: None}
        return data

    async def async_select_system(self, system_id):
        """Persist the selection and refresh without exposing previous readings."""
        if system_id == self.entry.options.get(CONF_SYSTEM_ID):
            return
        self._system_revision += 1
        self._cancel_stale_check()
        if self._manual_wake_task is not None:
            self._manual_wake_task.cancel()
            self._manual_wake_pending = False
            self._manual_wake_task = None
            self._set_manual_wake_status("idle")
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_SYSTEM_ID: system_id}
        )
        self.async_set_updated_data(self._clear_register_readings(self.data or {}))
        await self.async_request_refresh()

    async def _async_update_data(self):
        """Update data via library."""
        async with self._update_lock:
            explicit = self._explicit_refresh_pending
            self._explicit_refresh_pending = False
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
            if explicit or self.entry.options.get(CONF_AUTO_STALE_RECOVERY, False):
                if await self._async_recover_stale_data(data, revision, automatic=not explicit):
                    data = await self._async_recovery_readback(
                        data, revision, automatic=not explicit
                    )
            if revision != self._system_revision:
                return self._clear_register_readings(data)
            if self.manual_wake_status == "waiting" and self._is_newer_message(
                data.get(LAST_MESSAGE_KEY), self._manual_wake_baseline
            ):
                self._set_manual_wake_status("updated")
            self._schedule_stale_check(data)
            return data
