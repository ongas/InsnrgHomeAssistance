"""Tests for the best-effort, read-only timer-speed target."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.insnrg.call_api import InsnrgPool, SYSTEM_URL, SYSTEM_VALUES_URL
from custom_components.insnrg.pump_speed import resolve_pump_speed
from custom_components.insnrg.sensor import InsnrgPumpTimerSpeedSensor, PUMP_TIMER_SPEED_DESCRIPTION


def records(speed=2, rpm=2200):
    values = {
        65024: 0, 65025: 0, 65151: 1, 65155: 1,
        65056: 3, 65060: 7 * 256, 65061: 20 * 256, 65070: speed,
        65072: 0, 65088: 0, 65104: 0,
        65147: 1320, 65148: 1820, 65149: rpm, 65150: 2850,
        65157: 258, 65158: 258, 65159: 0, 65160: 0,
    }
    return [{"deviceType": "chlorinator", "modbusReg": reg, "modbusVal": [val]}
            for reg, val in values.items()]


def at(hour):
    return datetime(2026, 12, 24, hour, tzinfo=timezone.utc)


def timer_pump_speed(*args):
    target = resolve_pump_speed(*args)
    return target["rpm"] if target is not None else None


def test_active_timer_uses_system_timezone_and_current_preset_value():
    assert resolve_pump_speed(records(), "Australia/Melbourne", 0, at(2)) == {
        "preset": 3, "rpm": 2200
    }
    assert timer_pump_speed(records(), "Australia/Melbourne", 0, at(2)) == 2200
    assert timer_pump_speed(records(rpm=2250), "Australia/Melbourne", 0, at(2)) == 2250
    assert timer_pump_speed(records(), "UTC", 0, at(2)) is None


def test_changed_timer_selection_is_read_dynamically():
    rows = records(speed=1)
    for row in rows:
        if row["modbusReg"] in (65157, 65158):
            row["modbusVal"] = [257]
    assert timer_pump_speed(rows, "Australia/Melbourne", 0, at(2)) == 1820
    assert resolve_pump_speed(rows, "Australia/Melbourne", 0, at(2)) == {
        "preset": 2, "rpm": 1820
    }


def test_equal_preset_rpms_do_not_lose_the_selection():
    rows = records(speed=1)
    for row in rows:
        if row["modbusReg"] in (65157, 65158):
            row["modbusVal"] = [257]
        elif row["modbusReg"] == 65148:
            row["modbusVal"] = [2200]
    assert resolve_pump_speed(rows, "Australia/Melbourne", 0, at(2)) == {
        "preset": 2, "rpm": 2200
    }


def test_multiple_active_timers_are_not_guessed():
    rows = records()
    for row in rows:
        if row["modbusReg"] == 65072:
            row["modbusVal"] = [3]
    rows.extend([
        {"deviceType": "chlorinator", "modbusReg": reg, "modbusVal": [val]}
        for reg, val in [(65076, 8 * 256), (65077, 18 * 256), (65086, 1)]
    ])
    assert timer_pump_speed(rows, "Australia/Melbourne", 0, at(2)) is None


def test_enabled_timer_without_chlorinator_does_not_supply_pump_speed():
    rows = records()
    next(row for row in rows if row["modbusReg"] == 65056)["modbusVal"] = [1]
    assert timer_pump_speed(rows, "Australia/Melbourne", 0, at(2)) is None


def test_overnight_timer():
    rows = records()
    for row in rows:
        if row["modbusReg"] == 65060:
            row["modbusVal"] = [22 * 256]
        elif row["modbusReg"] == 65061:
            row["modbusVal"] = [6 * 256]
    assert timer_pump_speed(rows, "UTC", 0, at(23)) == 2200
    assert timer_pump_speed(rows, "UTC", 0, at(2)) == 2200
    assert timer_pump_speed(rows, "UTC", 0, at(12)) is None


@pytest.mark.parametrize(("selection", "rpm"), [
    (1, 1320), (2, 1820), (3, 2200), (4, 2850),
])
def test_manual_selection_uses_preset_without_timer_or_timezone(selection, rpm):
    rows = records()
    for row in rows:
        if row["modbusReg"] == 65024:
            row["modbusVal"] = [1]
        elif row["modbusReg"] == 65151:
            row["modbusVal"] = [selection * 256 + 1]
        elif row["modbusReg"] in (65157, 65158):
            row["modbusVal"] = [255 + selection]
    assert resolve_pump_speed(rows, None, 0, at(2)) == {"preset": selection, "rpm": rpm}


@pytest.mark.parametrize(("selection", "rpm"), [
    (0, 1320), (1, 1820), (2, 2200), (3, 2850),
])
def test_spa_selection_uses_preset(selection, rpm):
    rows = records()
    for row in rows:
        if row["modbusReg"] == 65025:
            row["modbusVal"] = [1]
        elif row["modbusReg"] in (65157, 65158):
            row["modbusVal"] = [256 + selection]
    rows.append({"deviceType": "chlorinator", "modbusReg": 65156, "modbusVal": [selection]})
    assert resolve_pump_speed(rows, None, 0, at(2)) == {"preset": selection + 1, "rpm": rpm}


def test_conflicting_spa_and_manual_targets_are_unknown():
    rows = records()
    for row in rows:
        if row["modbusReg"] in (65024, 65025):
            row["modbusVal"] = [1]
        elif row["modbusReg"] == 65151:
            row["modbusVal"] = [0x301]
    spa = {"deviceType": "chlorinator", "modbusReg": 65156, "modbusVal": [1]}
    rows.append(spa)
    assert timer_pump_speed(rows, "UTC", 0, at(2)) is None
    spa["modbusVal"] = [2]
    assert timer_pump_speed(rows, "UTC", 0, at(2)) == 2200


@pytest.mark.parametrize(("reg", "value"), [
    (65024, 2), (65024, 3), (65025, 2),
    (65151, 0x100), (65151, 0x501), (65156, 4), (65157, 257),
])
def test_spa_invalid_state_or_conflicting_override_is_unknown(reg, value):
    rows = records()
    next(row for row in rows if row["modbusReg"] == 65025)["modbusVal"] = [1]
    rows.append({"deviceType": "chlorinator", "modbusReg": 65156, "modbusVal": [2]})
    next(row for row in rows if row["modbusReg"] == reg)["modbusVal"] = [value]
    assert timer_pump_speed(rows, "UTC", 0, at(2)) is None


@pytest.mark.parametrize(("reg", "value"), [
    (65024, 1), (65025, 1), (65151, 513), (65155, 0),
    (65070, 9), (65157, 257),
])
def test_returns_unknown_when_source_or_override_is_ambiguous(reg, value):
    rows = records()
    next(row for row in rows if row["modbusReg"] == reg)["modbusVal"] = [value]
    assert timer_pump_speed(rows, "Australia/Melbourne", 0, at(2)) is None


def test_duplicate_or_missing_records_and_second_pump_do_not_guess():
    rows = records()
    assert timer_pump_speed(rows + [rows[0]], "Australia/Melbourne", 0, at(2)) is None
    assert timer_pump_speed(rows, "Australia/Melbourne", 1, at(2)) is None
    assert timer_pump_speed(rows, "invalid/timezone", 0, at(2)) is None
    rows.append({"deviceType": "expansion", "modbusReg": 65155, "modbusVal": [0]})
    assert timer_pump_speed(rows, "Australia/Melbourne", 1, at(2)) == 2200


def response(status, data):
    result = MagicMock(status=status)
    result.json = AsyncMock(return_value=data)
    return result


def test_sensor_reflects_new_data_and_missing_data():
    coordinator = MagicMock()
    coordinator.data = {"PUMP_SPEED": {"deviceId": "PUMP_SPEED", "speedTarget": {"rpm": 2200, "preset": 3}}}
    sensor = InsnrgPumpTimerSpeedSensor(coordinator, PUMP_TIMER_SPEED_DESCRIPTION)
    assert sensor.native_value == 2200
    assert sensor.extra_state_attributes["selected_speed"] == "Pump Speed 3"
    coordinator.data["PUMP_SPEED"]["speedTarget"] = {"rpm": 1820, "preset": 2}
    assert sensor.native_value == 1820
    assert sensor.extra_state_attributes["selected_speed"] == "Pump Speed 2"
    coordinator.data["PUMP_SPEED"]["speedTarget"] = None
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["selected_speed"] is None
    coordinator.data = {}
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["selected_speed"] is None


@pytest.mark.asyncio
async def test_ambiguous_system_never_requests_registers():
    session = MagicMock()
    session.post = AsyncMock()
    api = InsnrgPool(session, "user", "password")
    result = await api._get_timer_pump_speed({
        "devices": [{"serial": "first"}, {"serial": "second"}],
        "auth": {"idToken": "token"},
    })
    assert result is None
    session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_queries_only_the_selected_system():
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        response(200, {"status": 1, "data": {"tz": "UTC", "hasExpansionBox": 0}}),
        response(200, {"status": 1, "data": []}),
    ])
    api = InsnrgPool(session, "user", "password", system_id="second")
    login = {"auth": {"idToken": "token"}, "devices": [
        {"serial": "first"}, {"serial": "second"},
    ]}
    assert await api._get_timer_pump_speed(login) == {"speed": None, "timers": None}
    assert session.post.await_args_list[0].args[0] == SYSTEM_URL
    assert session.post.await_args_list[0].kwargs["json"] == {"systemId": "second"}
    assert session.post.await_args_list[1].args[0] == SYSTEM_VALUES_URL
    assert session.post.await_args_list[1].kwargs["json"]["systemId"] == "second"


@pytest.mark.asyncio
async def test_register_read_includes_active_timer_schedule(monkeypatch):
    from custom_components.insnrg import active_timers

    monkeypatch.setattr(active_timers, "datetime", MagicMock(now=MagicMock(return_value=at(2))))
    session = MagicMock()
    session.post = AsyncMock(side_effect=[
        response(200, {"status": 1, "data": {
            "tz": "Australia/Melbourne", "hasVi": 1, "hasExpansionBox": 0,
        }}),
        response(200, {"status": 1, "data": records()}),
    ])
    api = InsnrgPool(session, "user", "password")
    login = {"auth": {"idToken": "token"}, "devices": [{"serial": "first"}]}
    result = await api._get_timer_pump_speed(login)
    assert result["timers"] == [{"number": 1, "start": "07:00", "end": "20:00"}]
