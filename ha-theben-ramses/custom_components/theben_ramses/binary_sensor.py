"""Binary sensor platform for Theben RAMSES 812."""
from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)

BINARY_SENSORS = [
    # Confirmed real fields (see theben_ble.py's _decode_main_page /
    # _decode_info_page / _decode_setting_page - worked out from
    # protocol analysis and verified against a live device). heating/flame appear in both MainPage and InfoPage;
    # whichever page was read most recently wins, which is fine since
    # they're the same underlying device state either way.
    ("flame", "Flame On", BinarySensorDeviceClass.HEAT),
    ("heating", "Heating Active", None),
    ("manual_override_active", "Manual Override Active", None),
    ("heating_pump", "Heating Pump", None),
    ("hot_water_pump", "Hot Water Pump", None),
    ("window_detection", "Window Detection", None),
    ("pump_protection", "Pump Protection", None),
    ("hot_water_service", "Hot Water Service", None),
    # NOTE: the previous OpenTherm-style sensors here (ot_fault,
    # ot_dhw_mode, ot_cooling, ot_ch2_mode, ot_diagnostic, holiday_mode,
    # water_temp_flag, relay_logic, invert_external) didn't correspond to
    # any field found in the real MainPage/InfoPage/SettingPage
    # structures for this device (a RAMSES3 room thermostat, not an
    # OpenTherm boiler controller) - removed rather than leave them
    # permanently "unavailable" for no reason.
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensor entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ThebenRamsesBinarySensor(coordinator, key, name, device_class)
        for key, name, device_class in BINARY_SENSORS
    ])


class ThebenRamsesBinarySensor(CoordinatorEntity[ThebenRamsesCoordinator], BinarySensorEntity):
    """Binary sensor entity for Theben RAMSES 812."""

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
        device_class: BinarySensorDeviceClass | None,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_device_class = device_class
        self._attr_unique_id = f"{coordinator._client._address}_{key}"

    @property
    def is_on(self) -> bool | None:
        """Return True if the binary sensor is on."""
        return self.coordinator.data.get(self._key)

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data.get(self._key) is not None
