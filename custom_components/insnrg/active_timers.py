"""Determine enabled hardware timer windows in the system's time zone."""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def active_timer_windows(records, timezone_name, has_vi, has_expansion, now=None):
    """Return the active timer and its local times, or None for incomplete data.

    Timer windows describe schedules, not whether the pump is operating.
    Identical schedules on configured devices are included once.
    """
    if not isinstance(records, list) or not isinstance(timezone_name, str):
        return None
    if has_vi not in (0, 1) or has_expansion not in (0, 1):
        return None
    devices = (["chlorinator"] if has_vi else []) + (["expansion"] if has_expansion else [])
    if not devices:
        return None
    try:
        zone = ZoneInfo(timezone_name)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    now = now or datetime.now(zone)
    if now.utcoffset() is None:
        return None
    local = now.astimezone(zone)
    minute = local.hour * 60 + local.minute
    values = {}
    relevant = {base + offset for base in (65056, 65072, 65088, 65104) for offset in (0, 4, 5)}
    for row in records:
        if not isinstance(row, dict):
            continue
        device, reg, raw = row.get("deviceType"), row.get("modbusReg"), row.get("modbusVal")
        if device not in devices or type(reg) is not int or reg not in relevant:
            continue
        key = (device, reg)
        if key in values or not isinstance(raw, list) or len(raw) != 1 or type(raw[0]) is not int:
            return None
        values[key] = raw[0]

    def clock(raw):
        if type(raw) is not int or not 0 <= raw <= 0xFFFF:
            return None
        hour, minutes = divmod(raw, 256)
        return hour * 60 + minutes if hour < 24 and minutes < 60 else None

    active = set()
    for device in devices:
        for number, base in enumerate((65056, 65072, 65088, 65104), 1):
            flags = values.get((device, base))
            if type(flags) is not int or not 0 <= flags <= 15:
                return None
            if not flags & 1:
                continue
            start = clock(values.get((device, base + 4)))
            end = clock(values.get((device, base + 5)))
            if start is None or end is None or start == end:
                return None
            if (start <= minute < end if start < end else minute >= start or minute < end):
                active.add((number, start, end))
    # The app validates timer periods as non-overlapping. Conflicting data
    # cannot identify a single active timer reliably.
    if len(active) > 1:
        return None
    return [
        {
            "number": number,
            "start": f"{start // 60:02d}:{start % 60:02d}",
            "end": f"{end // 60:02d}:{end % 60:02d}",
        }
        for number, start, end in active
    ]
