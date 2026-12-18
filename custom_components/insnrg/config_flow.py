"""Config flow for Insnrg Pool integration."""
import logging
from .call_api import InsnrgPool
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers import aiohttp_client
from .const import (
    CONF_AUTO_STALE_RECOVERY, CONF_POLL_INTERVAL, CONF_RECOVERY_COOLDOWN,
    CONF_STALE_MINUTES, CONF_STALE_RECOVERY, DEFAULT_POLL_INTERVAL,
    DEFAULT_RECOVERY_COOLDOWN, DEFAULT_STALE_MINUTES, DOMAIN,
)
_LOGGER = logging.getLogger(__name__)

class InsnrgPoolConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Insnrg Pool."""
    VERSION = 1
    def __init__(self) -> None:
        """Initialize Insnrg Pool config flow."""

    @staticmethod
    def async_get_options_flow(config_entry):
        """Expose per-installation options."""
        return InsnrgPoolOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_EMAIL])
            self._abort_if_unique_id_configured()
            _LOGGER.debug(
                "Configuring user: %s - Password hidden", user_input[CONF_EMAIL]
            )
            insnrg_pool = InsnrgPool(
                aiohttp_client.async_get_clientsession(self.hass),
                user_input[CONF_EMAIL],
                user_input[CONF_PASSWORD],
            )
            api_key_valid = await insnrg_pool.test_insnrg_pool_credentials()
            if not api_key_valid:
                errors["base"] = "invalid_auth"
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_EMAIL],
                    data={
                        CONF_EMAIL: user_input[CONF_EMAIL],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_EMAIL): str,
                    vol.Required(CONF_PASSWORD): str
                },
            ),
            errors=errors,
        )


class InsnrgPoolOptionsFlow(config_entries.OptionsFlow):
    """Configure polling without replacing other integration options."""

    def __init__(self, entry):
        self._entry = entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self._entry.options, **user_input}
            )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_POLL_INTERVAL,
                    default=self._entry.options.get(
                        CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
                vol.Required(
                    CONF_STALE_RECOVERY,
                    default=self._entry.options.get(CONF_STALE_RECOVERY, False),
                ): bool,
                vol.Required(
                    CONF_AUTO_STALE_RECOVERY,
                    default=self._entry.options.get(CONF_AUTO_STALE_RECOVERY, False),
                ): bool,
                vol.Required(
                    CONF_STALE_MINUTES,
                    default=self._entry.options.get(CONF_STALE_MINUTES, DEFAULT_STALE_MINUTES),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
                vol.Required(
                    CONF_RECOVERY_COOLDOWN,
                    default=self._entry.options.get(
                        CONF_RECOVERY_COOLDOWN, DEFAULT_RECOVERY_COOLDOWN
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
            }),
        )
