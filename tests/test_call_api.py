from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone

import pytest
import json
from pathlib import Path

from custom_components.insnrg.call_api import CMD_URL, LOGIN_URL, SYSTEM_VALUES_URL, InsnrgPool
from custom_components.insnrg.const import LAST_MESSAGE_KEY


def _response(status, payload):
    resp = MagicMock()
    resp.status = status
    resp.json = AsyncMock(return_value=payload)
    return resp


@pytest.mark.asyncio
@pytest.mark.parametrize(("devices", "selection", "expected_system"), [
    ([{"serial": "first"}], None, "first"),
    ([{"serial": "first"}, {"serial": "second"}], "second", "second"),
])
async def test_last_message_uses_selected_system_live_records(devices, selection, expected_system):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": [
        {"deviceType": "chlorinator", "updatedAt": "2026-12-15T22:11:00Z"},
        {"deviceType": "expansion", "updatedAt": "2026-12-16T09:31:31+11:00"},
        {"updatedAt": "not a date"}, {"updatedAt": "2026-12-17T09:00:00"},
        None,
    ]}))
    api = InsnrgPool(session, "user", "password", system_id=selection)
    result = await api._get_last_message_received({
        "devices": devices, "auth": {"idToken": "token123"},
    })
    assert result == datetime(2026, 12, 15, 22, 31, 31, tzinfo=timezone.utc)
    session.post.assert_awaited_once_with(
        SYSTEM_VALUES_URL,
        headers={"Authorization": "Bearer token123"},
        json={"systemId": expected_system, "index": "getSystemValuesBySystemIdByIsLive",
              "isLive": 1, "operator": "eq"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("devices", "selection"), [
    ([], None),
    ([{"serial": "first"}, {"serial": "second"}], None),
    ([{"serial": "first"}], "missing"),
    ([{"serial": "first"}, {"serial": "first"}], "first"),
])
async def test_last_message_does_not_guess_system(devices, selection):
    session = MagicMock()
    session.post = AsyncMock()
    api = InsnrgPool(session, "user", "password", system_id=selection)
    assert await api._get_last_message_received({"devices": devices}) is None
    session.post.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "payload"), [
    (500, {}), (200, {}), (200, {"data": None}),
    (200, {"data": []}), (200, {"data": [{"updatedAt": "bad"}]}),
    (200, {"status": 0, "data": [{"updatedAt": "2026-12-16T09:00:00Z"}]}),
])
async def test_last_message_failure_returns_none(status, payload):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(status, payload))
    api = InsnrgPool(session, "user", "password")
    assert await api._get_last_message_received({
        "devices": [{"serial": "one"}], "auth": {"idToken": "token"},
    }) is None


@pytest.mark.asyncio
async def test_last_message_query_does_not_break_existing_data_on_failure():
    from aiohttp import ClientError
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        _response(200, {"auth": {"idToken": "token"}, "user": {"userId": "user"},
                        "devices": [{"serial": "one"}]}),
        _response(200, [{"name": "Timer", "deviceId": "TIMER",
                         "type": ["SWITCH"], "properties": []}]),
        ClientError("network error"),
    ])
    data = await InsnrgPool(session, "user", "password").get_insnrg_pool_data()
    assert data[LAST_MESSAGE_KEY] is None
    assert data["TIMER"]["name"] == "Timer"


@pytest.mark.asyncio
async def test_get_insnrg_pool_data_maps_power_and_toggle_statuses():
    login_payload = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
    }
    getall_payload = [
        {
            "name": "VF Contact - Heat Pump",
            "deviceId": "VF_CONTACT_1",
            "type": ["SWITCH"],
            "properties": [
                {"namespace": "Alexa.PowerController", "value": "ON"},
                {"namespace": "Alexa.ToggleController", "value": "OFF"},
            ],
        },
        {
            "name": "Spa Light",
            "deviceId": "OUTLET_HUB_4",
            "type": ["LIGHT"],
            "options": ["BLUE", "WHITE"],
            "properties": [
                {"namespace": "Alexa.PowerController", "value": "OFF"},
                {"namespace": "Alexa.ModeController", "value": "BLUE"},
            ],
        },
    ]

    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _response(200, login_payload),
            _response(200, getall_payload),
        ]
    )

    api = InsnrgPool(session, "user@example.com", "secret")
    data = await api.get_insnrg_pool_data()

    assert data["VF_CONTACT_1"]["switchStatus"] == "ON"
    assert data["VF_CONTACT_1"]["toggleStatus"] == "OFF"
    assert data["LIGHT_MODE"]["modeList"] == ["BLUE", "WHITE"]
    assert data["OUTLET_HUB_4"]["modeList"] == ["BLUE", "WHITE"]

    assert session.post.await_count == 2
    session.post.assert_any_await(LOGIN_URL, json={"userName": "user@example.com", "password": "secret"})
    session.post.assert_any_await(
        CMD_URL,
        headers={"Authorization": "token123"},
        json={"cmd": "getall", "userId": "user-1"},
    )


@pytest.mark.asyncio
async def test_get_insnrg_pool_data_defaults_when_namespaces_missing():
    login_payload = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
    }
    getall_payload = [
        {
            "name": "Timer",
            "deviceId": "TIMER_1_STATUS",
            "type": ["SWITCH"],
            "properties": [],
        }
    ]

    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _response(200, login_payload),
            _response(200, getall_payload),
        ]
    )

    api = InsnrgPool(session, "user@example.com", "secret")
    data = await api.get_insnrg_pool_data()

    assert data["TIMER_1_STATUS"]["switchStatus"] == ""
    assert data["TIMER_1_STATUS"]["toggleStatus"] == ""
    assert data["TIMER_1_STATUS"]["modeValue"] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "method_args"),
    [
        ("turn_the_switch", ("ON", "VF_CONTACT_1")),
        ("set_thermostat_temp", (28, "POOL_CONTROL")),
        ("set_chemistry", (7.4, "PH")),
    ],
)
async def test_write_methods_return_false_on_non_200(method_name, method_args):
    login_payload = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
    }

    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _response(200, login_payload),
            _response(500, {"error": "boom"}),
        ]
    )

    api = InsnrgPool(session, "user@example.com", "secret")
    method = getattr(api, method_name)

    ok = await method(*method_args)

    assert ok is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "method_args"),
    [
        ("turn_the_switch", ("ON", "VF_CONTACT_1")),
        ("set_thermostat_temp", (28, "POOL_CONTROL")),
        ("set_chemistry", (7.4, "PH")),
    ],
)
async def test_write_methods_return_false_on_exception(method_name, method_args):
    session = MagicMock()
    session.post = AsyncMock(side_effect=RuntimeError("network down"))

    api = InsnrgPool(session, "user@example.com", "secret")
    method = getattr(api, method_name)

    ok = await method(*method_args)

    assert ok is False


@pytest.mark.asyncio
async def test_get_insnrg_pool_data_with_realistic_fixture_payload():
    fixture_path = Path(__file__).parent / "fixtures" / "getall_sample.json"
    getall_payload = json.loads(fixture_path.read_text())
    login_payload = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
    }

    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _response(200, login_payload),
            _response(200, getall_payload),
        ]
    )

    api = InsnrgPool(session, "user@example.com", "secret")
    data = await api.get_insnrg_pool_data()

    assert data["VF_CONTACT_1"]["switchStatus"] == "ON"
    assert data["VF_CONTACT_1"]["toggleStatus"] == "OFF"
    assert data["POOL_CONTROL"]["temperatureSensorStatus"]["value"] == 8.5


@pytest.mark.asyncio
@pytest.mark.parametrize(("value", "expected"), [(0, False), (1, True), (2, None)])
async def test_vf_contact_status_comes_from_app_register(value, expected):
    login = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
        "devices": [{"serial": "system-1"}],
    }
    getall = [{
        "deviceId": "VF_CONTACT_1",
        "name": "VF Contact - Heat Pump",
        "type": ["SWITCH"],
        "properties": [{"namespace": "Alexa.PowerController", "value": "ON"}],
    }]
    registers = {"data": [
        {"deviceType": "expansion", "modbusReg": 168, "modbusVal": [1]},
        {"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": [value]},
    ]}
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        _response(200, login), _response(200, getall), _response(200, registers),
        _response(200, {"data": []}),
    ])

    data = await InsnrgPool(session, "user", "password").get_insnrg_pool_data()

    assert data["VF_CONTACT_1"]["switchStatus"] == "ON"
    assert data["VF_CONTACT_1"]["contactStatus"] is expected
    session.post.assert_any_await(
        SYSTEM_VALUES_URL,
        headers={"Authorization": "Bearer token123"},
        json={"systemId": "system-1", "index": "getBySystemIdByModbusReg",
              "fromReg": 168, "toReg": 168},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("devices", [[], [{"serial": "one"}, {"serial": "two"}]])
async def test_vf_contact_status_does_not_guess_system(devices):
    session = MagicMock()
    session.post = AsyncMock()
    api = InsnrgPool(session, "user", "password")

    assert await api._get_vf_contact_status({"devices": devices}) is None
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_vf_contact_status_failure_does_not_fabricate_state():
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(403, {}))
    api = InsnrgPool(session, "user", "password")

    assert await api._get_vf_contact_status({
        "devices": [{"serial": "system-1"}], "auth": {"idToken": "token123"}
    }) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("registers", [
    [],
    [{"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": []}],
    [{"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": ["ON"]}],
    [
        {"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": [0]},
        {"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": [1]},
    ],
])
async def test_vf_contact_status_rejects_missing_or_ambiguous_register(registers):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": registers}))
    api = InsnrgPool(session, "user", "password")

    assert await api._get_vf_contact_status({
        "devices": [{"serial": "system-1"}], "auth": {"idToken": "token123"}
    }) is None


@pytest.mark.asyncio
async def test_vf_contact_network_failure_is_nonfatal():
    from aiohttp import ClientError

    session = MagicMock()
    session.post = AsyncMock(side_effect=ClientError("network error"))
    api = InsnrgPool(session, "user", "password")

    assert await api._get_vf_contact_status({
        "devices": [{"serial": "system-1"}], "auth": {"idToken": "token123"}
    }) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_value", [[61], ["61"], 61, "61"])
async def test_pool_target_reads_the_app_register(raw_value):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": [
        {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": raw_value},
    ]}))
    api = InsnrgPool(session, "user", "password")

    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "system-1"}], "auth": {"idToken": "token123"}
    }, 65048) == 30.5
    session.post.assert_awaited_once_with(
        SYSTEM_VALUES_URL,
        headers={"Authorization": "Bearer token123"},
        json={"systemId": "system-1", "index": "getBySystemIdByModbusReg",
              "fromReg": 65048, "toReg": 65048},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_value", [[69], ["69"], 69, "69"])
async def test_spa_target_reads_selected_system_register(raw_value):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": [
        {"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": raw_value},
    ]}))
    api = InsnrgPool(session, "user", "password", system_id="two")

    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "one"}, {"serial": "two"}], "auth": {"idToken": "token123"}
    }, 65049) == 34.5
    session.post.assert_awaited_once_with(
        SYSTEM_VALUES_URL,
        headers={"Authorization": "Bearer token123"},
        json={"systemId": "two", "index": "getBySystemIdByModbusReg",
              "fromReg": 65049, "toReg": 65049},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("registers", [
    [],
    [{"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": []}],
    [{"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [True]}],
    [{"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [100]}],
    [{"deviceType": "expansion", "modbusReg": 65049, "modbusVal": [69]}],
    [
        {"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [69]},
        {"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [70]},
    ],
])
async def test_spa_target_rejects_unreliable_registers(registers):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": registers}))
    api = InsnrgPool(session, "user", "password")
    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "one"}], "auth": {"idToken": "token123"}
    }, 65049) is None


@pytest.mark.asyncio
async def test_refresh_attaches_app_target_to_spa_data():
    login = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
        "devices": [{"serial": "system-1"}],
    }
    getall = [{
        "deviceId": "SPA_CONTROL",
        "name": "Spa thermostat",
        "type": ["THERMOSTAT"],
        "properties": [{"namespace": "Alexa.ThermostatController", "value": {"value": 19.5}}],
    }]
    registers = {"data": [
        {"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [69]},
    ]}
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        _response(200, login), _response(200, getall), _response(200, registers),
        _response(200, {"data": []}),
    ])
    data = await InsnrgPool(session, "user", "password").get_insnrg_pool_data()
    assert data["SPA_CONTROL"]["appSpaSetTemperature"] == 34.5
    assert data["SPA_CONTROL"]["thermostatStatus"]["value"] == 19.5


@pytest.mark.asyncio
async def test_refresh_attaches_distinct_pool_and_spa_targets():
    login = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
        "devices": [{"serial": "one"}, {"serial": "two"}],
    }
    getall = [
        {"deviceId": key, "name": key, "type": ["THERMOSTAT"], "properties": []}
        for key in ("POOL_CONTROL", "SPA_CONTROL")
    ]
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        _response(200, login),
        _response(200, getall),
        _response(200, {"data": [
            {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [61]},
        ]}),
        _response(200, {"data": [
            {"deviceType": "chlorinator", "modbusReg": 65049, "modbusVal": [69]},
        ]}),
        _response(200, {"data": []}),
    ])
    data = await InsnrgPool(session, "user", "password", system_id="two").get_insnrg_pool_data()
    assert data["POOL_CONTROL"]["appPoolSetTemperature"] == 30.5
    assert data["SPA_CONTROL"]["appSpaSetTemperature"] == 34.5
    assert [call.kwargs["json"]["systemId"] for call in session.post.await_args_list[2:]] == ["two", "two", "two"]
    assert [call.kwargs["json"]["fromReg"] for call in session.post.await_args_list[2:4]] == [65048, 65049]


@pytest.mark.asyncio
async def test_refresh_attaches_app_target_to_pool_data():
    login = {
        "auth": {"idToken": "token123"},
        "user": {"userId": "user-1"},
        "devices": [{"serial": "system-1"}],
    }
    getall = [{
        "deviceId": "POOL_CONTROL",
        "name": "Water Thermostat",
        "type": ["THERMOSTAT"],
        "properties": [
            {"namespace": "Alexa.ThermostatController", "value": {"value": 10}},
        ],
    }]
    registers = {"data": [
        {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [61]},
    ]}
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        _response(200, login), _response(200, getall), _response(200, registers),
        _response(200, {"data": []}),
    ])

    data = await InsnrgPool(session, "user", "password").get_insnrg_pool_data()

    assert data["POOL_CONTROL"]["thermostatStatus"]["value"] == 10
    assert data["POOL_CONTROL"]["appPoolSetTemperature"] == 30.5


@pytest.mark.asyncio
@pytest.mark.parametrize("registers", [
    [],
    [{"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": []}],
    [{"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [True]}],
    [{"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [100]}],
    [
        {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [61]},
        {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [20]},
    ],
    [{"deviceType": "expansion", "modbusReg": 65048, "modbusVal": [61]}],
])
async def test_pool_target_rejects_unreliable_registers(registers):
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": registers}))
    api = InsnrgPool(session, "user", "password")

    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "system-1"}], "auth": {"idToken": "token123"}
    }, 65048) is None


@pytest.mark.asyncio
async def test_pool_target_is_not_guessed_with_multiple_systems():
    session = MagicMock()
    session.post = AsyncMock()
    api = InsnrgPool(session, "user", "password")

    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "one"}, {"serial": "two"}]
    }, 65048) is None
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_selected_system_uses_chlorinator_not_expansion_target():
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": [
        {"deviceType": "chlorinator", "modbusReg": 65048, "modbusVal": [61]},
        {"deviceType": "expansion", "modbusReg": 65048, "modbusVal": [20]},
    ]}))
    api = InsnrgPool(session, "user", "password", system_id="two")

    assert await api._get_temperature_setpoint({
        "devices": [{"serial": "one"}, {"serial": "two"}],
        "auth": {"idToken": "token123"},
    }, 65048) == 30.5
    assert session.post.await_args.kwargs["json"]["systemId"] == "two"


@pytest.mark.asyncio
@pytest.mark.parametrize("devices", [
    [{"serial": "one"}],
    [{"serial": "two"}, {"serial": "two"}],
])
async def test_selected_system_must_exist_exactly_once(devices):
    session = MagicMock()
    session.post = AsyncMock()
    api = InsnrgPool(session, "user", "password", system_id="two")

    assert await api._get_temperature_setpoint({"devices": devices}, 65048) is None
    assert await api._get_vf_contact_status({"devices": devices}) is None
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_selected_system_is_used_for_contact_register():
    session = MagicMock()
    session.post = AsyncMock(return_value=_response(200, {"data": [
        {"deviceType": "chlorinator", "modbusReg": 168, "modbusVal": [1]},
    ]}))
    api = InsnrgPool(session, "user", "password", system_id="two")

    assert await api._get_vf_contact_status({
        "devices": [{"serial": "one"}, {"serial": "two"}],
        "auth": {"idToken": "token123"},
    }) is True
    assert session.post.await_args.kwargs["json"]["systemId"] == "two"
