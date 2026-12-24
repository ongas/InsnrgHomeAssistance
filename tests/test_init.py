import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.insnrg import (
    DOMAIN,
    InsnrgPoolDataUpdateCoordinator,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.insnrg.exceptions import InsnrgPoolError
from custom_components.insnrg.const import ACTIVE_TIMERS_KEY, CONF_POLL_INTERVAL, CONF_SYSTEM_ID, LAST_MESSAGE_KEY


def _entry():
    entry = MagicMock()
    entry.entry_id = "entry-1"
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret"}
    entry.options = {}
    return entry


@pytest.mark.asyncio
async def test_async_setup_entry_success(hass):
    entry = _entry()
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()), patch(
        "custom_components.insnrg.InsnrgPool"
    ) as pool_cls, patch(
        "custom_components.insnrg.InsnrgPoolDataUpdateCoordinator"
    ) as coordinator_cls:
        pool = pool_cls.return_value
        pool.test_insnrg_pool_credentials = AsyncMock(return_value=True)

        coordinator = coordinator_cls.return_value
        coordinator.async_config_entry_first_refresh = AsyncMock()

        ok = await async_setup_entry(hass, entry)

    assert ok is True
    assert hass.data[DOMAIN][entry.entry_id] is coordinator
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()


@pytest.mark.asyncio
async def test_async_setup_entry_invalid_auth(hass):
    entry = _entry()
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()), patch(
        "custom_components.insnrg.InsnrgPool"
    ) as pool_cls:
        pool = pool_cls.return_value
        pool.test_insnrg_pool_credentials = AsyncMock(return_value=False)

        ok = await async_setup_entry(hass, entry)

    assert ok is False
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.asyncio
async def test_async_unload_entry_removes_data(hass):
    entry = _entry()
    hass.data[DOMAIN] = {entry.entry_id: MagicMock()}
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

    ok = await async_unload_entry(hass, entry)

    assert ok is True
    assert entry.entry_id not in hass.data[DOMAIN]


@pytest.mark.asyncio
async def test_coordinator_update_data_error_raises_updatefailed(hass):
    entry = _entry()

    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)

    coordinator.insnrg_pool.get_insnrg_pool_data = AsyncMock(
        side_effect=InsnrgPoolError(500, "Server error")
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_selection_persists_and_clears_old_registers_before_refresh(hass):
    entry = _entry()
    entry.options = {"other": "keep", CONF_SYSTEM_ID: "old"}
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    original = {
        "POOL_CONTROL": {"appPoolSetTemperature": 32.5, "name": "Pool"},
        "SPA_CONTROL": {"appSpaSetTemperature": 37.5, "name": "Spa"},
        "VF_CONTACT_1": {"contactStatus": True},
        "PUMP_SPEED": {"speedTarget": {"preset": 3, "rpm": 2200}},
        ACTIVE_TIMERS_KEY: [{"number": 1, "start": "07:00", "end": "20:00"}],
        LAST_MESSAGE_KEY: "old timestamp",
    }
    coordinator.data = original
    coordinator.async_set_updated_data = MagicMock()
    coordinator.async_request_refresh = AsyncMock()

    await coordinator.async_select_system("active")

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, options={"other": "keep", CONF_SYSTEM_ID: "active"}
    )
    cleared = coordinator.async_set_updated_data.call_args.args[0]
    assert cleared["POOL_CONTROL"] == {"appPoolSetTemperature": None, "name": "Pool"}
    assert cleared["SPA_CONTROL"] == {"appSpaSetTemperature": None, "name": "Spa"}
    assert cleared["VF_CONTACT_1"]["contactStatus"] is None
    assert cleared["PUMP_SPEED"]["speedTarget"] is None
    assert cleared[ACTIVE_TIMERS_KEY] is None
    assert cleared[LAST_MESSAGE_KEY] is None
    assert original[LAST_MESSAGE_KEY] == "old timestamp"
    assert original["POOL_CONTROL"]["appPoolSetTemperature"] == 32.5
    assert original["SPA_CONTROL"]["appSpaSetTemperature"] == 37.5
    assert original["PUMP_SPEED"]["speedTarget"]["rpm"] == 2200
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_inflight_old_system_results_are_cleared(hass):
    entry = _entry()
    entry.options = {CONF_SYSTEM_ID: "old"}
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    started = asyncio.Event()
    finish = asyncio.Event()

    async def read_data():
        started.set()
        await finish.wait()
        return {"POOL_CONTROL": {"appPoolSetTemperature": 32.5},
                "SPA_CONTROL": {"appSpaSetTemperature": 37.5},
                "VF_CONTACT_1": {"contactStatus": True}, LAST_MESSAGE_KEY: "old timestamp",
                "PUMP_SPEED": {"speedTarget": {"preset": 2, "rpm": 1800}},
                ACTIVE_TIMERS_KEY: [{"number": 2, "start": "08:00", "end": "17:00"}]}

    coordinator.insnrg_pool.get_insnrg_pool_data = read_data
    task = asyncio.create_task(coordinator._async_update_data())
    await started.wait()
    coordinator._system_revision += 1
    entry.options = {CONF_SYSTEM_ID: "active"}
    finish.set()
    result = await task
    assert result["POOL_CONTROL"]["appPoolSetTemperature"] is None
    assert result["SPA_CONTROL"]["appSpaSetTemperature"] is None
    assert result["VF_CONTACT_1"]["contactStatus"] is None
    assert result["PUMP_SPEED"]["speedTarget"] is None
    assert result[ACTIVE_TIMERS_KEY] is None
    assert result[LAST_MESSAGE_KEY] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("options, expected", [
    ({}, 5),
    ({CONF_POLL_INTERVAL: 3, CONF_SYSTEM_ID: "system-a"}, 3),
    ({CONF_POLL_INTERVAL: 10, CONF_SYSTEM_ID: "system-b"}, 10),
])
async def test_poll_interval_is_per_entry(hass, options, expected):
    entry = _entry()
    entry.options = options
    with patch("custom_components.insnrg.aiohttp_client.async_get_clientsession", return_value=MagicMock()):
        coordinator = InsnrgPoolDataUpdateCoordinator(hass, entry)
    assert coordinator.update_interval == timedelta(minutes=expected)
    entry.options = {**options, CONF_POLL_INTERVAL: 3}
    await coordinator.async_options_updated(hass, entry)
    assert coordinator.update_interval == timedelta(minutes=3)
