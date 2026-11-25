"""Constants for Theben RAMSES 812 integration."""
from __future__ import annotations

from typing import Final

DOMAIN: Final = "theben_ramses"

# Config entry key for an OPTIONAL manually-supplied AES-128 key (32 hex
# chars) for the TS command channel, overriding automatic derivation.
#
# Normally leave this blank: the key is derived and cached automatically
# during config flow setup, with no PIN entry needed at all - the device
# advertises its own serial number in its BLE name, and hands back its own
# current PIN over an encrypted bootstrap exchange. Confirmed formula
# (verified against a real traffic capture, not just static analysis):
#   AES_key = b"R" + serial_number.encode() + pin.encode()   (16 bytes exactly)
# - see theben_ble.py's module docstring for
# the full confirmed handshake. Only set this manually if that automatic
# bootstrap doesn't work for your device/firmware (e.g. non-standard
# advertised name) and you've extracted the real key some other way.
CONF_ENCRYPTION_KEY: Final = "encryption_key"

# Custom UUID base: 31C8XXXX-64D3-429A-85C2-54686562656E
UUID_BASE = "31c8{}-64d3-429a-85c2-54686562656e"

# =====================================================================
# Primary command channel — CONFIRMED by Bluetooth traffic analysis.
# This is a single service with one write characteristic and one notify
# characteristic. Commands are small framed/checksummed binary packets
# ("TheSeriell" protocol internally) addressed by a VALUE_ID, and every frame is
# encrypted with AES-128-ECB using a per-device key established
# during PIN pairing (key derivation itself is NOT yet confirmed — see
# theben_ble.py docstring on TSCommandChannel).
# =====================================================================
SERVICE_COMMAND = UUID_BASE.format("0001")
CHAR_COMMAND_WRITE = UUID_BASE.format("0002")   # app -> device
CHAR_COMMAND_NOTIFY = UUID_BASE.format("0003")  # device -> app

# TS frame CMD_TYPE byte values (confirmed from device traffic)
CMD_TYPE_GET = 0xA0
CMD_TYPE_SET = 0xA2
CMD_TYPE_SET_ACK = 0x22
CMD_TYPE_SET_NACK = 0x23
CMD_TYPE_GET_RESPONSE = 0x24

# TS frame VALUE_ID byte values (confirmed from device traffic).
# IDs 14 and 20 are unused/reserved.
VALUE_ID_MAIN_PAGE = 1
VALUE_ID_INFO_PAGE = 2
VALUE_ID_SETTING_PAGE = 3
VALUE_ID_CONTROLLER = 4
VALUE_ID_EXTERNAL_INPUT = 5
VALUE_ID_CHANGE_PIN = 6
VALUE_ID_VACATION = 7
VALUE_ID_FACTORY_SETTING = 8
VALUE_ID_LCD_DEVICE_DISPLAY = 9
VALUE_ID_RADIO_CONTROL = 10
VALUE_ID_DEVICE_NAME = 11
VALUE_ID_DEVICE_INFO = 12
VALUE_ID_DATE_TIME = 13
VALUE_ID_BLE_PIN = 15
VALUE_ID_PROGRAM_AVAILABILITY = 16
VALUE_ID_SWITCH_TIME_14 = 17
VALUE_ID_SWITCH_TIME_28 = 18
VALUE_ID_SWITCH_TIME_42 = 19
VALUE_ID_START_FLASH = 21
VALUE_ID_END_FLASH = 22
VALUE_ID_FLASH_RANGE = 23

# =====================================================================
# Legacy per-parameter characteristics (direct plaintext read/write,
# no framing/checksum/encryption). This scheme was mapped by hand
# against the real device's GATT table.
#
# These characteristics are listed in the device's GATT table:
#   7102, 7103, 7104, 7108, 7110, 7112,
#   7200, 7201, 7203, 7204, 7205, 7206, 7207, 7208, 7209, 7210, 7211
#
# Everything else below (7100, 7101, 7105, 7107, 7111, 7113-7122, 7202,
# 7212-7221) did NOT show up in that library's string table, so treat
# them as unverified guesses/extrapolations until confirmed against a
# live GATT dump — some may not exist, or may be off-by-one from the
# real UUID (e.g. CHAR_OPERATING_MODE below is 7107; the confirmed
# neighbor is 7108). Note there's also a confirmed 31c87209 characteristic
# that nothing here currently maps to — worth investigating.
# =====================================================================

# === Services ===
SERVICE_OPERATION = UUID_BASE.format("7001")
SERVICE_SETTINGS = UUID_BASE.format("7002")
SERVICE_HOLIDAY = UUID_BASE.format("7003")
SERVICE_PROGRAM = UUID_BASE.format("7004")
SERVICE_TSP = UUID_BASE.format("7006")

# === Operation Service Characteristics ===
CHAR_DEVICE_TYPE = UUID_BASE.format("7100")
CHAR_OT_STATUS = UUID_BASE.format("7101")
CHAR_TEMPERATURES = UUID_BASE.format("7102")        # Current & Setpoint
CHAR_FLOW_TEMPS = UUID_BASE.format("7104")
CHAR_WATER_TEMPS = UUID_BASE.format("7105")
CHAR_OPERATING_MODE = UUID_BASE.format("7107")
CHAR_OUTDOOR_TEMP = UUID_BASE.format("7111")
CHAR_SYSTEM_PRESSURE = UUID_BASE.format("7112")
CHAR_CHIMNEY_SWEEP = UUID_BASE.format("7113")
CHAR_ERROR_CODE_1 = UUID_BASE.format("7114")
CHAR_ERROR_CODE_2 = UUID_BASE.format("7115")
CHAR_DHW_FLOW_RATE = UUID_BASE.format("7116")
CHAR_RETURN_FLOW_TEMP = UUID_BASE.format("7120")
CHAR_STEPPER_POS = UUID_BASE.format("7121")
CHAR_DEVICE_VERSION = UUID_BASE.format("7122")

# === Settings Service Characteristics ===
CHAR_DEVICE_NAME = UUID_BASE.format("2a00")
CHAR_PIN = UUID_BASE.format("7200")
CHAR_CALIBRATION = UUID_BASE.format("7201")
CHAR_CURRENT_REGULATOR = UUID_BASE.format("7202")
CHAR_ROOM_REGULATOR = UUID_BASE.format("7203")
CHAR_AT_REGULATOR = UUID_BASE.format("7204")
CHAR_PD_REGULATOR = UUID_BASE.format("7205")
CHAR_HYSTERESIS = UUID_BASE.format("7206")
CHAR_RELAY_LOGIC = UUID_BASE.format("7207")
CHAR_MODE_TEMPS = UUID_BASE.format("7208")
CHAR_OPTIMIZATION = UUID_BASE.format("7210")
CHAR_EXTERNAL_INPUT = UUID_BASE.format("7211")
CHAR_INVERT_EXTERNAL = UUID_BASE.format("7212")
CHAR_HEAT_MAX = UUID_BASE.format("7213")
CHAR_FACTORY_RESET = UUID_BASE.format("7214")
CHAR_HEATING_COOLING = UUID_BASE.format("7220")
CHAR_COOLING_PARAMS = UUID_BASE.format("7221")

# === Program Service ===
CHAR_PROGRAM = UUID_BASE.format("7400")

# === Holiday Service ===
CHAR_HOLIDAY_PROGRAM = UUID_BASE.format("7301")

# === TSP Service ===
CHAR_TSP_MODE = UUID_BASE.format("7602")
CHAR_TSP_DATA = UUID_BASE.format("7601")

# Operating modes - confirmed from device traffic
# (not a guess - this replaced an earlier incorrect 0-5 Off/Frost/Eco/
# Comfort/Auto/Manual guess). Real values:
#   1/2/3   = following weekly schedule Program 1/2/3 (i.e. "Auto")
#   7/8/9   = manual override: Frost / Lowered(eco) / Comfort
#   16      = manual override: Party (temporary boost)
#   32      = manual override: Eco
# Any other byte value -> device returns "" (unknown/reserved).
OPERATING_MODE_PROGRAM_1 = 1
OPERATING_MODE_PROGRAM_2 = 2
OPERATING_MODE_PROGRAM_3 = 3
OPERATING_MODE_FROST = 7
OPERATING_MODE_LOWERED = 8
OPERATING_MODE_COMFORT = 9
OPERATING_MODE_PARTY = 16
OPERATING_MODE_ECO = 32

OPERATING_MODES = {
    OPERATING_MODE_PROGRAM_1: "Program 1",
    OPERATING_MODE_PROGRAM_2: "Program 2",
    OPERATING_MODE_PROGRAM_3: "Program 3",
    OPERATING_MODE_FROST: "Frost",
    OPERATING_MODE_LOWERED: "Lowered",
    OPERATING_MODE_COMFORT: "Comfort",
    OPERATING_MODE_PARTY: "Party",
    OPERATING_MODE_ECO: "Eco",
}

# Kept for SetMainPage's own enum arg (unrelated to the override presets
# above) and for climate.py's "which raw modes count as auto/schedule".
OPERATING_MODE_AUTO_VALUES = (OPERATING_MODE_PROGRAM_1, OPERATING_MODE_PROGRAM_2, OPERATING_MODE_PROGRAM_3)

# Override modes - matches OPERATING_MODE_FROST/LOWERED/COMFORT/PARTY/ECO
# above; kept as separate names for climate.py's preset_mode property.
OVERRIDE_MODE_NONE = 0
OVERRIDE_MODE_FROST = OPERATING_MODE_FROST
OVERRIDE_MODE_LOWERED = OPERATING_MODE_LOWERED
OVERRIDE_MODE_COMFORT = OPERATING_MODE_COMFORT
OVERRIDE_MODE_PARTY = OPERATING_MODE_PARTY
OVERRIDE_MODE_ECO = OPERATING_MODE_ECO

OVERRIDE_MODES = {
    OVERRIDE_MODE_NONE: "None",
    OVERRIDE_MODE_FROST: "Frost",
    OVERRIDE_MODE_LOWERED: "Lowered",
    OVERRIDE_MODE_COMFORT: "Comfort",
    OVERRIDE_MODE_PARTY: "Party",
    OVERRIDE_MODE_ECO: "Eco",
}

# OpenTherm status bits
OT_FAULT = 0x01
OT_CH_MODE = 0x02
OT_DHW_MODE = 0x04
OT_FLAME = 0x08
OT_COOLING = 0x10
OT_CH2_MODE = 0x20
OT_DIAGNOSTIC = 0x40

# Update intervals
SCAN_INTERVAL = 30
FAST_UPDATE_INTERVAL = 5
