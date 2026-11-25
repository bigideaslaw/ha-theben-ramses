"""Climate platform for Theben RAMSES 812."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
    HVACAction,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    OPERATING_MODE_AUTO_VALUES,
    OPERATING_MODE_PROGRAM_1,
    OVERRIDE_MODE_NONE,
    OVERRIDE_MODE_FROST,
    OVERRIDE_MODE_LOWERED,
    OVERRIDE_MODE_COMFORT,
    OVERRIDE_MODE_PARTY,
    OVERRIDE_MODE_ECO,
)
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)

# hvac_mode is a coarse OFF/HEAT/AUTO concept HA expects; the real device
# has a much richer set of modes (see OPERATING_MODES in const.py). Any of
# the 3 schedule programs read back as AUTO; any manual override reads
# back as HEAT. There's no real device-level HVACMode.OFF (frost
# protection is the closest thing, and is exposed as a preset instead).
REVERSE_HVAC_MAP = {
    HVACMode.AUTO: OPERATING_MODE_PROGRAM_1,
    HVACMode.HEAT: OVERRIDE_MODE_COMFORT,
}

# preset_mode maps 1:1 onto the real override values, confirmed against
# the device's reported operating modes.
PRESET_MAP = {
    OVERRIDE_MODE_NONE: "none",
    OVERRIDE_MODE_FROST: "frost",
    OVERRIDE_MODE_LOWERED: "lowered",
    OVERRIDE_MODE_COMFORT: "comfort",
    OVERRIDE_MODE_PARTY: "party",
    OVERRIDE_MODE_ECO: "eco",
}

REVERSE_PRESET_MAP = {v: k for k, v in PRESET_MAP.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up climate entity."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ThebenRamsesClimate(coordinator)])


class ThebenRamsesClimate(CoordinatorEntity[ThebenRamsesCoordinator], ClimateEntity):
    """Climate entity for Theben RAMSES 812."""

    _attr_has_entity_name = True
    _attr_name = "Thermostat"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_min_temp = 5.0
    _attr_max_temp = 35.0
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
    )
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.AUTO]
    _attr_preset_modes = ["none", "frost", "lowered", "comfort", "party", "eco"]

    @property
    def unique_id(self) -> str:
        """Return unique ID."""
        return f"{self.coordinator._client._address}_climate"

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    @property
    def current_temperature(self) -> float | None:
        """Return current temperature."""
        return self.coordinator.data.get("current_temp")

    @property
    def target_temperature(self) -> float | None:
        """Return target temperature."""
        return self.coordinator.data.get("setpoint_temp")

    @property
    def hvac_mode(self) -> HVACMode:
        """Return HVAC mode.

        Real device modes are much richer than HA's OFF/HEAT/AUTO (see
        OPERATING_MODES in const.py) - any of the 3 schedule programs maps
        to AUTO, anything else (a manual override) maps to HEAT. The
        specific override is exposed via preset_mode instead.
        """
        mode = self.coordinator.data.get("operating_mode")
        return HVACMode.AUTO if mode in OPERATING_MODE_AUTO_VALUES else HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return HVAC action."""
        if self.coordinator.data.get("flame"):
            return HVACAction.HEATING
        if self.coordinator.data.get("heating"):
            return HVACAction.IDLE
        return HVACAction.OFF

    @property
    def preset_mode(self) -> str | None:
        """Return preset mode."""
        mode = self.coordinator.data.get("operating_mode", OVERRIDE_MODE_NONE)
        return PRESET_MAP.get(mode, "none")

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.data.get("current_temp") is not None

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            await self.coordinator.async_write_setpoint(temp)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set HVAC mode."""
        mode = REVERSE_HVAC_MAP.get(hvac_mode, OPERATING_MODE_PROGRAM_1)
        await self.coordinator.async_write_operating_mode(mode)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set preset mode."""
        mode = REVERSE_PRESET_MAP.get(preset_mode, OPERATING_MODE_PROGRAM_1)
        await self.coordinator.async_write_operating_mode(mode)
