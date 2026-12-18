from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from custom_components.insnrg.config_flow import InsnrgPoolConfigFlow
from custom_components.insnrg.const import (
    CONF_AUTO_STALE_RECOVERY, CONF_POLL_INTERVAL, CONF_RECOVERY_COOLDOWN, CONF_STALE_MINUTES,
    CONF_STALE_RECOVERY, CONF_SYSTEM_ID,
)


@pytest.mark.asyncio
async def test_config_flow_shows_form_without_input():
    flow = InsnrgPoolConfigFlow()
    result = await flow.async_step_user()

    assert result["type"] == "form"
    assert result["step_id"] == "user"


@pytest.mark.asyncio
async def test_config_flow_creates_entry_on_valid_credentials():
    flow = InsnrgPoolConfigFlow()
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})

    with patch("custom_components.insnrg.config_flow.aiohttp_client.async_get_clientsession", return_value=MagicMock()), patch(
        "custom_components.insnrg.config_flow.InsnrgPool"
    ) as pool_cls:
        pool = pool_cls.return_value
        pool.test_insnrg_pool_credentials = AsyncMock(return_value=True)

        result = await flow.async_step_user(
            {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
        )

    assert result == {"type": "create_entry"}
    flow.async_create_entry.assert_called_once()


@pytest.mark.asyncio
async def test_config_flow_returns_invalid_auth_error():
    flow = InsnrgPoolConfigFlow()
    flow.hass = MagicMock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()

    with patch("custom_components.insnrg.config_flow.aiohttp_client.async_get_clientsession", return_value=MagicMock()), patch(
        "custom_components.insnrg.config_flow.InsnrgPool"
    ) as pool_cls:
        pool = pool_cls.return_value
        pool.test_insnrg_pool_credentials = AsyncMock(return_value=False)

        result = await flow.async_step_user(
            {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
        )

    assert result["type"] == "form"
    assert result["errors"]["base"] == "invalid_auth"


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [{}, {CONF_SYSTEM_ID: "system-a"}])
async def test_options_flow_preserves_existing_options(existing):
    entry = MagicMock(options=existing)
    flow = InsnrgPoolConfigFlow.async_get_options_flow(entry)
    form = await flow.async_step_init()
    assert form["data_schema"]({}) == {
        CONF_POLL_INTERVAL: 5, CONF_STALE_RECOVERY: False,
        CONF_AUTO_STALE_RECOVERY: False, CONF_STALE_MINUTES: 5, CONF_RECOVERY_COOLDOWN: 5,
    }
    for interval in (0, 61):
        with pytest.raises(vol.Invalid):
            form["data_schema"]({CONF_POLL_INTERVAL: interval})
    for interval in (0, 1441):
        with pytest.raises(vol.Invalid):
            form["data_schema"]({CONF_RECOVERY_COOLDOWN: interval})
    assert form["data_schema"]({CONF_RECOVERY_COOLDOWN: 2})[CONF_RECOVERY_COOLDOWN] == 2
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})
    await flow.async_step_init({CONF_POLL_INTERVAL: 3})
    flow.async_create_entry.assert_called_once_with(
        title="", data={**existing, CONF_POLL_INTERVAL: 3}
    )


@pytest.mark.asyncio
async def test_options_form_defaults_to_saved_poll_interval():
    entry = MagicMock(options={
        CONF_POLL_INTERVAL: 3, CONF_SYSTEM_ID: "system-b", CONF_RECOVERY_COOLDOWN: 2,
    })
    flow = InsnrgPoolConfigFlow.async_get_options_flow(entry)
    form = await flow.async_step_init()
    assert form["data_schema"]({}) == {
        CONF_POLL_INTERVAL: 3, CONF_STALE_RECOVERY: False,
        CONF_AUTO_STALE_RECOVERY: False, CONF_STALE_MINUTES: 5, CONF_RECOVERY_COOLDOWN: 2,
    }
