"""DataUpdateCoordinator for Theben RAMSES 812."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, SCAN_INTERVAL
from .theben_ble import ThebenRamsesBLEClient

_LOGGER = logging.getLogger(__name__)


class ThebenRamsesCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator to manage data fetching for Theben RAMSES 812."""

    # Base (fast) and backed-off (slow) polling intervals. A user-observed
    # pattern (real data only ever showing up ~every 8 minutes, no matter
    # how often we tried) suggests this device may only open its command
    # window on its own internal cycle, independent of how often we knock -
    # in which case polling every 30s is mostly wasted connection churn
    # rather than actually improving our odds. Back off toward that
    # observed period on repeated total failures, and snap straight back
    # to fast polling the instant a real response comes through, so we're
    # not slow to notice once the device is genuinely reachable again.
    _MAX_BACKOFF_SECONDS = 480  # 8 minutes
    _BACKOFF_FAILURE_THRESHOLD = 3  # don't back off after just one blip

    def __init__(
        self, hass: HomeAssistant, address: str, pin: str, encryption_key: str = ""
    ) -> None:
        """Initialize the coordinator."""
        self._client = ThebenRamsesBLEClient(hass, address, pin, encryption_key)
        self._consecutive_failures = 0
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL),
        )

    async def async_config_entry_first_refresh(self) -> None:
        """Perform first refresh and connect."""
        await self._client.connect()
        await super().async_config_entry_first_refresh()

    async def async_disconnect(self) -> None:
        """Disconnect from the device."""
        await self._client.disconnect()

    @property
    def device_info(self) -> DeviceInfo:
        """Group every entity from this integration under one HA device."""
        serial = (self.data or {}).get("serial_number")
        return DeviceInfo(
            identifiers={(DOMAIN, self._client._address)},
            name="Theben RAMSES",
            manufacturer="Theben",
            model="RAMSES3",
            serial_number=serial,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from the thermostat.

        This device's BLE connection can go quietly "deaf" after sitting
        open for a while - every TS request just times out with no error,
        while bleak still happily reports is_connected=True (the link
        layer itself is fine, the peripheral's just not answering
        commands anymore for whatever reason on its end). A fresh
        connect() reliably clears this (every reconnect in real logs gets
        fast, clean responses right away) but nothing was ever forcing
        one - so once this starts, the integration was just stuck hammering
        a zombie connection indefinitely.

        Force a reconnect the moment a cycle gets literally nothing back
        (no current_temp - i.e. even MainPage, the most-retried GET,
        failed outright) rather than waiting through more failed cycles
        first. read_all_data now also fails fast (~4s instead of ~35s)
        when MainPage gets zero response, specifically so this can happen
        quickly - getting back to a fresh connection sooner is what
        actually seems to restore command flow, so there's no reason to
        delay it.
        """
        try:
            if not self._client.is_connected:
                await self._client.connect()
            data = await self._client.read_all_data()

            if data.get("current_temp") is None:
                self._consecutive_failures += 1
                _LOGGER.warning(
                    "Update cycle got no data at all (%d in a row) - "
                    "connection looks stale, forcing a reconnect before "
                    "the next attempt",
                    self._consecutive_failures,
                )
                try:
                    await self._client.disconnect()
                except Exception:
                    pass
                self._apply_backoff()
            else:
                if self._consecutive_failures:
                    _LOGGER.info(
                        "Got real data again after %d failed cycles - "
                        "back to normal %ds polling",
                        self._consecutive_failures, SCAN_INTERVAL,
                    )
                self._consecutive_failures = 0
                self._apply_backoff()

            return data
        except Exception as err:
            # is_connected can still report True even when the connection
            # is in a broken/stale state (e.g. after a failed pairing
            # attempt, or a dropped notification subscription) - force a
            # disconnect so the *next* update cycle does a real reconnect
            # and fresh service discovery instead of repeating the same
            # failure indefinitely.
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._consecutive_failures += 1
            self._apply_backoff()
            raise UpdateFailed(f"Failed to communicate with thermostat: {err}") from err

    def _apply_backoff(self) -> None:
        """Adjust the polling interval based on recent success/failure.

        Doubles the interval (capped at _MAX_BACKOFF_SECONDS) once failures
        pass _BACKOFF_FAILURE_THRESHOLD in a row, resets to the fast base
        interval immediately on any success.
        """
        if self._consecutive_failures == 0:
            new_interval = SCAN_INTERVAL
        elif self._consecutive_failures < self._BACKOFF_FAILURE_THRESHOLD:
            new_interval = SCAN_INTERVAL
        else:
            doublings = self._consecutive_failures - self._BACKOFF_FAILURE_THRESHOLD + 1
            new_interval = min(SCAN_INTERVAL * (2 ** doublings), self._MAX_BACKOFF_SECONDS)

        new_td = timedelta(seconds=new_interval)
        if self.update_interval != new_td:
            _LOGGER.debug("Adjusting poll interval to %ds", new_interval)
            self.update_interval = new_td

    async def async_write_setpoint(self, temperature: float) -> None:
        """Write new setpoint temperature."""
        await self._client.write_setpoint(temperature)
        await self.async_request_refresh()

    async def async_write_operating_mode(self, mode: int, override: int = 0, holiday: bool = False) -> None:
        """Write operating mode."""
        await self._client.write_operating_mode(mode, override, holiday)
        await self.async_request_refresh()

    async def async_write_chimney_sweep(self, value: int) -> None:
        """Write chimney sweep mode."""
        await self._client.write_chimney_sweep(value)
        await self.async_request_refresh()

    async def async_write_error_code_2(self, value: int) -> None:
        """Write error code 2."""
        await self._client.write_error_code_2(value)
        await self.async_request_refresh()

    async def async_write_water_temperatures(self, temp: float, flag: bool) -> None:
        """Write water temperatures."""
        await self._client.write_water_temperatures(temp, flag)
        await self.async_request_refresh()

    async def async_write_optimization(self, value: int) -> None:
        """Write optimization setting."""
        await self._client.write_optimization(value)
        await self.async_request_refresh()

    async def async_write_heat_max(self, value: int) -> None:
        """Write heat max limit."""
        await self._client.write_heat_max(value)
        await self.async_request_refresh()

    async def async_write_calibration(self, value: float) -> None:
        """Write calibration offset."""
        await self._client.write_calibration(value)
        await self.async_request_refresh()

    async def async_write_current_regulator(self, value: int) -> None:
        """Write current regulator."""
        await self._client.write_current_regulator(value)
        await self.async_request_refresh()

    async def async_write_room_regulator(self, p1: float, p2: float) -> None:
        """Write room regulator params."""
        await self._client.write_room_regulator(p1, p2)
        await self.async_request_refresh()

    async def async_write_pd_regulator(self, p1: float, p2: int, p3: float) -> None:
        """Write PD regulator params."""
        await self._client.write_pd_regulator(p1, p2, p3)
        await self.async_request_refresh()

    async def async_write_hysteresis(self, value: float) -> None:
        """Write hysteresis."""
        await self._client.write_hysteresis(value)
        await self.async_request_refresh()

    async def async_write_relay_logic(self, value: bool) -> None:
        """Write relay logic."""
        await self._client.write_relay_logic(value)
        await self.async_request_refresh()

    async def async_write_invert_external_input(self, value: bool) -> None:
        """Write invert external input."""
        await self._client.write_invert_external_input(value)
        await self.async_request_refresh()

    async def async_write_heating_cooling(self, value: int) -> None:
        """Write heating/cooling mode."""
        await self._client.write_heating_cooling(value)
        await self.async_request_refresh()

    async def async_write_device_name(self, name: str) -> None:
        """Write device name."""
        await self._client.write_device_name(name)
        await self.async_request_refresh()

    async def async_perform_factory_reset(self) -> None:
        """Perform factory reset."""
        await self._client.perform_factory_reset()
        await self.async_request_refresh()

    async def async_try_ble_pair(self) -> bool:
        """Diagnostic: attempt real BLE-level pairing/bonding."""
        return await self._client.try_ble_pair()

    @property
    def client(self) -> ThebenRamsesBLEClient:
        """Return the BLE client."""
        return self._client
