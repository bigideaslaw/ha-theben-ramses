"""Switch platform for Theben RAMSES 812."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)

SWITCHES = [
    # relay_logic/invert_external removed - same legacy-GATT-characteristic
    # issue as number.py's calibration/hysteresis/heat_max (see comment
    # there). Never actually worked on this hardware.
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up switch entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ThebenRamsesSwitch(coordinator, key, name, write_method)
        for key, name, write_method in SWITCHES
    ])


class ThebenRamsesSwitch(CoordinatorEntity[ThebenRamsesCoordinator], SwitchEntity):
    """Switch entity for Theben RAMSES 812."""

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
        write_method: str,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._write_method = write_method
        self._attr_unique_id = f"{coordinator._client._address}_{key}_switch"

    @property
    def is_on(self) -> bool | None:
        """Return True if the switch is on."""
        return self.coordinator.data.get(self._key)

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data.get(self._key) is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on."""
        method = getattr(self.coordinator, self._write_method)
        await method(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        method = getattr(self.coordinator, self._write_method)
        await method(False)
