"""Config flow for Theben RAMSES 812 integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME, CONF_PIN
from homeassistant.data_entry_flow import FlowResult

from .const import CONF_ENCRYPTION_KEY, DOMAIN
from .theben_ble import ThebenRamsesBLEClient

_LOGGER = logging.getLogger(__name__)

# Theben RAMSES service UUID (short form for matching).
# Confirmed from the device's GATT table and traffic: this is the command
# service, NOT 31c87001 which was an earlier, unverified guess.
THEBEN_SERVICE_UUID = "31c80001"


class ThebenRamsesConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Theben RAMSES 812."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovered_devices: dict[str, bluetooth.BluetoothServiceInfoBleak] = {}
        self._selected_device: bluetooth.BluetoothServiceInfoBleak | None = None
        self._pin: str = ""
        self._encryption_key: str = ""

    async def async_step_bluetooth(
        self, discovery_info: bluetooth.BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle the bluetooth discovery step."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()

        self._selected_device = discovery_info
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm discovery."""
        assert self._selected_device is not None
        discovery_info = self._selected_device

        if user_input is not None:
            return await self.async_step_connect()

        self._set_confirm_only()
        placeholders = {
            "name": discovery_info.name or discovery_info.address,
            "address": discovery_info.address,
        }
        self.context["title_placeholders"] = placeholders
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders=placeholders,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the user step to pick discovered device or enter manually."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Check if user selected a discovered device or entered manual address
            if user_input.get("manual_address"):
                # Manual entry
                address = user_input["manual_address"].strip().upper()
                # Basic MAC validation
                if len(address) != 17 or ":" not in address:
                    errors["base"] = "invalid_address"
                else:
                    await self.async_set_unique_id(address, raise_on_progress=False)
                    self._abort_if_unique_id_configured()
                    self._selected_device = bluetooth.BluetoothServiceInfoBleak(
                        name="Theben RAMSES",
                        address=address,
                        rssi=-50,
                        manufacturer_data={},
                        service_data={},
                        service_uuids=[],
                        source="manual",
                        device=None,
                        advertisement=None,
                        connectable=True,
                        time=0,
                        tx_power=None,
                    )
                    return await self.async_step_connect()
            elif user_input.get(CONF_ADDRESS):
                # Selected from dropdown
                address = user_input[CONF_ADDRESS]
                await self.async_set_unique_id(address, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                self._selected_device = self._discovered_devices[address]
                return await self.async_step_connect()
            else:
                errors["base"] = "no_selection"

        # Build discovered devices list
        current_addresses = self._async_current_ids()
        self._discovered_devices = {}

        try:
            all_discovered = bluetooth.async_discovered_service_info(self.hass)
            _LOGGER.debug("Total discovered BLE devices: %d", len(all_discovered))

            for discovery_info in all_discovered:
                address = discovery_info.address
                if address in current_addresses or address in self._discovered_devices:
                    continue

                # Check for Theben service UUID - match partial to be lenient
                service_uuids = [str(u).lower() for u in (discovery_info.service_uuids or [])]
                _LOGGER.debug(
                    "Checking device %s (%s) - UUIDs: %s",
                    address,
                    discovery_info.name,
                    service_uuids,
                )

                # Match any UUID containing the Theben base pattern
                is_theben = any(
                    THEBEN_SERVICE_UUID in u or "theben" in u
                    for u in service_uuids
                )

                # Also check device name as fallback
                name = (discovery_info.name or "").lower()
                if is_theben or "theben" in name or "ramses" in name:
                    self._discovered_devices[address] = discovery_info
                    _LOGGER.info(
                        "Found Theben RAMSES device: %s (%s)",
                        address,
                        discovery_info.name,
                    )

        except Exception as err:
            _LOGGER.exception("Error scanning for devices: %s", err)
            errors["base"] = "scan_error"

        # Build the schema
        schema_fields: dict[Any, Any] = {}

        if self._discovered_devices:
            schema_fields[vol.Optional(CONF_ADDRESS)] = vol.In(
                {
                    addr: f"{info.name or 'Unknown'} ({addr})"
                    for addr, info in self._discovered_devices.items()
                }
            )

        schema_fields[vol.Optional("manual_address")] = str

        data_schema = vol.Schema(schema_fields)

        return self.async_show_form(
            step_id="user",
            data_schema=data_schema,
            errors=errors,
            description_placeholders={
                "discovered_count": str(len(self._discovered_devices)),
            },
        )

    async def async_step_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Connect and let the client self-bootstrap the encryption key.

        No PIN entry needed: the device advertises its own serial number,
        and hands back its own current PIN over an encrypted bootstrap
        exchange the moment we connect (see theben_ble.py's module
        docstring - confirmed against a real traffic capture). This step
        just does that and reports the outcome; user_input is only ever
        the "Retry" button on an error screen, its value doesn't matter.
        """
        errors: dict[str, str] = {}
        assert self._selected_device is not None

        client = ThebenRamsesBLEClient(self.hass, self._selected_device.address, "")
        try:
            await client.connect()
        except Exception as err:
            _LOGGER.warning(
                "Could not connect to %s: %s", self._selected_device.address, err,
            )
            errors["base"] = "cannot_connect"
        else:
            if client.encryption_key_hex is None:
                # Connected fine, but couldn't extract a serial number from
                # the advertised BLE name (see theben_ble.py docstring) or
                # the bootstrap PIN exchange failed. Fall back to manual key
                # entry instead of blocking setup entirely.
                try:
                    await client.disconnect()
                except Exception:
                    pass
                return await self.async_step_encryption_key()
            self._encryption_key = client.encryption_key_hex
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

        if not errors:
            return self.async_create_entry(
                title=self._selected_device.name or self._selected_device.address,
                data={
                    CONF_ADDRESS: self._selected_device.address,
                    CONF_NAME: self._selected_device.name or "Theben RAMSES",
                    CONF_PIN: "",
                    CONF_ENCRYPTION_KEY: self._encryption_key,
                },
            )

        return self.async_show_form(
            step_id="connect",
            data_schema=vol.Schema({}),
            errors=errors,
        )

    async def async_step_encryption_key(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Fallback step: manual AES key entry.

        Only reached if we could connect but couldn't self-bootstrap the
        AES-128-ECB key (see theben_ble.py's module docstring) - e.g. the
        device's advertised BLE name doesn't match the confirmed
        "RAMSES3 <serial>" pattern, or the bootstrap PIN exchange failed.
        If you have the key some other way (e.g. from a live traffic
        capture of your own device),
        enter it here as 32 hex characters. Leave blank to finish setup
        anyway - commands will be sent unencrypted, which the device will
        likely ignore, but you can add the key later by reconfiguring this
        integration.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            key_hex = user_input.get(CONF_ENCRYPTION_KEY, "").strip().lower()
            if key_hex:
                key_hex = key_hex.replace(" ", "").replace(":", "").replace("-", "")
                try:
                    key_bytes = bytes.fromhex(key_hex)
                except ValueError:
                    errors["base"] = "invalid_key_hex"
                else:
                    if len(key_bytes) != 16:
                        errors["base"] = "invalid_key_length"

            if not errors:
                assert self._selected_device is not None
                return self.async_create_entry(
                    title=self._selected_device.name or self._selected_device.address,
                    data={
                        CONF_ADDRESS: self._selected_device.address,
                        CONF_NAME: self._selected_device.name or "Theben RAMSES",
                        CONF_PIN: "",
                        CONF_ENCRYPTION_KEY: key_hex,
                    },
                )

        data_schema = vol.Schema(
            {
                vol.Optional(CONF_ENCRYPTION_KEY, default=""): str,
            }
        )
        return self.async_show_form(
            step_id="encryption_key",
            data_schema=data_schema,
            errors=errors,
        )
