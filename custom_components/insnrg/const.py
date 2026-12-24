"""Constants for the Insnrg Pool integration."""
DOMAIN = "insnrg"
ATTRIBUTION = "Insnrg Pool Data"
TEMP_SENSOR_KEY = "POOL_CONTROL"
CONF_SYSTEM_ID = "system_id"
CONF_POLL_INTERVAL = "poll_interval_minutes"
DEFAULT_POLL_INTERVAL = 5
CONF_STALE_RECOVERY = "stale_recovery"
CONF_AUTO_STALE_RECOVERY = "auto_stale_recovery"
CONF_RECOVERY_COOLDOWN = "recovery_cooldown_minutes"
DEFAULT_RECOVERY_COOLDOWN = 5
CONF_STALE_MINUTES = "stale_after_minutes"
DEFAULT_STALE_MINUTES = 5
SYSTEMS_KEY = "_account_systems"
LAST_MESSAGE_KEY = "_last_message_received"
ACTIVE_TIMERS_KEY = "_active_timer_windows"
TIMER_CONFIGURATION_URL = "https://www.insnrgapp.com/timers"
TEMPERATURE_TARGETS = {
    "POOL_CONTROL": {"name": "Pool", "register": 65048, "field": "appPoolSetTemperature"},
    "SPA_CONTROL": {"name": "Spa", "register": 65049, "field": "appSpaSetTemperature"},
}
