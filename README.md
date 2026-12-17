# Insnrg (ongas) custom integration

Maintainers: see [RELEASING.md](RELEASING.md) for this fork's release policy and checklist.

![GitHub Release](https://img.shields.io/github/release/jaringuyen/InsnrgHomeAssistance.svg?style=plastic) ![GitHub issues](https://img.shields.io/github/issues/jaringuyen/InsnrgHomeAssistance.svg?style=plastic) ![GitHub Stars](https://img.shields.io/github/stars/jaringuyen/InsnrgHomeAssistance.svg?style=plastic) ![GitHub Last Commit](https://img.shields.io/github/last-commit/jaringuyen/InsnrgHomeAssistance.svg?style=plastic) ![Documentation](https://img.shields.io/badge/docs-excellent-brightgreen.svg?style=plastic) ![HACS Status](https://img.shields.io/badge/HACS-Default-blue.svg?style=plastic) ![Home Assistant](https://img.shields.io/badge/Home%20Assistant-%3E%3D%202024.10.1-brightgreen.svg?style=plastic)

<p align="center">
  <img src="https://github.com/user-attachments/assets/8e05446e-bc14-4a21-9f6d-8e9f9defd630" alt="Image">
</p>

<p align="center">
 <img src="https://github.com/user-attachments/assets/4b954930-9611-4408-a047-09a35a6e01cc" alt="Image">
</p>

The Insnrg custom integration sets up 38 sensors:

- **SPA**
- **Filter Mode**
- **All Auto**
- **Set Spa Temperature**
- **Set Pool Temperature**
- **Current pH**
- **Set Point pH**
- **Current ORP**
- **Set Point ORP**
- **pH Connected**
- **ORP Connected**
- **Pool Current Temperature**
- **Outlet data for each of the 3 Vi-Outlets and 4 Hub-Outlets**:
  - Waterfall, Jet Pump, Lights, In Floor, Ozone, Blower
- **Valve data for each of the 3 Vi-Valves and 4 Hub-Valves**
  - Waterfall, Feature
- **Timer data for each of the 4 timers**:
  - Chlorinator
  - Enabled
- **VF Contact data for each of the 1 Vi-VF Contact and 3 Hub-VF Contacts**:
  - Heat Pump, Gas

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

The integration's **Configure** options include a polling interval from 1 to
60 minutes, defaulting to 5. This changes how often Home Assistant reads the
cloud, not how often the equipment sends data. Shorter intervals increase API
traffic; Insnrg's rate limits are not known. An already scheduled poll retains
its previous timing; later polls use the new interval.

Insnrg switches expose a `command_status` attribute: `idle`, `pending`,
`confirmed`, or `unconfirmed`. This tracks commands sent through that switch;
it does not change the switch's on/off state or track commands sent through
other entities. A dashboard can use the attribute to display pending or
unconfirmed feedback. A later successful refresh can confirm an earlier
unconfirmed request when it reports the requested state. Confirmation means the
integration observed that state, not that it independently measured the
equipment's physical operation or proved which command caused it.

After a successful control request, the integration checks reported feedback
approximately every five seconds for up to five minutes. A failed cloud read
does not confirm an old value, and transient read failures can be checked again
within that window. These feedback checks do not resend the equipment command.
Other Home Assistant updates can share or affect coordinator refresh timing.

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
  https://github.com/jaringuyen/InsnrgHomeAssistance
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

- After successful setup, the sensors for your chlorinator will be created.
- You can view them under **"Settings" > "Devices & Services"**.
- Add the desired sensors to your dashboard to display the data.

## **Notes**

If you have any issues with Insnrg entities, please try to Reload the integration.
To reload a HACS integration in Home Assistant, follow these steps:

- Open Home Assistant and go to Settings > Devices & Services.
- Find the integration you want to reload.
- Click on the three-dot menu (⋮) next to the integration.
- Select Reload from the menu.
- If the integration doesn't support reloading, you might need to restart Home Assistant.
