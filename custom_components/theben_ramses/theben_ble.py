"""BLE client for Theben RAMSES 812."""
from __future__ import annotations

import asyncio
import logging
import struct
from typing import Any

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak_retry_connector import (
    establish_connection,
    retry_bluetooth_connection_error,
)

from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.core import HomeAssistant

from .const import (
    CHAR_CALIBRATION,
    CHAR_CHIMNEY_SWEEP,
    CHAR_COMMAND_NOTIFY,
    CHAR_COMMAND_WRITE,
    CHAR_CURRENT_REGULATOR,
    CHAR_DEVICE_NAME,
    CHAR_DEVICE_TYPE,
    CHAR_DEVICE_VERSION,
    CHAR_DHW_FLOW_RATE,
    CHAR_ERROR_CODE_1,
    CHAR_ERROR_CODE_2,
    CHAR_FLOW_TEMPS,
    CHAR_HEAT_MAX,
    CHAR_HEATING_COOLING,
    CHAR_HYSTERESIS,
    CHAR_INVERT_EXTERNAL,
    CHAR_OPERATING_MODE,
    CHAR_OPTIMIZATION,
    CHAR_OT_STATUS,
    CHAR_OUTDOOR_TEMP,
    CHAR_PD_REGULATOR,
    CHAR_RELAY_LOGIC,
    CHAR_RETURN_FLOW_TEMP,
    CHAR_ROOM_REGULATOR,
    CHAR_STEPPER_POS,
    CHAR_SYSTEM_PRESSURE,
    CHAR_TEMPERATURES,
    CHAR_WATER_TEMPS,
    CMD_TYPE_GET,
    CMD_TYPE_SET,
    CMD_TYPE_SET_NACK,
    OPERATING_MODES,
    SERVICE_OPERATION,
    SERVICE_SETTINGS,
    VALUE_ID_FACTORY_SETTING,
)

_LOGGER = logging.getLogger(__name__)

_VALID_OPERATING_MODES = frozenset(OPERATING_MODES.keys())


# =============================================================================
# TS ("TheSeriell") command channel
#
# This is the protocol the official app actually uses for most commands,
# determined from Bluetooth traffic analysis.
# It runs over a single write characteristic (CHAR_COMMAND_WRITE) and a
# single notify characteristic (CHAR_COMMAND_NOTIFY), both under
# SERVICE_COMMAND (31c80001...). Frame layout:
#
#   byte 0        LEN       = payload_size + 4
#   byte 1        CMD_TYPE  (request: GET=0xA0, SET=0xA2 |
#                             response: SET_ACK=0x22, SET_NACK=0x23,
#                             GET_RESPONSE=0x24)
#   byte 2        VALUE_ID  (see const.py VALUE_ID_*)
#   byte 3..N-2   payload   (raw value bytes; empty for GET requests)
#   byte N-1      checksum  = (~sum(bytes[0..N-2])) & 0xFF
#
# ENCRYPTION - determined from protocol analysis and verified by
# decrypting a real HCI capture of the official app pairing with a fresh
# device (38/40 real captured frames decrypt to checksum-valid TS frames
# with the key below - the other 2 are the bootstrap exchange itself,
# necessarily encrypted with a different, fixed key - see below).
#
#   1. The device's serial number never needs a GATT round-trip at all - the
#      official app already has it, because the device advertises it in
#      plaintext as its BLE local name: "RAMSES3 <serial>" (e.g.
#      "RAMSES3 123456789"). Grab it from the advertisement/scan, not GATT.
#
#   2. The key is the two values concatenated with no separator
#      (byte-for-byte, confirmed):
#
#          key = b"R" + serial + pin   (ASCII)
#
#      The key must be exactly 16 bytes - no padding/truncation. That
#      only comes out to 16 bytes when the PIN is exactly 6 ASCII digits
#      (1 + 9-digit serial + 6-digit pin = 16), so device PINs on this
#      protocol are always 6 digits, zero-padded (e.g. "0000" -> "000000").
#
#   3. The PIN is NOT something the app sends (there's no "PIN SET" frame
#      anywhere in the real capture) - the app requests it, and the device
#      hands it back:
#        a. Connect, subscribe to notifications.
#        b. GET VALUE_ID 15 (BLE_PIN), encrypted with a *fixed bootstrap
#           key*: key = b"R" + serial.encode() + b"000000" (the literal
#           6-digit default). This works even on a device that's had a
#           real PIN configured - it's a protocol constant, not "the
#           device's actual pin" despite the name.
#        c. The device's response payload is the real current PIN as 6
#           ASCII digits (e.g. b"123456" in the reference capture).
#        d. Re-derive the *session key* = b"R" + serial.encode() + real_pin,
#           and use that for every other TS frame for the rest of the
#           connection (GETs, SETs, all of it).
#
#   4. Everything else matches the frame format above exactly: PKCS7-padded
#      to 16 bytes, AES-128-ECB, raw bytes on CHAR_COMMAND_WRITE/NOTIFY.
#      Response cmd_type 0x22 is used generically for "success" (both GET
#      responses and SET acks), 0x23 for NACK/failure - confirmed directly
#      against real traffic, e.g. a SET MainPage temperature outside some
#      valid range coming back NACKed.
#
# None of this needs a user-supplied PIN at all for a factory-default
# device - it's fully self-bootstrapping from the advertised serial number.
# A PIN configured by the user in this integration is no longer used for
# key derivation; it's kept only as a manual override slot in case a
# future firmware/model doesn't support the bootstrap GET.
# =============================================================================


def theseriell_checksum(data: bytes) -> int:
    """Compute the TS frame checksum: one's-complement of the byte sum."""
    return (~sum(data)) & 0xFF


def build_ts_frame(cmd_type: int, value_id: int, payload: bytes = b"") -> bytes:
    """Build a TS command frame (unencrypted)."""
    body = bytes([len(payload) + 4, cmd_type, value_id]) + payload
    return body + bytes([theseriell_checksum(body)])


def parse_ts_frame(frame: bytes) -> tuple[int, int, bytes]:
    """Parse/validate a TS response frame.

    Returns (cmd_type, value_id, payload). Raises ValueError on a bad
    checksum or a too-short frame.
    """
    if len(frame) < 4:
        raise ValueError(f"TS frame too short: {frame.hex()}")
    if frame[-1] != theseriell_checksum(frame[:-1]):
        raise ValueError(f"TS frame checksum mismatch: {frame.hex()}")
    cmd_type = frame[1]
    value_id = frame[2]
    payload = frame[3:-1]
    return cmd_type, value_id, payload


class ThebenRamsesBLEClient:
    """BLE client for communicating with Theben RAMSES 812 thermostat."""

    def __init__(
        self,
        hass: HomeAssistant | None,
        address: str,
        pin: str,
        encryption_key: str = "",
    ) -> None:
        """Initialize the client.

        hass may be None during config flow before the integration is fully set up.
        In that case we fall back to raw BleakClient(address).

        encryption_key: OPTIONAL manual override for the AES-128 key (32
        hex chars), e.g. if you've extracted it directly and the automatic
        serial-number+PIN derivation below (see module docstring) turns out
        to be wrong for your device/firmware. Normally leave this blank -
        the key is derived automatically once we've read the device's
        serial number during connect().
        """
        self._hass = hass
        self._address = address
        self._pin = pin
        self._client: BleakClient | None = None
        self._lock = asyncio.Lock()
        self._notification_queues: dict[str, asyncio.Queue] = {}

        # AES-128-ECB key for the TS command channel. None until derived
        # (or supplied) - see module docstring for the recovered formula.
        self._ts_cipher_key: bytes | None = None
        self._manual_key_override: bytes | None = None
        if encryption_key:
            key_hex = encryption_key.strip().lower().replace(" ", "").replace(":", "").replace("-", "")
            try:
                key_bytes = bytes.fromhex(key_hex)
            except ValueError:
                _LOGGER.error(
                    "Configured encryption_key is not valid hex; ignoring "
                    "and falling back to automatic serial+PIN key derivation"
                )
            else:
                if len(key_bytes) == 16:
                    self._manual_key_override = key_bytes
                    _LOGGER.info("TS command channel: manual AES-128-ECB key override configured")
                else:
                    _LOGGER.error(
                        "Configured encryption_key is %d bytes, expected 16; "
                        "ignoring and falling back to automatic derivation",
                        len(key_bytes),
                    )
        self._ts_lock = asyncio.Lock()
        self._serial_number: str | None = None
        # Set during the bootstrap key-exchange in _establish_ts_encryption_key():
        # True = the bootstrap GET(15)/real-PIN exchange completed and a
        # session key was derived, None = it didn't (see that method's
        # docstring for what can go wrong).
        self.pin_verified: bool | None = None
        # Last successfully-decoded MainPage operating_mode/setpoint -
        # used by _set_main_page() to fill in whichever field isn't being
        # explicitly changed (SET value_id=1 is a single combined command,
        # not per-field - see write_setpoint/write_operating_mode).
        self._last_operating_mode: int | None = None
        # Minimum gap enforced between our own outgoing TS commands,
        # matching the ~500ms spacing the official app uses between
        # commands, observed in captured traffic.
        self._MIN_COMMAND_SPACING = 0.5
        self._last_command_sent_at: float = 0.0
        self._last_setpoint: float | None = None

        # Rolling buffer of raw BLE traffic on the command channel, for
        # diagnosing exactly what the device sends - including anything
        # unsolicited (e.g. if the physical thermostat pushes something
        # unprompted while in learn/teach mode and we happen to be
        # connected). Exposed via a diagnostic sensor. Capped to avoid
        # unbounded memory growth over a long-running HA instance.
        self._raw_traffic_log: list[dict[str, Any]] = []
        self._raw_traffic_log_max = 200
        self._awaiting_response = False

    def _log_raw_traffic(self, direction: str, char_uuid: str, data: bytes, solicited: bool | None = None) -> None:
        """Record one raw BLE traffic event (both to the log and the buffer)."""
        import time as _time
        entry = {
            "time": _time.strftime("%Y-%m-%d %H:%M:%S"),
            "direction": direction,  # "TX" or "RX"
            "characteristic": char_uuid,
            "hex": data.hex(),
            "len": len(data),
        }
        if solicited is not None:
            entry["solicited"] = solicited
        self._raw_traffic_log.append(entry)
        if len(self._raw_traffic_log) > self._raw_traffic_log_max:
            self._raw_traffic_log.pop(0)

        tag = ""
        if solicited is False:
            tag = " *** UNSOLICITED ***"
        _LOGGER.info(
            "RAW BLE %s %s (%d bytes)%s: %s",
            direction, char_uuid, len(data), tag, data.hex(),
        )

    @property
    def is_connected(self) -> bool:
        """Return True if connected."""
        return self._client is not None and self._client.is_connected

    async def connect(self) -> None:
        """Connect to the thermostat with retry logic and service discovery."""
        async with self._lock:
            if self.is_connected:
                return

            _LOGGER.debug("Connecting to %s", self._address)

            # Try to get BLEDevice from HA's bluetooth manager first.
            device: BLEDevice | None = None
            if self._hass is not None:
                device = async_ble_device_from_address(self._hass, self._address, connectable=True)

            # Note: this device does NOT use real BLE-level pairing/bonding.
            # The "PIN" is an application-layer value written to a GATT
            # characteristic after connecting (see the encryption handshake
            # in connect() below), not an
            # OS-level bond. Calling BleakClient.pair()/passing pair=True here
            # triggers real bonding at the BlueZ/OS level, which for this
            # device either invalidates the discovered-services cache via a
            # forced reconnect, or hangs waiting on a pairing agent until it
            # times out. So we deliberately skip pairing entirely.
            if device is not None:
                # Use bleak_retry_connector for robust connection.
                # We use plain BleakClient (not BleakClientWithServiceCache) because
                # the HA wrapper (HaBleakClientWithServiceCache) has issues with
                # lazy service loading on first connection. Plain BleakClient works
                # reliably and service discovery is fast enough.
                _LOGGER.debug("Using bleak_retry_connector with BLEDevice from scanner")
                self._client = await establish_connection(
                    BleakClient,
                    device,
                    name=f"Theben RAMSES {self._address}",
                    max_attempts=4,
                )
            else:
                # Fallback: raw BleakClient with address string.
                _LOGGER.debug("Falling back to raw BleakClient(address)")
                self._client = BleakClient(self._address)
                await self._client.connect()

            _LOGGER.info("Connected to Theben RAMSES at %s", self._address)

            # === CRITICAL: Service discovery must happen before any characteristic lookup ===
            # Note: modern bleak (and HA's HaBleakClientWrapper) discover services
            # automatically as part of connect()/establish_connection() and no longer
            # expose a get_services() method. We just read the populated property.
            _LOGGER.debug("Verifying services were discovered...")
            service_count = len(list(self._client.services))
            _LOGGER.debug("Service discovery complete. Found %d services", service_count)

            # TEMPORARY DIAGNOSTIC: dump the actual GATT table at INFO level so
            # it shows up without needing debug logging enabled. This lets us
            # compare what this specific device really exposes against the
            # UUIDs hardcoded in const.py. Safe to remove once UUIDs are confirmed.
            for service in self._client.services:
                _LOGGER.info("GATT service: %s", service.uuid)
                for char in service.characteristics:
                    _LOGGER.info(
                        "  characteristic: %s  props=%s",
                        char.uuid,
                        char.properties,
                    )

            # Subscribe to the TS command-response notify characteristic
            # FIRST (before sending the PIN) so we can actually see the
            # device's response to the PIN exchange.
            if self._client.services.get_characteristic(CHAR_COMMAND_NOTIFY):
                await self._enable_notifications(CHAR_COMMAND_NOTIFY)
            else:
                _LOGGER.debug(
                    "Command channel notify characteristic %s not found on device",
                    CHAR_COMMAND_NOTIFY,
                )

            # === Encryption handshake (see module docstring for the
            # confirmed protocol - verified against a real capture) ===
            if self._manual_key_override is not None:
                self._ts_cipher_key = self._manual_key_override
                _LOGGER.info("TS command channel: using manually configured AES-128-ECB key")
            else:
                await self._establish_ts_encryption_key(device)

    @staticmethod
    def _extract_serial_from_name(name: str | None) -> str | None:
        """Pull the serial number out of the device's advertised BLE name.

        Confirmed format: "RAMSES3 <serial>", e.g. "RAMSES3 123456789" -
        taken directly from a real advertisement capture. Falls back to
        "the longest run of digits in the name" for any variant naming.
        """
        if not name:
            return None
        import re
        m = re.search(r"(\d{6,})", name)
        return m.group(1) if m else None

    @staticmethod
    def _build_key(serial: str, pin: str) -> bytes:
        """AES-128-ECB key formula, confirmed against real device traffic:

            key = b"R" + serial.encode() + pin.encode()

        The device rejects anything that isn't exactly 16
        bytes, so pin must be 0-padded to 6 digits for a 9-digit serial (as
        confirmed on the reference device/firmware).
        """
        return b"R" + serial.encode("ascii") + pin.encode("ascii")

    async def _establish_ts_encryption_key(self, device: BLEDevice | None) -> None:
        """Derive the AES-128-ECB session key.

        Confirmed sequence (verified against a real capture - 38/40 real
        frames decrypt to checksum-valid TS frames with this key):

          1. Serial number comes from the BLE advertisement's local name
             ("RAMSES3 <serial>"), not a GATT read.
          2. GET VALUE_ID 15 (BLE_PIN), encrypted with a *fixed bootstrap
             key* = build_key(serial, "000000") - this is a protocol
             constant, not "no PIN configured".
          3. The device's response payload is the real current PIN, as 6
             ASCII digits.
          4. Session key = build_key(serial, real_pin) - used for
             everything else from here on.
        """
        name = device.name if device is not None else None
        serial = self._extract_serial_from_name(name)
        if not serial:
            _LOGGER.warning(
                "Could not extract a serial number from the BLE "
                "advertised name (%r); TS commands will be sent "
                "unencrypted, which the device will ignore. If your "
                "device's name doesn't follow the \"RAMSES3 <serial>\" "
                "pattern, set a manual encryption_key in the integration "
                "options instead.",
                name,
            )
            return
        self._serial_number = serial

        bootstrap_key = self._build_key(serial, "000000")
        self._ts_cipher_key = bootstrap_key

        # The connection, service discovery, and notify subscription are
        # all already established by this point - a timeout here is just
        # an occasional missed BLE notification (real-world RF flakiness),
        # not a sign the protocol/key is wrong. Retry the single request a
        # few times before giving up, rather than failing the whole
        # connection over one dropped packet.
        pin_payload: bytes | None = None
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                pin_payload = await self.ts_get(15, timeout=8.0)  # VALUE_ID_BLE_PIN
                break
            except Exception as err:
                last_err = err
                _LOGGER.debug(
                    "Bootstrap GET of VALUE_ID 15 attempt %d/3 failed: %s",
                    attempt, err,
                )
                if attempt < 3:
                    await asyncio.sleep(1.0)

        if pin_payload is None:
            _LOGGER.warning(
                "Bootstrap GET of VALUE_ID 15 (BLE_PIN) failed after 3 "
                "attempts (%s); could not derive the real session key. If "
                "a manual encryption_key is set in the integration "
                "options, that will be tried instead on the next "
                "connection attempt.",
                last_err,
            )
            self._ts_cipher_key = None
            return

        # Confirmed from a real device log: the payload is the 6-digit PIN
        # followed by one extra trailing byte that ISN'T part of the PIN
        # (e.g. b"123456\xdb" - 7 bytes total, not 6). Take only the
        # leading run of ASCII digits rather than requiring the whole
        # payload to be digits.
        digit_bytes = bytearray()
        for b in pin_payload:
            if 0x30 <= b <= 0x39:  # ASCII '0'-'9'
                digit_bytes.append(b)
            else:
                break
        real_pin = digit_bytes.decode("ascii")
        if not real_pin:
            _LOGGER.warning(
                "Bootstrap PIN exchange returned something unexpected "
                "(%r); could not derive the real session key.",
                pin_payload.hex(),
            )
            self._ts_cipher_key = None
            return
        if len(real_pin) != 6:
            _LOGGER.debug(
                "Bootstrap PIN digit run is %d chars (expected 6): %r "
                "(full payload %s) - using it as-is",
                len(real_pin), real_pin, pin_payload.hex(),
            )

        self._ts_cipher_key = self._build_key(serial, real_pin)
        self.pin_verified = True
        _LOGGER.info(
            "TS command channel: session key established (serial=%s)",
            serial,
        )

    @staticmethod
    def _parse_device_info_fields(payload: bytes) -> dict[str, str]:
        """Split the DeviceInfo (VALUE_ID 12) payload into named fields.

        Layout confirmed against a real captured response payload:

            b"01000000\\x00123456789RAMSES3 123456789\\x00\\xc8\\x00\\x001234567890\\x00\\x00"

        i.e. NUL-separated segments:
          [0] version code, e.g. "01000000" (not yet broken down further)
          [1] serial number (fixed-width digits) immediately followed, with
              NO separator, by the variant/model string, e.g.
              "123456789" + "RAMSES3 123456789"
          [2] a short binary field (e.g. b"\\xc8\\x00\\x00")
          [3] another numeric code, e.g. "1234567890"

        Field [1] is what matters for reconnecting - the leading digit run
        is the serial number, which should match the one already parsed
        from the BLE advertisement name in _establish_ts_encryption_key.
        """
        import re

        segments = payload.split(b"\x00")
        fields: dict[str, str] = {}
        if len(segments) > 0:
            fields["version_code"] = segments[0].decode("ascii", errors="replace")
        if len(segments) > 1:
            text = segments[1].decode("ascii", errors="replace")
            m = re.match(r"(\d+)(.*)", text)
            if m:
                fields["serial_number"] = m.group(1)
                if m.group(2):
                    fields["variant"] = m.group(2)
            else:
                fields["serial_number"] = text
        if len(segments) > 3:
            fields["production_code"] = segments[3].decode("ascii", errors="replace")
        return fields

    def get_raw_traffic_log(self) -> list[dict[str, Any]]:
        """Return the rolling buffer of raw BLE command-channel traffic."""
        return list(self._raw_traffic_log)

    async def disconnect(self) -> None:
        """Disconnect from the thermostat."""
        async with self._lock:
            if self._client and self._client.is_connected:
                await self._client.disconnect()
                _LOGGER.info("Disconnected from %s", self._address)
            self._client = None

    async def try_ble_pair(self, timeout: float = 15.0) -> bool:
        """Attempt real BLE-level pairing/bonding (diagnostic, opt-in only).

        RESULT SO FAR: tested against a real device and this made things
        worse, not better. `pair()` hung for the full timeout (BlueZ was
        waiting on a pairing agent that isn't configured in this
        environment), and afterwards the connection was left in a broken
        state ("Service Discovery has not been performed yet" on every
        subsequent call) until a full disconnect/reconnect. That actually
        confirms the original integration author's instinct to avoid real
        bonding - just not for the reason originally written down.

        Conclusion: this device most likely does NOT need OS-level BLE
        bonding to respond on the command channel. The silence on every
        GET is more likely explained by the app's AES-128-ECB encryption
        layer - see the module docstring. Recovering the pairing/key
        derivation will need a real traffic capture, not another `pair()`
        attempt.

        This method is kept only as a diagnostic and now cleans up after
        itself (forces a disconnect so the next connect() gets a fresh,
        working service cache instead of leaving things wedged).
        """
        if not self._client or not self._client.is_connected:
            _LOGGER.error("Cannot pair: not connected")
            return False
        try:
            _LOGGER.info("Attempting BLE-level pairing with %s ...", self._address)
            result = await asyncio.wait_for(self._client.pair(), timeout=timeout)
            _LOGGER.info("BLE pairing result: %s", result)
            return bool(result)
        except asyncio.TimeoutError:
            _LOGGER.error(
                "BLE pairing with %s timed out after %ss (BlueZ was likely "
                "waiting on a pairing agent that isn't configured here). "
                "This device probably doesn't need real bonding - see "
                "try_ble_pair() docstring. Reconnecting to clear the "
                "connection state this left behind...",
                self._address, timeout,
            )
            return False
        except Exception as err:
            _LOGGER.error(
                "BLE pairing with %s failed: %s. Reconnecting to clear "
                "any connection state this left behind...",
                self._address, err,
            )
            return False
        finally:
            # A failed/timed-out pair() call has been observed to leave the
            # connection in a state where service discovery silently stops
            # working. Force a clean reconnect so the integration recovers
            # on its own rather than needing a manual HA restart.
            await self.disconnect()
            try:
                await self.connect()
            except Exception as reconnect_err:
                _LOGGER.error(
                    "Reconnect after pairing attempt failed: %s", reconnect_err
                )

    # NOTE: there used to be a _send_pin() method here that SET VALUE_ID 15
    # with the configured PIN. That was based on a mistaken early
    # assumption. The real capture shows no such frame anywhere -
    # VALUE_ID 15 is only ever GET, never SET, and it's the device that
    # hands the PIN back to the app (see _establish_ts_encryption_key
    # above), not the other way around. Removed accordingly.

    @property
    def encryption_key_hex(self) -> str | None:
        """Return the current AES-128-ECB key as 32 hex chars, if known."""
        return self._ts_cipher_key.hex() if self._ts_cipher_key else None

    @property
    def serial_number(self) -> str | None:
        """Return the device serial number read during connect(), if any."""
        return self._serial_number

    def _notification_handler(self, char_uuid: str) -> Any:
        """Create a notification handler for a characteristic."""
        def handler(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            uuid = str(sender.uuid).lower()
            self._log_raw_traffic("RX", uuid, bytes(data), solicited=self._awaiting_response)
            queue = self._notification_queues.setdefault(uuid, asyncio.Queue())
            queue.put_nowait(bytes(data))
        return handler

    @retry_bluetooth_connection_error(attempts=2)
    async def _read_char(self, service_uuid: str, char_uuid: str) -> bytes:
        """Read a characteristic with retry on transient BLE errors."""
        if not self._client:
            raise RuntimeError("Not connected")
        char = self._client.services.get_characteristic(char_uuid)
        if not char:
            raise RuntimeError(f"Characteristic {char_uuid} not found")
        data = await self._client.read_gatt_char(char)
        _LOGGER.debug("Read %s: %s", char_uuid, data.hex())
        return data

    @retry_bluetooth_connection_error(attempts=2)
    async def _write_char(self, service_uuid: str, char_uuid: str, data: bytes) -> None:
        """Write to a characteristic with retry on transient BLE errors."""
        if not self._client:
            raise RuntimeError("Not connected")
        char = self._client.services.get_characteristic(char_uuid)
        if not char:
            raise RuntimeError(f"Characteristic {char_uuid} not found")
        _LOGGER.debug("Write %s: %s", char_uuid, data.hex())
        await self._client.write_gatt_char(char, data, response=True)

    async def _enable_notifications(self, char_uuid: str) -> None:
        """Enable notifications for a characteristic."""
        if not self._client:
            return
        char = self._client.services.get_characteristic(char_uuid)
        if not char:
            return
        handler = self._notification_handler(char_uuid)
        await self._client.start_notify(char, handler)
        self._notification_queues[char_uuid] = asyncio.Queue()

    # === TS command channel ===

    def _ts_encrypt(self, frame: bytes) -> bytes:
        """Encrypt a TS frame before writing it, if a key is configured.

        No-op (passthrough) until _ts_cipher_key is set, which now happens
        automatically during connect() via _establish_ts_encryption_key()
        (see module docstring for the recovered AES-128-ECB key formula).
        """
        if self._ts_cipher_key is None:
            return frame
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import pad

        cipher = AES.new(self._ts_cipher_key, AES.MODE_ECB)
        return cipher.encrypt(pad(frame, AES.block_size))

    def _ts_decrypt(self, data: bytes) -> bytes:
        """Decrypt a received TS frame, if a key is configured (see above)."""
        if self._ts_cipher_key is None:
            return data
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad

        cipher = AES.new(self._ts_cipher_key, AES.MODE_ECB)
        return unpad(cipher.decrypt(data), AES.block_size)

    @retry_bluetooth_connection_error(attempts=2)
    async def send_ts_command(
        self,
        cmd_type: int,
        value_id: int,
        payload: bytes = b"",
        timeout: float = 5.0,
    ) -> tuple[int, bytes]:
        """Send a TS command and wait for the matching response frame.

        Returns (response_cmd_type, response_payload). Raises TimeoutError
        if no matching notification arrives in time, and ValueError on a
        checksum mismatch or malformed response.

        IMPORTANT correlation note: the notification handler pushes every
        incoming frame onto a queue rather than a single shared "latest
        response" slot. That's not cosmetic - a single shared slot means
        ANY notification (including a stale/unsolicited one that arrived
        just before we started waiting, or a slow response to a PREVIOUS
        timed-out request finally showing up) can satisfy our wait and get
        decoded as if it were the answer to *this* request, even though
        its value_id doesn't match. That's a real bug this device can
        trigger - it does send unsolicited/duplicate notifications
        sometimes. So: drain the queue, discard (but log) anything whose
        value_id doesn't match what we just asked for, and only return
        once we've found - or timed out waiting for - the real match.

        See the module docstring for the current state of encryption
        support - by default frames are sent unencrypted.

        PACING: captured traffic shows the official app spacing its commands
        about 500ms apart - it does not fire commands back-to-back. We've also empirically seen rapid
        consecutive SETs from our own code get NACKed in quick succession.
        So: enforce the same ~500ms minimum gap between our own outgoing
        commands, rather than sending as fast as we can.
        """
        if not self._client:
            raise RuntimeError("Not connected")
        char = self._client.services.get_characteristic(CHAR_COMMAND_WRITE)
        if not char:
            raise RuntimeError(
                f"Command write characteristic {CHAR_COMMAND_WRITE} not found"
            )

        async with self._ts_lock:
            loop = asyncio.get_running_loop()
            since_last = loop.time() - self._last_command_sent_at
            if since_last < self._MIN_COMMAND_SPACING:
                await asyncio.sleep(self._MIN_COMMAND_SPACING - since_last)

            frame = build_ts_frame(cmd_type, value_id, payload)
            wire_bytes = self._ts_encrypt(frame)
            _LOGGER.debug(
                "TS >> cmd_type=0x%02x value_id=%d payload=%s frame=%s",
                cmd_type, value_id, payload.hex(), frame.hex(),
            )

            queue = self._notification_queues.setdefault(CHAR_COMMAND_NOTIFY, asyncio.Queue())
            # Drop anything left over from before this request (e.g. a
            # late duplicate of a previous, already-handled response) so
            # it can't be mistaken for this one either.
            while not queue.empty():
                stale = queue.get_nowait()
                _LOGGER.debug("Discarding stale queued notification: %s", stale.hex())

            self._awaiting_response = True
            self._log_raw_traffic("TX", CHAR_COMMAND_WRITE, wire_bytes)
            deadline = loop.time() + timeout
            try:
                await self._client.write_gatt_char(char, wire_bytes, response=True)
                self._last_command_sent_at = loop.time()

                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"No TS response for value_id={value_id} within {timeout}s"
                        )
                    try:
                        raw = await asyncio.wait_for(queue.get(), timeout=remaining)
                    except asyncio.TimeoutError:
                        raise TimeoutError(
                            f"No TS response for value_id={value_id} within {timeout}s"
                        ) from None

                    decrypted = self._ts_decrypt(raw)
                    try:
                        resp_cmd_type, resp_value_id, resp_payload = parse_ts_frame(decrypted)
                    except Exception as err:
                        _LOGGER.debug("Discarding unparseable notification: %s", err)
                        continue

                    if resp_value_id != value_id:
                        _LOGGER.warning(
                            "Discarding mismatched TS response: expected "
                            "value_id=%d but got value_id=%d (cmd_type=0x%02x, "
                            "payload=%s) - likely a stale/unsolicited "
                            "notification, not a bug in what we sent",
                            value_id, resp_value_id, resp_cmd_type, resp_payload.hex(),
                        )
                        continue

                    break
            finally:
                self._awaiting_response = False

            _LOGGER.debug(
                "TS << cmd_type=0x%02x value_id=%d payload=%s",
                resp_cmd_type, resp_value_id, resp_payload.hex(),
            )

            if resp_cmd_type == CMD_TYPE_SET_NACK:
                raise RuntimeError(
                    f"Device NACKed SET for value_id={value_id}"
                )

            return resp_cmd_type, resp_payload

    async def ts_get(self, value_id: int, timeout: float = 5.0) -> bytes:
        """Send a GET command for value_id and return the raw response payload."""
        _cmd_type, payload = await self.send_ts_command(
            CMD_TYPE_GET, value_id, timeout=timeout
        )
        return payload

    async def ts_set(
        self, value_id: int, payload: bytes, timeout: float = 5.0
    ) -> None:
        """Send a SET command for value_id with the given raw payload."""
        await self.send_ts_command(CMD_TYPE_SET, value_id, payload, timeout=timeout)

    # Convenience wrappers for the three "page" reads - these return RAW
    # bytes. The exact field layout inside each page wasn't recovered from
    # static analysis (only the field *names* were, via the app's debug
    # logging strings - see RAMSES812_BLE_Protocol.md section 3.1). Use
    # these to probe a real device and correlate offsets (e.g. change the
    # setpoint on the physical thermostat and diff the MainPage bytes)
    # before wiring them into sensors.
    async def read_main_page_raw(self) -> bytes:
        """GET MainPage (VALUE_ID 1) - likely mode/setpoint/current temp."""
        return await self.ts_get(1)

    async def read_info_page_raw(self) -> bytes:
        """GET InfoPage (VALUE_ID 2) - flame/pump/flow temp/status fields."""
        return await self.ts_get(2)

    async def read_setting_page_raw(self) -> bytes:
        """GET SettingPage (VALUE_ID 3) - comfort/eco/frost temps, hysteresis, etc."""
        return await self.ts_get(3)

    # === TS response decoders ===
    #
    # Field layouts worked out from protocol analysis. Verified against real captured payloads from a live device -
    # e.g. the SettingPage decoder below consumes exactly 34/34 bytes with
    # textbook-sensible values (20.0C comfort, 17.0C eco, 6.0C frost
    # protect, etc).
    #
    # NOT yet decoded: DateTime (13) beyond the YY/MM/DD/HH/MM/SS guess in
    # read_all_data, and the legacy 71xx/72xx service (not present on this
    # hardware anyway). SettingPageResponse's "local x21/x22" byte fields
    # (summer_winter_rule, optimization) are read but not yet mapped to
    # their real enum meanings - exposed as raw integers for now.

    @staticmethod
    def _decode_main_page(payload: bytes) -> dict[str, Any]:
        """MainPageResponse - 12 bytes.

        operating_mode byte layout: this was originally treated as a flat
        enum (1/2/3/7/8/9/16/32), but a real device log showed it reporting 0x42
        (=0x40 | 0x02) as its genuine, persisted state - not corruption.
        Bit 0x40 is a separate "currently manually overridden" flag that
        can be set alongside the base mode; it isn't part of the enum
        SetMainPage itself expects, and sending it back verbatim in a SET
        gets NACKed (confirmed - a device stuck with this bit set NACKed
        every write attempt until it was masked off here). So: split it
        into a clean base mode (always one of the confirmed valid values,
        safe to echo back in a SET) and a separate boolean flag.
        """
        if len(payload) < 12:
            return {}
        operating_mode_raw, target_temp, min_target_temp, max_target_temp, current_temp, flags, error_state = (
            struct.unpack_from("<BhhhhBH", payload, 0)
        )
        return {
            "operating_mode": operating_mode_raw & 0x3F,
            "operating_mode_raw": operating_mode_raw,
            "manual_override_active": bool(operating_mode_raw & 0x40),
            "setpoint_temp": target_temp / 10.0,
            "min_target_temp": min_target_temp / 10.0,
            "max_target_temp": max_target_temp / 10.0,
            "current_temp": current_temp / 10.0,
            "battery_state": flags & 0x3,
            "heating": bool((flags >> 2) & 0x1),
            "flame": bool((flags >> 3) & 0x1),
            "error_state": error_state,
        }

    @staticmethod
    def _decode_info_page(payload: bytes) -> dict[str, Any]:
        """InfoPageResponse - 17 bytes."""
        if len(payload) < 17:
            return {}
        outdoor_temp, flags, heating_pump, target_flow_temp, current_flow_temp = (
            struct.unpack_from("<hBBHH", payload, 0)
        )
        # 3 raw bytes skipped by the real constructor (skipRawData(3))
        current_hot_water_temp, hot_water_pump, system_pressure, external_input_raw = (
            struct.unpack_from("<HBBh", payload, 11)
        )
        return {
            "outdoor_temp": outdoor_temp / 10.0,
            "heating": bool((flags >> 2) & 0x1),
            "flame": bool((flags >> 3) & 0x1),
            "heating_pump": heating_pump,
            "target_flow_temp": None if target_flow_temp == 9000 else target_flow_temp / 10.0,
            "current_flow_temp": None if current_flow_temp == 9000 else current_flow_temp / 10.0,
            "current_hot_water_temp": None if current_hot_water_temp == 9000 else current_hot_water_temp / 10.0,
            "hot_water_pump": hot_water_pump,
            "system_pressure": system_pressure / 10.0,
            "external_input_raw": external_input_raw,
        }

    @staticmethod
    def _decode_setting_page(payload: bytes) -> dict[str, Any]:
        """SettingPageResponse - 34 bytes."""
        if len(payload) < 34:
            return {}
        (
            wall_balance, comfort_temp, low_temp, frost_protection_temp,
            max_flow, chimney_sweep, summer_winter_rule, weekday_stow,
            sw_month_s2w, sw_daynweek_s2w, sw_month_w2s, sw_daynweek_w2s,
            sw_changeover_hour_w2s, window_detection, pump_protection,
            optimization, target_hot_water_temp, hot_water_service,
            min_comfort_temp, max_comfort_temp, min_lowered_temp,
            max_lowered_temp, min_frost_temp, max_frost_temp,
        ) = struct.unpack_from("<bhhhBBBBBBBBBBBBhBhhhhhh", payload, 0)
        return {
            "wall_balance": wall_balance,
            "comfort_temp": comfort_temp / 10.0,
            "low_temp": low_temp / 10.0,
            "frost_protection_temp": frost_protection_temp / 10.0,
            "max_flow": max_flow,
            "chimney_sweep": chimney_sweep,
            "summer_winter_rule": summer_winter_rule,
            "weekday_stow": weekday_stow,
            "sw_month_s2w": sw_month_s2w,
            "sw_daynweek_s2w": sw_daynweek_s2w,
            "sw_month_w2s": sw_month_w2s,
            "sw_daynweek_w2s": sw_daynweek_w2s,
            "sw_changeover_hour_w2s": sw_changeover_hour_w2s,
            "window_detection": bool(window_detection),
            "pump_protection": bool(pump_protection),
            "optimization": optimization,
            "target_hot_water_temp": target_hot_water_temp / 10.0,
            "hot_water_service": bool(hot_water_service),
            "min_comfort_temp": min_comfort_temp / 10.0,
            "max_comfort_temp": max_comfort_temp / 10.0,
            "min_lowered_temp": min_lowered_temp / 10.0,
            "max_lowered_temp": max_lowered_temp / 10.0,
            "min_frost_temp": min_frost_temp / 10.0,
            "max_frost_temp": max_frost_temp / 10.0,
        }

    @staticmethod
    def _decode_controller(payload: bytes) -> dict[str, Any]:
        """ControllerResponse (VALUE_ID 4) - 21 bytes.

        Layout confirmed from device traffic. This is a
        union-like structure: controller_type selects which regulation
        algorithm is active, and only the fields for *that* algorithm are
        meaningful (the others are still present in the payload but unused
        by the device). All fields decoded regardless, labelled by which
        controller type they belong to - "hysteresis" genuinely exists
        here, confirmed byte-for-byte with a real print() label match.
        """
        if len(payload) < 21:
            return {}
        controller_type = payload[0]
        hysteresis = payload[1]
        amplitude = payload[2]
        period = payload[3]
        offset = payload[6]
        band = payload[11]
        anteil = payload[12]
        footpoint = payload[16]
        endpoint = payload[17]
        displacement = payload[18]
        room_influence = payload[19]
        heating_off = payload[20]
        return {
            "controller_type": controller_type,
            # HysteresisController
            "hysteresis": hysteresis,
            # PulseDurationController
            "amplitude": amplitude,
            "period": period,
            "pulse_offset": offset,
            # RoomTemperatureController
            "band": band,
            "anteil": anteil,
            # OutdoorTemperatureController
            "footpoint": footpoint,
            "endpoint": endpoint,
            "displacement": displacement,
            "room_influence": room_influence,
            "heating_off": heating_off,
        }

    @staticmethod
    def _decode_external_input(payload: bytes) -> dict[str, Any]:
        """ExternalInputResponse (VALUE_ID 5) - 3 bytes.

        Confirmed from device traffic: just a type byte and
        a signed int16 value - no "invert" flag anywhere in this
        structure, despite that being a plausible-sounding setting.
        """
        if len(payload) < 3:
            return {}
        input_type, value = struct.unpack_from("<Bh", payload, 0)
        return {
            "external_input_type": input_type,
            "external_input_value": value,
        }

    # === Encoding helpers ===

    @staticmethod
    def _encode_temperature(value: float) -> bytes:
        """Encode temperature as uint16 LE * 0.1C."""
        raw = int(round(value * 10))
        return struct.pack("<H", raw)

    @staticmethod
    def _decode_temperature(data: bytes) -> float | None:
        """Decode temperature from uint16 LE * 0.1C."""
        if len(data) < 2:
            return None
        raw = struct.unpack("<H", data[:2])[0]
        return raw / 10.0

    @staticmethod
    def _encode_int(value: int, length: int = 1) -> bytes:
        """Encode integer."""
        if length == 1:
            return struct.pack("B", value)
        elif length == 2:
            return struct.pack("<H", value)
        elif length == 4:
            return struct.pack("<I", value)
        return struct.pack("B", value)

    @staticmethod
    def _decode_int(data: bytes, length: int = 1) -> int | None:
        """Decode integer."""
        if len(data) < length:
            return None
        if length == 1:
            return struct.unpack("B", data[:1])[0]
        elif length == 2:
            return struct.unpack("<H", data[:2])[0]
        elif length == 4:
            return struct.unpack("<I", data[:4])[0]
        return None

    # === Read operations ===

    async def read_all_data(self) -> dict[str, Any]:
        """Read all available data from the thermostat.

        Live GATT dumps against a real RAMSES 812/RAMSES3 show that the
        device only exposes SERVICE_COMMAND (31c80001...) plus the standard
        BLE Generic Access / Device Information services - none of the
        legacy per-parameter 71xx/72xx characteristics below actually exist
        on this hardware. So the primary path is now the TS command
        channel. We still probe for the legacy service first (harmless,
        and keeps this working if a different firmware/model does expose
        it), but we no longer let a missing legacy characteristic abort
        the whole read - that was the bug causing "not found" to kill
        every update and leave the config entry stuck retrying forever.
        """
        data: dict[str, Any] = {}

        if not self._client:
            raise RuntimeError("Not connected")

        # --- Primary path: TS command channel ---
        # MainPage/InfoPage/SettingPage layouts verified against real
        # captured device payloads - see the decoders above for details. Raw hex is kept
        # alongside the decoded fields as a diagnostic/fallback.
        if self._client.services.get_characteristic(CHAR_COMMAND_WRITE):
            # Real successful exchanges are usually fast (~150ms), so a 5s
            # per-command timeout was overcautious in the common case - but
            # it's not a hard rule.
            # 2.0s (tried previously) turned out too aggressive - real
            # logs show legitimate responses taking up to 3.3s under
            # weaker signal (RSSI in the -90s), meaning that timeout could
            # cut off a response that was genuinely on its way, not just a
            # dead connection. 3.5s keeps most of the speed win over the
            # original 5s while giving real slow-but-alive responses
            # enough room to arrive.
            fast_timeout = 3.5

            payload = None
            for attempt in range(1, 3):
                try:
                    payload = await self.ts_get(1, timeout=fast_timeout)  # MainPage
                    break
                except Exception as err:
                    _LOGGER.debug(
                        "TS GET value_id=1 (main_page) attempt %d/2 failed: %s",
                        attempt, err,
                    )
            if payload is not None:
                data["main_page_raw"] = payload.hex()
                data.update(self._decode_main_page(payload))
                if "operating_mode" in data:
                    self._last_operating_mode = data["operating_mode"]
                if "setpoint_temp" in data:
                    self._last_setpoint = data["setpoint_temp"]
            else:
                # Zero response to MainPage after 2 tries is a strong
                # signal the command window is already closed for this
                # connection - don't bother spending 5 more timeouts
                # confirming the obvious, just report what we have (raw
                # traffic log etc.) and let the coordinator's stale-
                # connection handling take it from here.
                _LOGGER.debug(
                    "No response at all to MainPage - assuming the command "
                    "window is closed for this connection; skipping the "
                    "rest of this read cycle instead of waiting out more "
                    "timeouts"
                )
                return data

            try:
                payload = await self.ts_get(2, timeout=fast_timeout)  # InfoPage
                data["info_page_raw"] = payload.hex()
                data.update(self._decode_info_page(payload))
            except Exception as err:
                _LOGGER.debug("TS GET value_id=2 (info_page) failed: %s", err)

            try:
                payload = await self.ts_get(3, timeout=fast_timeout)  # SettingPage
                data["setting_page_raw"] = payload.hex()
                data.update(self._decode_setting_page(payload))
            except Exception as err:
                _LOGGER.debug("TS GET value_id=3 (setting_page) failed: %s", err)

            try:
                payload = await self.ts_get(13, timeout=fast_timeout)  # DateTime
                data["date_time_raw"] = payload.hex()
                if len(payload) >= 6:
                    # YY MM DD HH MM SS, confirmed against real device logs
                    # 30s apart (seconds field advanced by the matching
                    # amount both times).
                    yy, mm, dd, hh, mi, ss = payload[0:6]
                    data["device_datetime"] = (
                        f"20{yy:02d}-{mm:02d}-{dd:02d} {hh:02d}:{mi:02d}:{ss:02d}"
                    )
            except Exception as err:
                _LOGGER.debug("TS GET value_id=13 (date_time) failed: %s", err)

            try:
                payload = await self.ts_get(4, timeout=fast_timeout)  # Controller
                data["controller_raw"] = payload.hex()
                data.update(self._decode_controller(payload))
            except Exception as err:
                _LOGGER.debug("TS GET value_id=4 (controller) failed: %s", err)

            try:
                payload = await self.ts_get(5, timeout=fast_timeout)  # ExternalInput
                data["external_input_page_raw"] = payload.hex()
                data.update(self._decode_external_input(payload))
            except Exception as err:
                _LOGGER.debug("TS GET value_id=5 (external_input) failed: %s", err)

            # serial number was already parsed from the BLE advertisement
            # name during connect()'s encryption handshake - reuse that
            # instead of issuing a GET for the same data.
            if self._serial_number:
                data["serial_number"] = self._serial_number
            else:
                try:
                    payload = await self.ts_get(12, timeout=fast_timeout)
                    data["device_info_raw"] = payload.hex()
                    fields = self._parse_device_info_fields(payload)
                    data.update(fields)
                except Exception as err:
                    _LOGGER.debug("TS GET value_id=12 (device_info) failed: %s", err)

            try:
                name_payload = await self.ts_get(11, timeout=fast_timeout)  # DeviceName
                data["device_name"] = name_payload.decode("utf-8", errors="replace").strip("\x00")
            except Exception as err:
                _LOGGER.debug("TS GET DeviceName failed: %s", err)
        else:
            _LOGGER.debug(
                "Command channel write characteristic %s not present; "
                "skipping TS-based reads",
                CHAR_COMMAND_WRITE,
            )

        # --- Legacy path: only attempted if the legacy service actually
        # exists on this device (it doesn't on RAMSES3/RAMSES 812 units
        # we've seen live, but keep this for other models/firmwares) ---
        if self._client.services.get_service(SERVICE_OPERATION) is None:
            _LOGGER.debug(
                "Legacy service %s not present on this device; skipping "
                "legacy per-parameter reads entirely",
                SERVICE_OPERATION,
            )
            return data

        try:
            temp_data = await self._read_char(SERVICE_OPERATION, CHAR_TEMPERATURES)
            if len(temp_data) >= 4:
                data["current_temp"] = self._decode_temperature(temp_data[0:2])
                data["setpoint_temp"] = self._decode_temperature(temp_data[2:4])
        except Exception:
            pass

        try:
            mode_data = await self._read_char(SERVICE_OPERATION, CHAR_OPERATING_MODE)
            if len(mode_data) >= 2:
                byte0 = mode_data[0]
                data["operating_mode"] = byte0 & 0x0F
                if byte0 & 0x10:
                    data["override_mode"] = 1
                elif byte0 & 0x20:
                    data["override_mode"] = 2
                else:
                    data["override_mode"] = 0
                data["holiday_mode"] = mode_data[1] != 0
        except Exception:
            pass

        try:
            ot_data = await self._read_char(SERVICE_OPERATION, CHAR_OT_STATUS)
            if len(ot_data) >= 1:
                byte = ot_data[0]
                data["ot_fault"] = bool(byte & 0x01)
                data["ot_ch_mode"] = bool(byte & 0x02)
                data["ot_dhw_mode"] = bool(byte & 0x04)
                data["ot_flame"] = bool(byte & 0x08)
                data["ot_cooling"] = bool(byte & 0x10)
                data["ot_ch2_mode"] = bool(byte & 0x20)
                data["ot_diagnostic"] = bool(byte & 0x40)
        except Exception:
            pass

        # Error codes
        try:
            err1 = await self._read_char(SERVICE_OPERATION, CHAR_ERROR_CODE_1)
            data["error_code_1"] = self._decode_int(err1, 1)
        except Exception:
            data["error_code_1"] = None

        try:
            err2 = await self._read_char(SERVICE_OPERATION, CHAR_ERROR_CODE_2)
            data["error_code_2"] = self._decode_int(err2, 1)
        except Exception:
            data["error_code_2"] = None

        # Flow temperatures
        try:
            flow_data = await self._read_char(SERVICE_OPERATION, CHAR_FLOW_TEMPS)
            if len(flow_data) >= 4:
                data["actual_flow_temp"] = self._decode_temperature(flow_data[0:2])
                data["nominal_flow_temp"] = self._decode_temperature(flow_data[2:4])
        except Exception:
            pass

        # Water temperatures
        try:
            water_data = await self._read_char(SERVICE_OPERATION, CHAR_WATER_TEMPS)
            if len(water_data) >= 5:
                data["water_temp_1"] = self._decode_temperature(water_data[0:2])
                data["water_temp_2"] = self._decode_temperature(water_data[2:4])
                data["water_temp_flag"] = water_data[4] != 0
        except Exception:
            pass

        # Outdoor temperature
        try:
            outdoor_data = await self._read_char(SERVICE_OPERATION, CHAR_OUTDOOR_TEMP)
            data["outdoor_temp"] = self._decode_temperature(outdoor_data)
        except Exception:
            pass

        # System pressure
        try:
            pressure_data = await self._read_char(SERVICE_OPERATION, CHAR_SYSTEM_PRESSURE)
            data["system_pressure"] = self._decode_temperature(pressure_data)
        except Exception:
            pass

        # DHW flow rate
        try:
            dhw_data = await self._read_char(SERVICE_OPERATION, CHAR_DHW_FLOW_RATE)
            data["dhw_flow_rate"] = self._decode_temperature(dhw_data)
        except Exception:
            pass

        # Return flow temperature
        try:
            return_data = await self._read_char(SERVICE_OPERATION, CHAR_RETURN_FLOW_TEMP)
            if len(return_data) >= 4:
                data["return_flow_temp"] = self._decode_temperature(return_data[0:2])
                data["return_flow_temp_2"] = self._decode_temperature(return_data[2:4])
        except Exception:
            pass

        # Stepper position
        try:
            stepper_data = await self._read_char(SERVICE_OPERATION, CHAR_STEPPER_POS)
            if len(stepper_data) >= 4:
                data["stepper_pos_1"] = self._decode_int(stepper_data[0:2], 2)
                data["stepper_pos_2"] = self._decode_int(stepper_data[2:4], 2)
        except Exception:
            pass

        # Device info
        try:
            dev_type = await self._read_char(SERVICE_OPERATION, CHAR_DEVICE_TYPE)
            data["device_type"] = self._decode_int(dev_type, 1)
        except Exception:
            pass

        try:
            dev_ver = await self._read_char(SERVICE_OPERATION, CHAR_DEVICE_VERSION)
            if len(dev_ver) >= 6:
                data["device_type_ver"] = self._decode_int(dev_ver[0:2], 2)
                data["hw_version"] = self._decode_int(dev_ver[2:4], 2)
                data["fw_version"] = self._decode_int(dev_ver[4:6], 2)
        except Exception:
            pass

        # Device name (legacy characteristic; only overwrites the TS-based
        # device_name above if this legacy read actually succeeds)
        try:
            name_data = await self._read_char(SERVICE_SETTINGS, CHAR_DEVICE_NAME)
            data["device_name"] = name_data.decode("utf-8", errors="replace").strip("\x00")
        except Exception:
            pass

        # Settings
        try:
            cal_data = await self._read_char(SERVICE_SETTINGS, CHAR_CALIBRATION)
            data["calibration"] = self._decode_temperature(cal_data)
        except Exception:
            pass

        try:
            opt_data = await self._read_char(SERVICE_SETTINGS, CHAR_OPTIMIZATION)
            data["optimization"] = self._decode_int(opt_data, 1)
        except Exception:
            pass

        try:
            heat_max_data = await self._read_char(SERVICE_SETTINGS, CHAR_HEAT_MAX)
            data["heat_max"] = self._decode_int(heat_max_data, 1)
        except Exception:
            pass

        try:
            reg_data = await self._read_char(SERVICE_SETTINGS, CHAR_CURRENT_REGULATOR)
            data["current_regulator"] = self._decode_int(reg_data, 1)
        except Exception:
            pass

        try:
            hc_data = await self._read_char(SERVICE_SETTINGS, CHAR_HEATING_COOLING)
            data["heating_cooling"] = self._decode_int(hc_data, 1)
        except Exception:
            pass

        try:
            relay_data = await self._read_char(SERVICE_SETTINGS, CHAR_RELAY_LOGIC)
            data["relay_logic"] = relay_data[0] != 0 if relay_data else None
        except Exception:
            pass

        try:
            inv_data = await self._read_char(SERVICE_SETTINGS, CHAR_INVERT_EXTERNAL)
            data["invert_external"] = inv_data[0] != 0 if inv_data else None
        except Exception:
            pass

        try:
            hysteresis_data = await self._read_char(SERVICE_SETTINGS, CHAR_HYSTERESIS)
            data["hysteresis"] = self._decode_temperature(hysteresis_data)
        except Exception:
            pass

        return data


    # === Write operations ===
    #
    # write_setpoint/write_operating_mode both go through TS SET
    # value_id=1 (MainPage) now - the legacy GATT characteristic path this
    # used to use (SERVICE_OPERATION/CHAR_TEMPERATURES) doesn't exist on
    # this hardware at all (confirmed: "Legacy service ... not present on
    # this device" in every real connection log), so every write was
    # throwing there. Payload format confirmed from device traffic:
    #
    #   byte0    operating_mode
    #   bytes1-2 target_temp, int16 LE, tenths of a degree, clamped to
    #            [-190, 900] by the real app before sending (-19.0C..90.0C)
    #   bytes3-8 6 reserved zero bytes
    #   bytes9-10 extra param, uint16 LE (purpose not confirmed - possibly
    #            an override duration in minutes; sent as 0)
    #
    # Since this is a single combined SET (not per-field), changing only
    # the setpoint still needs a valid operating_mode alongside it, and
    # vice versa - _set_main_page() below fills in whichever one isn't
    # explicitly given from the last successfully decoded MainPage read.

    async def _set_main_page(
        self,
        operating_mode: int | None = None,
        target_temp: float | None = None,
        extra: int = 0,
    ) -> None:
        """Send TS SET value_id=1 (MainPage) - see write op docstring above."""
        if operating_mode is None:
            operating_mode = self._last_operating_mode
        if operating_mode is None:
            raise RuntimeError(
                "Don't know the current operating mode yet (no successful "
                "MainPage read this session) - can't safely send a SET "
                "without it. Try again once the first data refresh has "
                "completed."
            )
        if operating_mode not in _VALID_OPERATING_MODES:
            raise RuntimeError(
                f"Refusing to send operating_mode={operating_mode!r} - not "
                f"one of the known-real values {sorted(_VALID_OPERATING_MODES)}. "
                "This would normally indicate a bug (e.g. a stale/"
                "mismatched cached value) rather than something to just "
                "send to the device as-is."
            )
        if target_temp is None:
            target_temp = self._last_setpoint
        if target_temp is None:
            raise RuntimeError(
                "Don't know the current setpoint yet (no successful "
                "MainPage read this session) - can't safely send a SET "
                "without it. Try again once the first data refresh has "
                "completed."
            )

        raw_temp = int(round(target_temp * 10))
        raw_temp = max(-190, min(900, raw_temp))
        payload = struct.pack("<BhBBBBBBH", operating_mode & 0xFF, raw_temp, 0, 0, 0, 0, 0, 0, extra)
        await self.send_ts_command(CMD_TYPE_SET, 1, payload, timeout=8.0)
        # Update the cache immediately so a rapid-fire second write (e.g.
        # changing mode right after temperature) still has the right
        # complementary value even before the next scheduled read.
        self._last_operating_mode = operating_mode
        self._last_setpoint = raw_temp / 10.0

    @retry_bluetooth_connection_error(attempts=2)
    async def write_setpoint(self, temperature: float) -> None:
        """Write setpoint temperature via TS SET value_id=1."""
        await self._set_main_page(target_temp=temperature)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_operating_mode(self, mode: int, override: int = 0, holiday: bool = False) -> None:
        """Write operating mode via TS SET value_id=1.

        override/holiday params kept for call-site compatibility but no
        longer used - the real device has no separate override/holiday
        bits (see const.py's OPERATING_MODES comment); the mode value
        itself already fully encodes program-vs-override state.
        """
        await self._set_main_page(operating_mode=mode)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_chimney_sweep(self, value: int) -> None:
        """Write chimney sweep test mode."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_OPERATION, CHAR_CHIMNEY_SWEEP, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_error_code_2(self, value: int) -> None:
        """Write error code 2."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_OPERATION, CHAR_ERROR_CODE_2, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_water_temperatures(self, temp: float, flag: bool) -> None:
        """Write water temperatures."""
        temp_bytes = self._encode_temperature(temp)
        data = temp_bytes + temp_bytes + (b"\x01" if flag else b"\x00")
        await self._write_char(SERVICE_OPERATION, CHAR_WATER_TEMPS, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_optimization(self, value: int) -> None:
        """Write optimization setting."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_SETTINGS, CHAR_OPTIMIZATION, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_heat_max(self, value: int) -> None:
        """Write heat max limit."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_SETTINGS, CHAR_HEAT_MAX, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_calibration(self, value: float) -> None:
        """Write calibration offset."""
        data = self._encode_temperature(value)
        await self._write_char(SERVICE_SETTINGS, CHAR_CALIBRATION, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_current_regulator(self, value: int) -> None:
        """Write current regulator selection."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_SETTINGS, CHAR_CURRENT_REGULATOR, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_room_regulator(self, p1: float, p2: float) -> None:
        """Write room regulator params (2 doubles)."""
        data = self._encode_temperature(p1) + self._encode_temperature(p2)
        await self._write_char(SERVICE_SETTINGS, CHAR_ROOM_REGULATOR, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_pd_regulator(self, p1: float, p2: int, p3: float) -> None:
        """Write PD regulator params (double, int, double)."""
        data = self._encode_temperature(p1) + self._encode_int(p2, 2) + self._encode_temperature(p3)
        await self._write_char(SERVICE_SETTINGS, CHAR_PD_REGULATOR, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_hysteresis(self, value: float) -> None:
        """Write hysteresis."""
        data = self._encode_temperature(value)
        await self._write_char(SERVICE_SETTINGS, CHAR_HYSTERESIS, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_relay_logic(self, value: bool) -> None:
        """Write relay logic."""
        data = b"\x01" if value else b"\x00"
        await self._write_char(SERVICE_SETTINGS, CHAR_RELAY_LOGIC, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_invert_external_input(self, value: bool) -> None:
        """Write invert external input."""
        data = b"\x01" if value else b"\x00"
        await self._write_char(SERVICE_SETTINGS, CHAR_INVERT_EXTERNAL, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_heating_cooling(self, value: int) -> None:
        """Write heating/cooling mode."""
        data = self._encode_int(value, 1)
        await self._write_char(SERVICE_SETTINGS, CHAR_HEATING_COOLING, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def write_device_name(self, name: str) -> None:
        """Write device name."""
        data = name.encode("utf-8")
        await self._write_char(SERVICE_SETTINGS, CHAR_DEVICE_NAME, data)

    @retry_bluetooth_connection_error(attempts=2)
    async def perform_factory_reset(self) -> None:
        """Perform factory reset.

        Previously this wrote an empty payload directly to a guessed
        characteristic (31c87214) that was never confirmed to exist in the
        app binary. The app itself performs factory reset as a SET command
        for VALUE_ID_FACTORY_SETTING (8) over the TS command channel, so
        that's what we do now. Falls back to the old raw write only if the
        TS command channel isn't available on this device/firmware.
        """
        try:
            await self.ts_set(VALUE_ID_FACTORY_SETTING, b"")
            return
        except Exception as err:
            _LOGGER.warning(
                "Factory reset via TS command channel failed (%s); "
                "falling back to legacy raw characteristic write",
                err,
            )
        await self._write_char(SERVICE_SETTINGS, "31c87214-64d3-429a-85c2-54686562656e", b"")
