"""Read-only hardware timer schedule tests."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from custom_components.insnrg.active_timers import active_timer_windows
from custom_components.insnrg.const import ACTIVE_TIMERS_KEY, TIMER_CONFIGURATION_URL
from custom_components.insnrg.sensor import ACTIVE_TIMERS_DESCRIPTION, InsnrgActiveTimersSensor


def rows(device="chlorinator"):
    values = {
        65056: 3, 65060: 7 * 256, 65061: 20 * 256,
        65072: 3, 65076: 9 * 256, 65077: 16 * 256,
        65088: 0, 65104: 0,
    }
    return [{"deviceType": device, "modbusReg": key, "modbusVal": [value]} for key, value in values.items()]


def at(hour):
    return datetime(2026, 12, 24, hour, tzinfo=timezone.utc)


def test_overlapping_timer_windows_and_local_timezone():
    assert active_timer_windows(rows(), "Australia/Melbourne", 1, 0, at(2)) is None
    assert active_timer_windows(rows(), "UTC", 1, 0, at(2)) == []
    assert active_timer_windows(rows(), "UTC", 1, 0, at(18)) == [
        {"number": 1, "start": "07:00", "end": "20:00"}
    ]


def test_timer_must_be_enabled_and_in_its_scheduled_period():
    records = rows()
    next(r for r in records if r["modbusReg"] == 65072)["modbusVal"] = [0]
    assert active_timer_windows(records, "UTC", 1, 0, at(7)) == [{"number": 1, "start": "07:00", "end": "20:00"}]
    assert active_timer_windows(records, "UTC", 1, 0, at(10)) == [{"number": 1, "start": "07:00", "end": "20:00"}]
    assert active_timer_windows(records, "UTC", 1, 0, at(20)) == []
    next(r for r in records if r["modbusReg"] == 65056)["modbusVal"] = [0]
    assert active_timer_windows(records, "UTC", 1, 0, at(10)) == []


def test_multiple_enabled_timers_show_only_the_current_one():
    records = rows()
    next(r for r in records if r["modbusReg"] == 65076)["modbusVal"] = [20 * 256]
    next(r for r in records if r["modbusReg"] == 65077)["modbusVal"] = [22 * 256]
    assert active_timer_windows(records, "UTC", 1, 0, at(10)) == [{"number": 1, "start": "07:00", "end": "20:00"}]
    assert active_timer_windows(records, "UTC", 1, 0, at(20)) == [{"number": 2, "start": "20:00", "end": "22:00"}]
    assert active_timer_windows(records, "UTC", 1, 0, at(22)) == []


def test_overnight_and_boundary():
    records = rows()
    next(r for r in records if r["modbusReg"] == 65060)["modbusVal"] = [22 * 256]
    next(r for r in records if r["modbusReg"] == 65061)["modbusVal"] = [6 * 256]
    assert active_timer_windows(records, "UTC", 1, 0, at(23)) == [{"number": 1, "start": "22:00", "end": "06:00"}]
    assert active_timer_windows(records, "UTC", 1, 0, at(6)) == []


def test_deduplicates_devices_and_includes_expansion_only_schedules():
    vi = rows()
    exp = rows("expansion")
    next(r for r in vi if r["modbusReg"] == 65072)["modbusVal"] = [0]
    assert active_timer_windows(vi + exp, "UTC", 1, 1, at(10)) is None
    assert active_timer_windows(exp, "UTC", 0, 1, at(18)) == [{"number": 1, "start": "07:00", "end": "20:00"}]
    next(r for r in exp if r["modbusReg"] == 65072)["modbusVal"] = [0]
    assert active_timer_windows(vi + exp, "UTC", 1, 1, at(10)) == [{"number": 1, "start": "07:00", "end": "20:00"}]
    next(r for r in exp if r["modbusReg"] == 65060)["modbusVal"] = [8 * 256]
    assert active_timer_windows(vi + exp, "UTC", 1, 1, at(10)) is None
    assert active_timer_windows(vi, "UTC", 1, 1, at(10)) is None


@pytest.mark.parametrize("problem", ["missing", "duplicate", "bad_time", "invalid_zone", "ambiguous_device"])
def test_incomplete_or_invalid_data_is_unknown(problem):
    records = rows()
    timezone_name, vi = "UTC", 1
    if problem == "missing":
        records = [row for row in records if row["modbusReg"] != 65104]
    elif problem == "duplicate":
        records.append(records[0])
    elif problem == "bad_time":
        records[1]["modbusVal"] = [25 * 256]
    elif problem == "invalid_zone":
        timezone_name = "invalid/zone"
    else:
        vi = None
    assert active_timer_windows(records, timezone_name, vi, 0, at(10)) is None


def test_sensor_shows_one_timer_and_app_link():
    coordinator = MagicMock()
    coordinator.data = {ACTIVE_TIMERS_KEY: [{"number": 1, "start": "07:00", "end": "20:00"}]}
    sensor = InsnrgActiveTimersSensor(coordinator, ACTIVE_TIMERS_DESCRIPTION)
    assert sensor.name == "InsnrgPool Active Timer"
    assert sensor.native_value == "Timer 1"
    assert sensor.extra_state_attributes["schedule"] == "07:00 – 20:00"
    assert sensor.extra_state_attributes["start_time"] == "07:00"
    assert sensor.extra_state_attributes["end_time"] == "20:00"
    assert TIMER_CONFIGURATION_URL == "https://www.insnrgapp.com/timers"
    assert sensor.extra_state_attributes["timer_configuration_url"] == TIMER_CONFIGURATION_URL
    coordinator.data[ACTIVE_TIMERS_KEY] = []
    assert sensor.native_value == "None"
    assert sensor.extra_state_attributes["schedule"] is None
    coordinator.data[ACTIVE_TIMERS_KEY] = [1, 2]
    assert sensor.native_value is None
    coordinator.data[ACTIVE_TIMERS_KEY] = None
    assert sensor.native_value is None
