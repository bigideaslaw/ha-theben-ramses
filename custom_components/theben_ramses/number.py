"""Number platform for Theben RAMSES 812."""
from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)

NUMBERS = [
    ("setpoint_temp", "Setpoint Temperature", 5.0, 35.0, 0.5, UnitOfTemperature.CELSIUS, NumberDeviceClass.TEMPERATURE, "async_write_setpoint"),
    # calibration/hysteresis/heat_max removed - they wrote to a legacy GATT
    # characteristic (SERVICE_SETTINGS) that doesn't exist on this
    # hardware ("Legacy service ... not present on this device" in every
    # real connection log), so they never actually worked. Removed rather
    # than leave permanently-broken entities around.
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up number entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ThebenRamsesNumber(coordinator, key, name, min_val, max_val, step, unit, device_class, write_method)
        for key, name, min_val, max_val, step, unit, device_class, write_method in NUMBERS
    ])


class ThebenRamsesNumber(CoordinatorEntity[ThebenRamsesCoordinator], NumberEntity):
    """Number entity for Theben RAMSES 812."""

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
        min_val: float,
        max_val: float,
        step: float,
        unit: str | None,
        device_class: NumberDeviceClass | None,
        write_method: str,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_native_min_value = min_val
        self._attr_native_max_value = max_val
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._write_method = write_method
        self._attr_unique_id = f"{coordinator._client._address}_{key}_number"

    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        return self.coordinator.data.get(self._key)

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data.get(self._key) is not None

    async def async_set_native_value(self, value: float) -> None:
        """Set new value."""
        method = getattr(self.coordinator, self._write_method)
        await method(value)
