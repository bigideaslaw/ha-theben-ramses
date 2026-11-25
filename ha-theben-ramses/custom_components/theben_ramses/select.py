"""Select platform for Theben RAMSES 812."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OPERATING_MODES
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)

OPERATING_MODE_OPTIONS = [OPERATING_MODES[k] for k in sorted(OPERATING_MODES.keys())]
OPERATING_MODE_MAP = {v: k for k, v in OPERATING_MODES.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up select entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ThebenRamsesOperatingModeSelect(coordinator),
        ThebenRamsesCurrentRegulatorSelect(coordinator),
        ThebenRamsesHeatingCoolingSelect(coordinator),
    ])


class ThebenRamsesOperatingModeSelect(CoordinatorEntity[ThebenRamsesCoordinator], SelectEntity):
    """Operating mode select."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Operating Mode Select"
    _attr_options = OPERATING_MODE_OPTIONS

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_operating_mode_select"

    @property
    def current_option(self) -> str | None:
        """Return current option."""
        mode = self.coordinator.data.get("operating_mode")
        if mode is not None:
            return OPERATING_MODES.get(mode)
        return None

    @property
    def available(self) -> bool:
        """Return True if available."""
        return self.coordinator.last_update_success

    async def async_select_option(self, option: str) -> None:
        """Select option."""
        mode = OPERATING_MODE_MAP.get(option, 1)  # 1 = Program 1 (schedule/auto)
        await self.coordinator.async_write_operating_mode(mode)


class ThebenRamsesCurrentRegulatorSelect(CoordinatorEntity[ThebenRamsesCoordinator], SelectEntity):
    """Current regulator select."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Current Regulator"
    _attr_options = ["Off", "Room", "Outdoor", "Room+Outdoor"]
    _attr_options_map = {"Off": 0, "Room": 1, "Outdoor": 2, "Room+Outdoor": 3}

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_current_regulator_select"

    @property
    def current_option(self) -> str | None:
        """Return current option."""
        val = self.coordinator.data.get("current_regulator")
        if val is not None:
            for name, num in self._attr_options_map.items():
                if num == val:
                    return name
        return None

    @property
    def available(self) -> bool:
        """Return True if available."""
        return self.coordinator.last_update_success

    async def async_select_option(self, option: str) -> None:
        """Select option."""
        value = self._attr_options_map.get(option, 0)
        await self.coordinator.async_write_current_regulator(value)


class ThebenRamsesHeatingCoolingSelect(CoordinatorEntity[ThebenRamsesCoordinator], SelectEntity):
    """Heating/Cooling mode select."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Heating/Cooling Mode"
    _attr_options = ["Heating", "Cooling"]
    _attr_options_map = {"Heating": 0, "Cooling": 1}

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_heating_cooling_select"

    @property
    def current_option(self) -> str | None:
        """Return current option."""
        val = self.coordinator.data.get("heating_cooling")
        if val is not None:
            for name, num in self._attr_options_map.items():
                if num == val:
                    return name
        return None

    @property
    def available(self) -> bool:
        """Return True if available."""
        return self.coordinator.last_update_success

    async def async_select_option(self, option: str) -> None:
        """Select option."""
        value = self._attr_options_map.get(option, 0)
        await self.coordinator.async_write_heating_cooling(value)
