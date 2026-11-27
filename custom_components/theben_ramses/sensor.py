"""Sensor platform for Theben RAMSES 812."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfTemperature,
    UnitOfPressure,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OPERATING_MODES
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)


SENSORS = [
    # Live telemetry - stays in the main entity list.
    ("outdoor_temp", "Outdoor Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT, None),
    ("target_flow_temp", "Target Flow Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT, None),
    ("current_flow_temp", "Current Flow Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT, None),
    ("current_hot_water_temp", "Current Hot Water Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, SensorStateClass.MEASUREMENT, None),
    ("system_pressure", "System Pressure", SensorDeviceClass.PRESSURE, UnitOfPressure.BAR, SensorStateClass.MEASUREMENT, None),

    # Device *settings* (from SettingPageResponse, confirmed real - see
    # theben_ble.py's _decode_setting_page). These are configuration
    # values, not live readings, so they're marked CONFIG - Home Assistant
    # groups CONFIG entities into a separate "Configuration" section on
    # the device page instead of the main controls list. Read-only for now
    # (writing SettingPage hasn't been worked out yet - only
    # MainPage/setpoint writes are confirmed).
    ("comfort_temp", "Comfort Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, None, EntityCategory.CONFIG),
    ("low_temp", "Lowered (Eco) Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, None, EntityCategory.CONFIG),
    ("frost_protection_temp", "Frost Protection Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, None, EntityCategory.CONFIG),
    ("target_hot_water_temp", "Target Hot Water Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, None, EntityCategory.CONFIG),
    ("wall_balance", "Wall Balance (Calibration Offset)", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, None, EntityCategory.CONFIG),

    # Controller settings (VALUE_ID 4, ControllerResponse - confirmed real,
    # including "Hysteresis" matched byte-for-byte against a real print()
    # label in the vendor library). This is a union-like structure: only
    # the fields matching the device's actual controller_type are
    # meaningful, but all are exposed since which type is active on any
    # given unit isn't something we can assume in code.
    ("controller_type", "Controller Type", None, None, None, EntityCategory.CONFIG),
    ("hysteresis", "Hysteresis", None, None, None, EntityCategory.CONFIG),
    ("amplitude", "Amplitude (Pulse Duration Controller)", None, None, None, EntityCategory.CONFIG),
    ("period", "Period (Pulse Duration Controller)", None, None, None, EntityCategory.CONFIG),
    ("pulse_offset", "Offset (Pulse Duration Controller)", None, None, None, EntityCategory.CONFIG),
    ("band", "Band (Room Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("anteil", "Anteil (Room Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("footpoint", "Footpoint (Outdoor Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("endpoint", "Endpoint (Outdoor Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("displacement", "Displacement (Outdoor Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("room_influence", "Room Influence (Outdoor Temperature Controller)", None, None, None, EntityCategory.CONFIG),
    ("heating_off", "Heating Off (Outdoor Temperature Controller)", None, None, None, EntityCategory.CONFIG),

    # Technical/diagnostic values - also out of the main list, grouped
    # under "Diagnostic" instead of "Configuration" since these aren't
    # settings, just background/technical info.
    ("error_state", "Error State", None, None, None, EntityCategory.DIAGNOSTIC),
    ("battery_state", "Battery State", None, None, None, EntityCategory.DIAGNOSTIC),
    ("external_input_raw", "External Input (raw)", None, None, None, EntityCategory.DIAGNOSTIC),
    ("device_datetime", "Device Date/Time", None, None, None, EntityCategory.DIAGNOSTIC),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for key, name, device_class, unit, state_class, entity_category in SENSORS:
        entities.append(ThebenRamsesSensor(coordinator, key, name, device_class, unit, state_class, entity_category))

    # Add special sensors
    entities.append(ThebenRamsesOperatingModeSensor(coordinator))
    entities.append(ThebenRamsesRawTrafficLogSensor(coordinator))

    async_add_entities(entities)


class ThebenRamsesSensor(CoordinatorEntity[ThebenRamsesCoordinator], SensorEntity):
    """Sensor entity for Theben RAMSES 812."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ThebenRamsesCoordinator,
        key: str,
        name: str,
        device_class: SensorDeviceClass | None,
        unit: str | None,
        state_class: SensorStateClass | None,
        entity_category: EntityCategory | None = None,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class
        self._attr_entity_category = entity_category
        self._attr_unique_id = f"{coordinator._client._address}_{key}"

    @property
    def native_value(self) -> Any:
        """Return the state."""
        return self.coordinator.data.get(self._key)

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data.get(self._key) is not None


class ThebenRamsesOperatingModeSensor(CoordinatorEntity[ThebenRamsesCoordinator], SensorEntity):
    """Operating mode sensor."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Operating Mode"

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_operating_mode_text"

    @property
    def native_value(self) -> str | None:
        """Return operating mode as text."""
        mode = self.coordinator.data.get("operating_mode")
        if mode is not None:
            return OPERATING_MODES.get(mode, f"Unknown ({mode})")
        return None


class ThebenRamsesRawTrafficLogSensor(CoordinatorEntity[ThebenRamsesCoordinator], SensorEntity):
    """Diagnostic sensor exposing a rolling log of raw BLE command-channel
    traffic (both what we send and everything the device sends back,
    including anything unsolicited).

    State is just the running count (something changing over time is
    useful to glance at); the actual data is in the `entries` attribute -
    check it under Developer Tools -> States, or Settings -> Devices ->
    this entity -> Attributes. Each entry has: time, direction (TX/RX),
    characteristic, hex, len, and (for RX) whether it was solicited (i.e.
    arrived while we were actively waiting on a response to something we
    just sent) or not. An unsolicited RX is the interesting case - it
    means the device pushed something without being asked, which is
    exactly what you'd expect if e.g. pressing a physical "learn"/teach
    button on the thermostat itself triggers it to send something to
    whatever's currently connected.

    Disabled by default since it's a debugging aid, not day-to-day data.
    """

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Raw BLE Traffic Log"
    _attr_icon = "mdi:radio-tower"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_raw_ble_traffic_log"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int:
        """Return the number of entries currently buffered."""
        return len(self.coordinator.client.get_raw_traffic_log())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the full rolling traffic log."""
        entries = self.coordinator.client.get_raw_traffic_log()
        unsolicited_count = sum(
            1 for e in entries if e.get("direction") == "RX" and e.get("solicited") is False
        )
        return {
            "entries": entries,
            "unsolicited_rx_count": unsolicited_count,
        }
