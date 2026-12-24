"""Resolve an unambiguous configured pump-speed target."""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_pump_speed(records, timezone_name, has_expansion, now=None):
    """Return selected preset and RPM, or None when they cannot be resolved.

    Values are targets, not motor telemetry. Only the Vi-owned pump is handled.
    Manual/spa combinations with conflicting targets are left unknown because
    their precedence has not been verified.
    """
    if not isinstance(records, list) or has_expansion not in (0, 1):
        return None

    values = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        device = record.get("deviceType")
        reg = record.get("modbusReg")
        value = record.get("modbusVal")
        if device not in ("chlorinator", "expansion") or type(reg) is not int:
            continue
        key = (device, reg)
        if key in values:
            return None
        if not isinstance(value, list) or len(value) != 1 or type(value[0]) is not int:
            continue
        values[key] = value[0]

    def vi(reg):
        return values.get(("chlorinator", reg))

    # Refuse to guess which device owns the pump if configuration is missing.
    if vi(65155) != 1 or (has_expansion and values.get(("expansion", 65155)) != 0):
        return None
    mode, spa, pump_mode = vi(65024), vi(65025), vi(65151)
    if mode not in (0, 1) or spa not in (0, 1):
        return None

    # The app writes manual selections as 0x0101 through 0x0401.
    manual_speed = (pump_mode >> 8) - 1 if pump_mode in (0x101, 0x201, 0x301, 0x401) else None
    if mode == 1:
        if manual_speed is None:
            return None
        speed = manual_speed
        if spa and vi(65156) != speed:
            return None
    elif spa:
        # A non-default manual selection may be a competing override.
        if pump_mode != 1 or vi(65156) not in (0, 1, 2, 3):
            return None
        speed = vi(65156)
    else:
        if pump_mode != 1 or not isinstance(timezone_name, str):
            return None
        try:
            zone = ZoneInfo(timezone_name)
        except (ValueError, ZoneInfoNotFoundError):
            return None
        now = now or datetime.now(zone)
        if now.utcoffset() is None:
            return None
        local_time = now.astimezone(zone)
        minute = local_time.hour * 60 + local_time.minute

        def clock(raw):
            if type(raw) is not int or not 0 <= raw <= 0xFFFF:
                return None
            hour, minutes = divmod(raw, 256)
            return hour * 60 + minutes if hour < 24 and minutes < 60 else None

        active = []
        for base in (65056, 65072, 65088, 65104):
            flags = vi(base)
            if type(flags) is not int:
                return None
            # Bit 0 enables the timer; bit 1 enables its chlorinator/pump.
            if flags & 3 != 3:
                continue
            start, end, speed = clock(vi(base + 4)), clock(vi(base + 5)), vi(base + 14)
            if start is None or end is None or start == end or speed not in (0, 1, 2, 3):
                return None
            is_active = start <= minute < end if start < end else minute >= start or minute < end
            if is_active:
                active.append(speed)
        if len(active) != 1:
            return None
        speed = active[0]
    # Configured valve speed overrides that differ from the selected speed are not
    # resolved here: without a verified active-override signal, don't guess.
    for reg in (65157, 65158, 65159, 65160):
        override = vi(reg)
        if override is None or (override != 0 and override != 256 + speed):
            return None
    rpm = vi(65147 + speed)
    if type(rpm) is not int or not 0 < rpm <= 10000:
        return None
    return {"preset": speed + 1, "rpm": rpm}
