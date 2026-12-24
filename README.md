# Insnrg (ongas) custom integration

Maintainers: see [RELEASING.md](RELEASING.md) for this fork's release policy and checklist.

![GitHub Release](https://img.shields.io/github/release/ongas/InsnrgHomeAssistance.svg?style=plastic) ![GitHub issues](https://img.shields.io/github/issues/ongas/InsnrgHomeAssistance.svg?style=plastic) ![GitHub Stars](https://img.shields.io/github/stars/ongas/InsnrgHomeAssistance.svg?style=plastic) ![GitHub Last Commit](https://img.shields.io/github/last-commit/ongas/InsnrgHomeAssistance.svg?style=plastic)

<p align="center">
  <img src="https://github.com/user-attachments/assets/8e05446e-bc14-4a21-9f6d-8e9f9defd630" alt="Image">
</p>

<p align="center">
 <img src="https://github.com/user-attachments/assets/4b954930-9611-4408-a047-09a35a6e01cc" alt="Image">
</p>

Connect Home Assistant to the Insnrg cloud to monitor and control supported
pool and spa equipment. An internet connection, an Insnrg account and
third-party API access are required.

## Features and entities

The entities and options available depend on the equipment and data reported
by Insnrg. They include:

- **Temperature:** pool temperature sensor, pool and spa climate controls, and
  separate Pool Heater Target and Spa Heater Target number controls when the
  corresponding controls are reported. Target numbers read the selected app
  system's registers and report an error if a change cannot be confirmed. Their
  `command_status` and `requested_value` attributes expose progress without
  presenting an unconfirmed request as a reported setpoint.
- **Water chemistry:** current pH and ORP sensors and pH and ORP setpoint
  controls. Compatible reported binary controls, including pH and ORP
  connection controls where provided, can also appear as switches.
- **Modes and equipment:** SPA, filter mode, all-auto and compatible binary
  controls, plus selectors for timers, outlets, valves, light mode, chlorinator
  and VF contacts when reported. Supported select-backed controls include:
  - Three Vi outlets and four hub outlets.
  - Three Vi valves and four hub valves.
  - Four timers, including enabled and chlorinator controls.
  - One Vi VF contact and three hub VF contacts.

  Switches are also provided for compatible binary controls; the first two Vi
  valves and the Vi VF contact have select-backed proxy switches. Available
  modes depend on the control. Filter mode reports TIMER when its timer is
  active. If a filter mode request cannot be confirmed, the action reports an
  error; an unconfirmed request may still have reached the controller.
- **Pump speed and active timer:** read-only sensors showing the configured
  speed preset and target RPM, and the currently scheduled enabled timer.
- **Diagnostics:** controller-reported Vi VF contact status and a Last Message
  Received timestamp, described below.

Names, entity counts and available capabilities vary by installation; an
outlet, valve or contact's physical purpose is determined by its configuration.
For example, outlets can be configured for lights, pumps or water features,
and VF contacts can be configured for heating equipment.

### Readings and controls

Current pH and ORP readings are numeric measurements. Missing or invalid
readings are shown as unknown; ORP is reported in millivolts.

When the API reports a chlorinator control during integration setup, a
chlorinator selector exposes the options reported by the controller. If the
control later disappears from API responses, the selector is unavailable.

When the API reports SPA during setup, the integration exposes a native SPA
switch that sends commands directly to Insnrg. The existing SPA selector remains
available for compatibility; both represent the same control and update from
reported coordinator data. An older SPA switch registry entry may need to be
enabled if it was previously disabled.

The Vi VF contact also has a separate **VF Contact - Heat Pump Status**
binary sensor. Unlike the mode select and its proxy switch, this attempts to
read the controller status register used by the Insnrg app; it does not measure
compressor operation or power. It is unknown if the register cannot be read
or no system can be identified unambiguously. It is refreshed with the
integration's regular polling, so it is not instantaneous.

The diagnostic **Last Message Received** timestamp matches the service screen
in the Insnrg app: it is the newest cloud `updatedAt` among the selected
system's live records. It is not the time Home Assistant polled, and does not
guarantee that every individual record is current. It is refreshed during
normal polling and is unknown if the system or timestamp cannot be verified.

The read-only **Pump Speed** sensor reports the configured RPM of an
unambiguous timer, manual or spa selection on a Vi-connected pump. Its
`selected_speed` attribute identifies the selected preset. This is a target,
not measured motor speed. It is unknown for conflicting settings, overlapping
timers, unsupported pump configurations or unverified valve-speed overrides.
Other cloud or equipment overrides can affect actual operating speed.

This sensor replaces the writable Pump Speed selector. It has a different
entity ID and cannot accept speed commands. Dashboards, automations, scripts,
and other consumers of the old selector must be reviewed and updated. Add both
the `selected_speed` attribute and the state to a Tile card to display them
together.

The **Active Timer** sensor identifies the enabled hardware timer whose
scheduled time is currently in progress. Its `start_time`, `end_time`, and
`schedule` attributes show configured times in the selected system's time zone.
It is not proof that any equipment is operating. The result is unknown when
configuration is incomplete or reported schedules conflict. A Tile card can
show both state and `schedule`, with its tap action opening the Insnrg Timers
list at the URL in `timer_configuration_url`. Select a timer there to configure
it. The app may require sign-in and has its own system selection.

The integration's **Configure** options include a polling interval from 1 to
60 minutes, defaulting to 5. This changes how often Home Assistant reads the
cloud, not how often the equipment sends data. Shorter intervals increase API
traffic; Insnrg's rate limits are not known. An already scheduled poll retains
its previous timing; later polls use the new interval.

### Manual live-data request

The diagnostic **Insnrg Request Live Data** button requests live records from
the selected system, independently of the stale-recovery options. It sends only
the app's live-data requests for supported device types previously observed in
that system's records; it does not change equipment settings. A verified system
and at least one observed supported device type are required. A manual request
can override the recovery cooldown, but starts a new cooldown for subsequent
automatic recovery. Repeated presses after the previous request completes send
new requests.

Acceptance does not guarantee a controller response. After an accepted or
partially accepted request, or one whose delivery is uncertain, the integration
checks the cloud for up to 90 seconds, without resending the wake-up request.
**Last Message Received** updates only when the cloud reports a newer message.
The button's `request_status` attribute reports `requesting`, `waiting`,
`updated`, `no_new_message`, or `failed` (`idle` before a request). If no
newer message is found, the previous timestamp remains until a later poll.
The unsupported app API may change or stop working.

### Optional stale-data recovery

The integration options include **Request live data when an explicitly
requested update is stale** (off by default) and a configurable message-age
threshold (default five minutes). A separate **Also request live data when a
routine poll is stale** option, also off by default, enables recovery on normal
polls and requires the first option to be enabled. Existing installations do
not acquire polling recovery automatically. When both options are enabled, a
fresh message also schedules a one-time cloud read when its age reaches the
threshold, without waiting for the next routine poll. Each refresh reads the
cloud first.
If that read succeeds but the newest live message is older than the threshold,
the integration asks
the selected system for live data using the app's `GET_LIVE_DATA` and/or
`GET_LIVE_DATA_EXP` requests. It only requests device types reported in that
system's live records. Recovery requests are conditional on a stale reading,
not sent at fixed intervals. When both options are enabled, the first read at
integration setup can also request recovery if it reports stale data.

The requests use the existing account credentials and are limited to one
attempt per integration entry during a configurable cooldown (1–1440 minutes,
default five), including failures. Shorter cooldowns can increase request
traffic; Insnrg's rate limits are not known. The cooldown is in memory and
starts over on an integration reload or restart. The
integration does not guess a system or device type, and skips recovery when the
cloud read fails or the timestamp is unknown. If a message is already stale
after a check, later routine polls handle retries; the deadline check does not
loop. After a fully or partially accepted recovery request, or a live-data
request whose delivery is unknown due to a timeout or network error, the
integration waits 15 seconds and reads the cloud once more;
if that read finds a newer message, it publishes the newer data immediately.
A failed or unchanged readback retains the original result until a later poll.
This adds one cloud read, not another live-data request. HTTP acceptance is
not confirmation that the controller responded. A recent message from another
record can mask a stale individual entity, so this is not a guarantee of
freshness or command completion. The requests use the unsupported app API and
may stop working if Insnrg changes it.

Insnrg switches expose a `command_status` attribute: `idle`, `pending`,
`confirmed`, or `unconfirmed`. This tracks commands sent through that switch;
it does not change the switch's on/off state or track commands sent through
other entities. A dashboard can use the attribute to display pending or
unconfirmed feedback. A later successful refresh can confirm an earlier
unconfirmed request when it reports the requested state. Confirmation means the
integration observed that state, not that it independently measured the
equipment's physical operation or proved which command caused it.

Pool and spa target numbers expose the same command status values and a
`requested_value` for the latest request. Their entity state remains the last
reported setpoint. When requests overlap, the latest request supersedes older
confirmation waits; already-sent commands cannot be recalled. A queued request
that has been superseded is not sent. A later successful read can confirm the
latest unconfirmed request for the same selected system.

After a successful control request, the integration checks reported feedback
approximately every five seconds for up to five minutes per confirmation stage.
Some proxy switches can go through two stages. A failed cloud read does not
confirm an old value, and transient read failures can be checked again within
that window. These feedback checks do not resend the equipment command. Other
Home Assistant updates can share or affect coordinator refresh timing.

The **App Register System** selector chooses the account system used for the
pool and spa target, Vi VF contact status and last-message readings. The selection persists
across restarts. A single system is selected automatically; for multiple systems
choose the serial shown in the Insnrg app. The Home Assistant selection and
Insnrg's account-side selection are separate: changing either one does not
automatically change the other. If the selected system disappears or register
data cannot be verified, the readings remain unknown.

### System selection and control commands

Like the [upstream integration](https://github.com/jaringuyen/InsnrgHomeAssistance/blob/7e1cd643bf4d81b4e140d3a63af8fdd10e9ab6cf/custom_components/insnrg/call_api.py),
this integration uses Insnrg's third-party voice API for device discovery and
controls, including setting pool and spa temperatures. These requests send a user ID
and, for controls, a device ID; they do **not** send the Home Assistant
selector's system ID. Insnrg's server determines the system used by those
requests. The integration does not know whether the server uses the app's
active system, the voice-enabled system, or another account setting.

An account-side selection may already route commands to the intended system
without an explicit system ID. However, the Home Assistant selector alone does
not confirm or change that routing. For accounts with multiple systems, check
the relevant Insnrg account and voice-control settings; matching register
readings do not by themselves prove where a control command will be sent.
An accepted command is not proof that the intended system applied it: confirm
the reported setpoint on the intended system when a target is changed. The
pool and spa target numbers use the selected registers for readback and report an
error if a change is not confirmed, but it cannot prevent a command from
affecting a different system if Insnrg routes it there.

---

## **Installing the Insnrg Custom Integration in Home Assistant via HACS**

This guide will walk you through the steps to install and set up the Insnrg custom integration in Home Assistant via the Home Assistant Community Store (HACS).

### **Prerequisites**

- **Home Assistant** must already be installed and configured on your system.
- **HACS** should be installed. If not, follow the instructions at [HACS Installation](https://www.hacs.xyz/docs/use/download/prerequisites/).
- NOTES: Please contact insnrgdev@insnrg.com to request access to Insnrg 3rd Party REST API, and enable Voice Control in Connected Systems screen.

### **Step-by-Step Guide**

#### **1. Open HACS**

- In Home Assistant, navigate to the side menu and click on **"HACS"**.

#### **2. Add Custom Repository**

- Click on the **three dots menu** at the top right in HACS.
- Select **"Custom Repositories"**.

#### **3. Add Repository**

- In the **"Add Custom Repository URL"** field, paste the following URL:
  ```
  https://github.com/ongas/InsnrgHomeAssistance
  ```
- Under **"Category"**, select **"Integration"**.
- Click on **"Add"**.

#### **4. Install Integration**

- After adding, the integration should be available in HACS.
- Search for **"insnrg"** in the HACS integrations list.
- Click on the integration and then click **"Install this repository"**.
- Confirm the installation by clicking **"Install"**.

#### **5. Restart Home Assistant**

- After installation, you need to restart Home Assistant to load the integration.
- Go to **"Settings" > "System" > "Restart"** and click on **"Restart"**.

#### **6. Set Up Integration**

- After the restart, navigate to **"Settings" > "Devices & Services"**.
- Click on **"Add Integration"** (the **"+"** symbol at the bottom right).
- Search for **"insnrg"**.
- Select the integration from the list.

#### **7. Enter Credentials**

- Enter your **email address** and **password** that you use to log in to [https://www.insnrgapp.com](https://www.insnrgapp.com).
- Click **"Submit"** or **"Next"** to complete the setup.

#### **8. Verify Installation**

- After successful setup, the available entities will be created.
- You can view them under **"Settings" > "Devices & Services"**.
- Add the desired entities to your dashboard to display readings or controls.

## **Notes**

If you have any issues with Insnrg entities, please try to Reload the integration.
To reload a HACS integration in Home Assistant, follow these steps:

- Open Home Assistant and go to Settings > Devices & Services.
- Find the integration you want to reload.
- Click on the three-dot menu (⋮) next to the integration.
- Select Reload from the menu.
- If the integration doesn't support reloading, you might need to restart Home Assistant.
