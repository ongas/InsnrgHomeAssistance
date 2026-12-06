from unittest.mock import MagicMock

import pytest

from custom_components.insnrg.binary_sensor import InsnrgVFContactStatus, async_setup_entry
from custom_components.insnrg.const import DOMAIN


@pytest.mark.asyncio
async def test_vf_status_sensor_tracks_status_not_mode(hass):
    entry = MagicMock()
    entry.entry_id = "entry-1"
    coordinator = MagicMock()
    coordinator.data = {"VF_CONTACT_1": {"switchStatus": "ON", "contactStatus": False}}
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    await async_setup_entry(hass, entry, add_entities)
    entity = add_entities.call_args.args[0][0]

    assert entity.is_on is False
    coordinator.data["VF_CONTACT_1"]["contactStatus"] = True
    assert entity.is_on is True
    coordinator.data["VF_CONTACT_1"]["contactStatus"] = None
    assert entity.is_on is None
    assert entity.unique_id == "insnrg_VF_CONTACT_1_STATUS"


@pytest.mark.asyncio
async def test_no_vf_status_sensor_without_vi_contact(hass):
    entry = MagicMock()
    entry.entry_id = "entry-1"
    coordinator = MagicMock()
    coordinator.data = {}
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    add_entities = MagicMock()

    await async_setup_entry(hass, entry, add_entities)

    add_entities.assert_not_called()
