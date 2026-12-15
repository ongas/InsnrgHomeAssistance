"""Constants for the Insnrg Pool integration."""
DOMAIN = "insnrg"
ATTRIBUTION = "Insnrg Pool Data"
TEMP_SENSOR_KEY = "POOL_CONTROL"
CONF_SYSTEM_ID = "system_id"
SYSTEMS_KEY = "_account_systems"
LAST_MESSAGE_KEY = "_last_message_received"
TEMPERATURE_TARGETS = {
    "POOL_CONTROL": {"name": "Pool", "register": 65048, "field": "appPoolSetTemperature"},
    "SPA_CONTROL": {"name": "Spa", "register": 65049, "field": "appSpaSetTemperature"},
}
