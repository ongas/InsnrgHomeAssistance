import asyncio
from datetime import datetime, timezone
from enum import IntEnum
from aiohttp import ClientError, ClientSession
from .exceptions import InsnrgPoolError
from .const import ACTIVE_TIMERS_KEY, LAST_MESSAGE_KEY, SYSTEMS_KEY, TEMPERATURE_TARGETS
from .active_timers import active_timer_windows
from .pump_speed import resolve_pump_speed
import logging

_LOGGER = logging.getLogger(__name__)
LOGIN_URL = "https://4rsb9rvte4.execute-api.us-east-2.amazonaws.com/prod/api/login"
CMD_URL = "https://4rsb9rvte4.execute-api.us-east-2.amazonaws.com/prod/api/cmd"
SYSTEM_VALUES_URL = "https://q5nhxjkqu4.execute-api.us-east-2.amazonaws.com/prod/items"
SYSTEM_URL = "https://xgfb70b56c.execute-api.us-east-2.amazonaws.com/prod/get"
SYSTEM_COMMAND_URL = "https://95osjk2ux7.execute-api.us-east-2.amazonaws.com/prod/send"


class LiveDataResult(IntEnum):
    """Whether a live-data attempt warrants a follow-up cloud read."""

    FAILED = 0
    ACCEPTED = 1
    PARTIAL = 2
    DELIVERY_UNKNOWN = 3


class InsnrgPool:
    """Main Interface to the Insnrg Pool Device"""

    def __init__(self, session: ClientSession, userName, password, system_id=None):
        self._url_login = LOGIN_URL
        self._userName = userName
        self._password = password
        self._session = session
        self._system_id = system_id
        self._live_system_id = None
        self._live_device_types = set()

    def select_system(self, system_id):
        """Set the system to use for subsequent register reads."""
        self._system_id = system_id

    def _selected_system_id(self, login_data):
        """Use an explicitly selected system, or the only system on the account."""
        devices = login_data.get("devices")
        if not isinstance(devices, list):
            return None
        serials = [
            device.get("serial")
            for device in devices
            if isinstance(device, dict) and device.get("serial")
        ]
        if self._system_id:
            return self._system_id if serials.count(self._system_id) == 1 else None
        return serials[0] if len(devices) == 1 and len(serials) == 1 else None

    async def test_insnrg_pool_credentials(self):
        """Function tests the credentials against the Insnrg Pool Servers"""
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        """Login to the system."""
        resp = await self._session.post(self._url_login, json=LOGIN_DATA)
        if resp.status == 200:
            data = await resp.json(content_type=None)
            if data["auth"]["idToken"] is None:
                return False
            else:
                if len(data["devices"]) > 0:  # serial = systemId
                    return data["devices"][0]["serial"]
                return "DEMO"
        else:
            return False

    async def get_insnrg_pool_data(self):
        """Function gets all the data for this user account from the Insnrg Pool api"""
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        """Login to the system."""
        resp = await self._session.post(self._url_login, json=LOGIN_DATA)
        if resp.status == 200:
            data = await resp.json(content_type=None)
            URL_DATA = CMD_URL
            body = {"cmd": "getall", "userId": data["user"]["userId"]}
            head = {"Authorization": data["auth"]["idToken"]}
            resp = await self._session.post(URL_DATA, headers=head, json=body)
            result_dict = {}
            if resp.status == 200:
                discoverData = await resp.json(content_type=None)
                _LOGGER.debug(f"getall API response data: {discoverData}")

                for item in discoverData:
                    device_id = item["deviceId"]
                    status = item["properties"]
                    result_dict[device_id] = {
                        "name": item["name"],
                        "deviceId": item["deviceId"],
                        "type": item["type"][0],
                        "switchStatus": next(
                            (
                                prop["value"]
                                for prop in status
                                if prop["namespace"] == "Alexa.PowerController"
                            ),
                            "",
                        ),
                        "toggleStatus": next(
                            (
                                prop["value"]
                                for prop in status
                                if prop["namespace"] == "Alexa.ToggleController"
                            ),
                            "",
                        ),
                        "thermostatStatus": next(
                            (
                                prop["value"]
                                for prop in status
                                if prop["namespace"] == "Alexa.ThermostatController"
                            ),
                            {},
                        ),
                        "temperatureSensorStatus": next(
                            (
                                prop["value"]
                                for prop in status
                                if prop["namespace"] == "Alexa.TemperatureSensor"
                            ),
                            {},
                        ),
                        "modeValue": next(
                            (
                                prop["value"]
                                for prop in status
                                if prop["namespace"] == "Alexa.ModeController"
                            ),
                            "",
                        ),
                    }
                    if item["type"][0] == "LIGHT":
                        result_dict["LIGHT_MODE"] = {
                            "name": "Light Modes",
                            "deviceId": "LIGHT_MODE",
                            "supportCmd": item["deviceId"],
                            "modeValue": next(
                                (
                                    prop["value"]
                                    for prop in status
                                    if prop["namespace"] == "Alexa.ModeController"
                                ),
                                "",
                            ),
                            "modeList": item["options"],
                        }
                    if "options" in item:
                        result_dict[device_id]["modeList"] = item["options"]
                # The app reads the Vi VF contact's actual status separately
                # from the voice API's mode. Do not infer it from the mode.
                if "VF_CONTACT_1" in result_dict:
                    result_dict["VF_CONTACT_1"]["contactStatus"] = await self._get_vf_contact_status(data)
                if any(key in result_dict for key in ("PUMP_SPEED", "TIMERS", "TIMER_1_STATUS", "TIMER_2_STATUS", "TIMER_3_STATUS", "TIMER_4_STATUS")):
                    readings = await self._get_timer_pump_speed(data)
                    result_dict[ACTIVE_TIMERS_KEY] = readings.get("timers") if readings else None
                    if "PUMP_SPEED" in result_dict:
                        result_dict["PUMP_SPEED"]["speedTarget"] = readings.get("speed") if readings else None
                for key, target in TEMPERATURE_TARGETS.items():
                    if key in result_dict:
                        result_dict[key][target["field"]] = await self._get_temperature_setpoint(
                            data, target["register"]
                        )
                devices = data.get("devices", [])
                result_dict[SYSTEMS_KEY] = [
                    {"serial": device["serial"], "name": device.get("name") or ""}
                    for device in devices
                    if isinstance(device, dict) and isinstance(device.get("serial"), str)
                    and device["serial"]
                ] if isinstance(devices, list) else []
                result_dict["_account_system_count"] = len(devices) if isinstance(devices, list) else None
                result_dict[LAST_MESSAGE_KEY] = await self._get_last_message_received(data)
                results = result_dict
                _LOGGER.debug(f"Parsed result_dict: {results}")
            else:
                raise InsnrgPoolError(resp.status, "Server error.")
        else:
            raise InsnrgPoolError(resp.status, "Login failed.")
        return results

    async def _get_timer_pump_speed(self, login_data):
        """Read the selected system's configured pump target and timer schedule."""
        system_id = self._selected_system_id(login_data)
        if system_id is None:
            return None
        try:
            headers = {"Authorization": f"Bearer {login_data['auth']['idToken']}"}
            async with asyncio.timeout(10):
                response = await self._session.post(
                    SYSTEM_URL, headers=headers, json={"systemId": system_id}
                )
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
                if not isinstance(payload, dict) or payload.get("status") != 1:
                    return None
                system = payload.get("data")
                if not isinstance(system, dict):
                    return None
                response = await self._session.post(
                    SYSTEM_VALUES_URL,
                    headers=headers,
                    json={
                        "systemId": system_id,
                        "index": "getBySystemIdByModbusReg",
                        "fromReg": 65024,
                        "toReg": 65160,
                    },
                )
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or payload.get("status") != 1:
                return None
            records = payload.get("data")
            return {
                "speed": resolve_pump_speed(records, system.get("tz"), system.get("hasExpansionBox")),
                "timers": active_timer_windows(
                    records, system.get("tz"), system.get("hasVi"), system.get("hasExpansionBox")
                ),
            }
        except (ClientError, KeyError, TypeError, ValueError, OSError, TimeoutError):
            _LOGGER.debug("Unable to read timer and pump speed data", exc_info=True)
            return None

    async def _get_last_message_received(self, login_data):
        """Use the app's latest live-record update for the selected system."""
        self._live_system_id = None
        self._live_device_types = set()
        system_id = self._selected_system_id(login_data)
        if system_id is None:
            return None
        try:
            async with asyncio.timeout(10):
                response = await self._session.post(
                    SYSTEM_VALUES_URL,
                    headers={"Authorization": f"Bearer {login_data['auth']['idToken']}"},
                    json={
                        "systemId": system_id,
                        "index": "getSystemValuesBySystemIdByIsLive",
                        "isLive": 1,
                        "operator": "eq",
                    },
                )
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                return None
            if "status" in payload and payload["status"] != 1:
                return None
            timestamps = []
            for item in payload["data"]:
                if not isinstance(item, dict) or not isinstance(item.get("updatedAt"), str):
                    continue
                try:
                    timestamp = datetime.fromisoformat(item["updatedAt"].replace("Z", "+00:00"))
                    if timestamp.utcoffset() is not None:
                        timestamps.append(timestamp.astimezone(timezone.utc))
                        if item.get("deviceType") in ("chlorinator", "expansion"):
                            self._live_device_types.add(item["deviceType"])
                except (ValueError, OverflowError):
                    continue
            if timestamps:
                self._live_system_id = system_id
            return max(timestamps, default=None)
        except (ClientError, KeyError, TypeError, ValueError, OSError, TimeoutError):
            _LOGGER.debug("Unable to read last Insnrg message time", exc_info=True)
            return None

    async def request_live_data(self, still_current):
        """Ask only previously observed device types for live data, without controls."""
        system_id = self._live_system_id
        device_types = set(self._live_device_types)
        if not system_id:
            _LOGGER.warning("Insnrg live-data request skipped: no verified system")
            return LiveDataResult.FAILED
        if not device_types:
            _LOGGER.warning("Insnrg live-data request skipped: no observed supported device types")
            return LiveDataResult.FAILED
        if not still_current():
            _LOGGER.warning("Insnrg live-data request cancelled: selection or recovery setting changed")
            return LiveDataResult.FAILED
        stage = "login"
        accepted = 0
        command_in_flight = False
        try:
            async with asyncio.timeout(20):
                response = await self._session.post(
                    LOGIN_URL, json={"userName": self._userName, "password": self._password}
                )
                if response.status != 200:
                    _LOGGER.warning("Insnrg live-data login failed: HTTP %s", response.status)
                    return LiveDataResult.FAILED
                login_data = await response.json(content_type=None)
                if not isinstance(login_data, dict):
                    _LOGGER.warning("Insnrg live-data login returned an invalid response")
                    return LiveDataResult.FAILED
                if self._selected_system_id(login_data) != system_id:
                    _LOGGER.warning("Insnrg live-data request skipped: selected system could not be verified")
                    return LiveDataResult.FAILED
                if not still_current():
                    _LOGGER.warning("Insnrg live-data request cancelled: selection or recovery setting changed")
                    return LiveDataResult.FAILED
                token = login_data["auth"]["idToken"]
                if not isinstance(token, str) or not token:
                    _LOGGER.warning("Insnrg live-data login returned an invalid token")
                    return LiveDataResult.FAILED
                success = True
                commands = {
                    "chlorinator": "GET_LIVE_DATA",
                    "expansion": "GET_LIVE_DATA_EXP",
                }
                for device_type in sorted(device_types):
                    if not still_current():
                        _LOGGER.warning(
                            "Insnrg live-data request cancelled after %s accepted response(s): "
                            "selection or recovery setting changed", accepted
                        )
                        return LiveDataResult.FAILED
                    stage = f"{device_type} live-data request"
                    command_in_flight = True
                    response = await self._session.post(
                        SYSTEM_COMMAND_URL,
                        headers={"Authorization": f"Bearer {token}"},
                        json={
                            "systemId": system_id,
                            "deviceType": device_type,
                            "payloads": [{"cmd": commands[device_type], "valArgument": [""]}],
                        },
                    )
                    command_in_flight = False
                    if response.status != 200:
                        _LOGGER.warning(
                            "Insnrg %s live-data request failed: HTTP %s; "
                            "%s previous request(s) accepted",
                            device_type, response.status, accepted,
                        )
                        success = False
                    else:
                        accepted += 1
                if not success and accepted:
                    _LOGGER.warning(
                        "Insnrg live-data recovery was incomplete; %s request(s) accepted", accepted
                    )
                if success:
                    return LiveDataResult.ACCEPTED
                return LiveDataResult.PARTIAL if accepted else LiveDataResult.FAILED
        except TimeoutError:
            _LOGGER.warning(
                "Insnrg live-data %s timed out; %s previous request(s) accepted; "
                "the timed-out request's delivery may be unknown", stage, accepted
            )
            if command_in_flight:
                return LiveDataResult.DELIVERY_UNKNOWN
            return LiveDataResult.PARTIAL if accepted else LiveDataResult.FAILED
        except (ClientError, OSError):
            _LOGGER.warning(
                "Insnrg live-data %s failed due to a network error; "
                "%s previous request(s) accepted; delivery may be unknown", stage, accepted
            )
            if command_in_flight:
                return LiveDataResult.DELIVERY_UNKNOWN
            return LiveDataResult.PARTIAL if accepted else LiveDataResult.FAILED
        except (KeyError, TypeError, ValueError):
            _LOGGER.warning(
                "Insnrg live-data %s failed due to an invalid response; "
                "%s previous request(s) accepted", stage, accepted
            )
            return LiveDataResult.PARTIAL if accepted else LiveDataResult.FAILED

    async def _get_temperature_setpoint(self, login_data, register):
        """Read a half-degree target from the selected system's chlorinator."""
        system_id = self._selected_system_id(login_data)
        if system_id is None:
            return None
        try:
            async with asyncio.timeout(10):
                response = await self._session.post(
                    SYSTEM_VALUES_URL,
                    headers={"Authorization": f"Bearer {login_data['auth']['idToken']}"},
                    json={
                        "systemId": system_id,
                        "index": "getBySystemIdByModbusReg",
                        "fromReg": register,
                        "toReg": register,
                    },
                )
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                return None
            matches = [
                item for item in payload["data"]
                if isinstance(item, dict)
                and item.get("deviceType") == "chlorinator"
                and item.get("modbusReg") == register
            ]
            if len(matches) != 1:
                return None
            value = matches[0].get("modbusVal")
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            if isinstance(value, str) and value.isascii() and value.isdecimal():
                value = int(value)
            if type(value) is not int or not 20 <= value <= 80:
                return None
            return value / 2
        except (ClientError, KeyError, TypeError, ValueError, OSError, TimeoutError):
            _LOGGER.debug("Unable to read the temperature target register %s", register, exc_info=True)
            return None

    async def _get_vf_contact_status(self, login_data):
        """Read the Vi contact status register, or None when it cannot be verified."""
        system_id = self._selected_system_id(login_data)
        if system_id is None:
            return None
        try:
            async with asyncio.timeout(10):
                response = await self._session.post(
                    SYSTEM_VALUES_URL,
                    headers={"Authorization": f"Bearer {login_data['auth']['idToken']}"},
                    json={
                        "systemId": system_id,
                        "index": "getBySystemIdByModbusReg",
                        "fromReg": 168,
                        "toReg": 168,
                    },
                )
                if response.status != 200:
                    _LOGGER.debug("VF contact status query failed: HTTP %s", response.status)
                    return None
                payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                return None
            matches = [
                item for item in payload["data"]
                if isinstance(item, dict)
                and item.get("deviceType") == "chlorinator"
                and item.get("modbusReg") == 168
            ]
            if len(matches) != 1:
                return None
            values = matches[0].get("modbusVal")
            if not isinstance(values, list) or not values or type(values[0]) is not int:
                return None
            return {0: False, 1: True}.get(values[0])
        except (ClientError, KeyError, TypeError, ValueError, OSError):
            _LOGGER.debug("Unable to read VF contact status", exc_info=True)
            return None

    async def turn_the_switch(self, mode, deviceId):
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        try:
            """Login to the system."""
            resp = await self._session.post(self._url_login, json=LOGIN_DATA)
            if resp.status == 200:
                data = await resp.json(content_type=None)
                URL_DATA = CMD_URL
                mode_to_cmdType = {"ON": "TurnOn", "OFF": "TurnOff", "TIMER": "TimerOn"}
                body = {
                    "cmd": "setDeviceStatus",
                    "cmdType": mode_to_cmdType[mode],
                    "deviceId": deviceId,
                    "userId": data["user"]["userId"],
                }
                head = {"Authorization": "Bearer {}".format(data["auth"]["idToken"])}
                set_state_resp = await self._session.post(
                    URL_DATA, headers=head, json=body
                )
                if set_state_resp.status == 200:
                    return True
                else:
                    raise InsnrgPoolError(
                        set_state_resp.status, "Failed to turn the switch"
                    )
        except Exception as e:
            _LOGGER.error(f"Error turning the switch: {str(e)}")
            return False

    async def set_thermostat_temp(self, temp_value, deviceId):
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        try:
            """Login to the system."""
            resp = await self._session.post(self._url_login, json=LOGIN_DATA)
            if resp.status == 200:
                data = await resp.json(content_type=None)
                URL_DATA = CMD_URL
                body = {
                    "cmd": "setTemperature",
                    "tempValue": temp_value,
                    "deviceId": deviceId,
                    "userId": data["user"]["userId"],
                }
                head = {"Authorization": "Bearer {}".format(data["auth"]["idToken"])}
                set_state_resp = await self._session.post(
                    URL_DATA, headers=head, json=body
                )
                if set_state_resp.status == 200:
                    return True
                else:
                    raise InsnrgPoolError(
                        set_state_resp.status, "Failed to turn the switch"
                    )
        except Exception as e:
            _LOGGER.error(f"Error set temperature: {str(e)}")
            return False

    async def set_chemistry(self, chem_value, deviceId):
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        try:
            """Login to the system."""
            resp = await self._session.post(self._url_login, json=LOGIN_DATA)
            if resp.status == 200:
                data = await resp.json(content_type=None)
                URL_DATA = CMD_URL
                body = {
                    "cmd": "setChemistry",
                    "chemValue": chem_value,
                    "deviceId": deviceId,
                    "userId": data["user"]["userId"],
                }
                head = {"Authorization": "Bearer {}".format(data["auth"]["idToken"])}
                set_state_resp = await self._session.post(
                    URL_DATA, headers=head, json=body
                )
                if set_state_resp.status == 200:
                    return True
                else:
                    raise InsnrgPoolError(
                        set_state_resp.status, "Failed to turn the switch"
                    )
        except Exception as e:
            _LOGGER.error(f"Error turning on the switch: {str(e)}")
            return False

    async def change_light_mode(self, mode, deviceId):
        LOGIN_DATA = {
            "userName": self._userName,
            "password": self._password,
        }
        try:
            """Login to the system."""
            resp = await self._session.post(self._url_login, json=LOGIN_DATA)
            if resp.status == 200:
                data = await resp.json(content_type=None)
                URL_DATA = CMD_URL
                body = {
                    "cmd": "setLightMode",
                    "lightValue": mode,
                    "deviceId": deviceId,
                    "userId": data["user"]["userId"],
                }
                head = {"Authorization": "Bearer {}".format(data["auth"]["idToken"])}
                set_state_resp = await self._session.post(
                    URL_DATA, headers=head, json=body
                )
                if set_state_resp.status == 200:
                    return True
                else:
                    raise InsnrgPoolError(
                        set_state_resp.status, "Failed to turn the switch"
                    )
        except Exception as e:
            _LOGGER.error(f"Error turning the switch: {str(e)}")
            return False

    async def set_pump_value(self, pump_value, deviceId):
        """Set a pump speed preset reported by the device."""
        login_data = {"userName": self._userName, "password": self._password}
        try:
            resp = await self._session.post(self._url_login, json=login_data)
            if resp.status != 200:
                raise InsnrgPoolError(resp.status, "Login failed.")
            data = await resp.json(content_type=None)
            body = {
                "cmd": "setPumpValue",
                "pumpValue": pump_value,
                "deviceId": deviceId,
                "userId": data["user"]["userId"],
            }
            headers = {"Authorization": "Bearer {}".format(data["auth"]["idToken"])}
            response = await self._session.post(CMD_URL, headers=headers, json=body)
            if response.status == 200:
                return True
            raise InsnrgPoolError(response.status, "Failed to set pump speed")
        except Exception as e:
            _LOGGER.error("Error setting pump speed: %s", e)
            return False
