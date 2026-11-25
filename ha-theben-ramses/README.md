# Theben RAMSES 812 for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/bigideaslaw/ha-theben-ramses/actions/workflows/validate.yml/badge.svg)](https://github.com/bigideaslaw/ha-theben-ramses/actions/workflows/validate.yml)

Local Bluetooth control of the **Theben RAMSES 812** room thermostat / boiler controller from Home Assistant. No cloud required.

> [!WARNING]
> **Beta.** This integration has been tested on **one RAMSES 812** so far. It may not work with other firmware versions or hardware revisions. If you try it, please [send a device report](https://github.com/bigideaslaw/ha-theben-ramses/issues/new?template=device_report.yml), whether it works or not.

## Features

- **Climate** entity
  - HVAC modes: `heat` (manual override) and `auto` (time program)
  - Presets: `frost`, `lowered`, `comfort`, `party`, `eco`
- **Setpoint** number entity (5–35 °C, 0.5 °C steps)
- **Selects** for operating mode (Program 1–3, Frost, Lowered, Comfort, Party, Eco), current regulator (Off / Room / Outdoor / Room+Outdoor) and heating/cooling mode
- **Sensors**: setpoint, outdoor, flow (target/current) and hot water temperatures, system pressure (bar), error state, battery state, device date/time
- **Configuration sensors** (read-only) for comfort, lowered (eco), frost protection and hot water temperatures, calibration offset and controller tuning values
- **Binary sensors**: flame on, heating active, heating pump, hot water pump, manual override active, window detection, pump protection, hot water service
- **Diagnostic** buttons and a raw traffic log, plus a Factory Reset button. All are disabled by default.
- **Automatic discovery**: the thermostat shows up in HA on its own when it's in Bluetooth range
- **Automatic pairing**: in most cases the encryption key is set up for you during setup, with no PIN entry needed

## Requirements

- Home Assistant 2024.8 or newer with a working [Bluetooth](https://www.home-assistant.io/integrations/bluetooth/) adapter or ESPHome Bluetooth proxy in range of the thermostat
- Close the Theben app on your phone while HA connects. The thermostat only accepts one Bluetooth connection at a time.

## Installation

### HACS (recommended)

1. In HACS, open the menu (⋮) → **Custom repositories**
2. Add `https://github.com/bigideaslaw/ha-theben-ramses` with category **Integration**
3. Search for **Theben RAMSES 812**, install it, and restart Home Assistant

### Manual

Copy `custom_components/theben_ramses` into your Home Assistant `config/custom_components/` folder and restart.

## Setup

The thermostat should appear under **Settings → Devices & services** as a discovered device. Click **Configure**.

If it doesn't appear, go to **Add integration → Theben RAMSES 812** and either pick it from the list or enter its MAC address.

If automatic pairing fails on your firmware, you'll be asked for an encryption key (32 hex characters). Most users never see this step.

## Tested devices

| Device | Firmware | Integration version | Result | Reported by |
| --- | --- | --- | --- | --- |
| RAMSES 812 | (add your firmware version) | v1.1.0 | Works | @bigideaslaw |

Tried it on your thermostat? [Add your result](https://github.com/bigideaslaw/ha-theben-ramses/issues/new?template=device_report.yml).

## Troubleshooting

Enable debug logging:

```yaml
logger:
  logs:
    custom_components.theben_ramses: debug
```

Please include debug logs when opening an [issue](https://github.com/bigideaslaw/ha-theben-ramses/issues), along with your firmware version (shown on the device page).

## Disclaimer

This is an independent community project. It is not affiliated with, endorsed by or supported by Theben AG. "Theben" and "RAMSES" are trademarks of their respective owner. Changing controller and boiler settings can affect your heating system, so use at your own risk.

## Credits

Licensed under the [MIT License](LICENSE).
