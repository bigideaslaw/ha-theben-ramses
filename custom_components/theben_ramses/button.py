"""Button platform for Theben RAMSES 812."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ThebenRamsesCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities."""
    coordinator: ThebenRamsesCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ThebenRamsesFactoryResetButton(coordinator),
        ThebenRamsesRawPageButton(coordinator, "Main Page (raw)", "read_main_page_raw"),
        ThebenRamsesRawPageButton(coordinator, "Info Page (raw)", "read_info_page_raw"),
        ThebenRamsesRawPageButton(coordinator, "Setting Page (raw)", "read_setting_page_raw"),
        ThebenRamsesPairButton(coordinator),
    ])


class ThebenRamsesFactoryResetButton(CoordinatorEntity[ThebenRamsesCoordinator], ButtonEntity):
    """Factory reset button."""

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Factory Reset"
    _attr_icon = "mdi:factory"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_factory_reset"

    async def async_press(self) -> None:
        """Press the button."""
        await self.coordinator.async_perform_factory_reset()


class ThebenRamsesRawPageButton(CoordinatorEntity[ThebenRamsesCoordinator], ButtonEntity):
    """Diagnostic button: GET a TS command channel page and log the raw bytes.

    These exist to help finish mapping the MainPage/InfoPage/SettingPage
    payload layouts against a real device - press one, then check the
    Home Assistant log (info level) for the returned hex. Disabled by
    default since they're a debugging aid, not day-to-day functionality.
    """

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_icon = "mdi:bug-outline"
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: ThebenRamsesCoordinator,
        name: str,
        client_method: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_name = f"Read {name}"
        self._client_method = client_method
        slug = client_method
        self._attr_unique_id = f"{coordinator._client._address}_{slug}"

    async def async_press(self) -> None:
        """Press the button: GET the page and log the raw response."""
        client = self.coordinator.client
        method = getattr(client, self._client_method)
        try:
            data: bytes = await method()
            _LOGGER.info(
                "%s raw response (%d bytes): %s",
                self._attr_name,
                len(data),
                data.hex(),
            )
        except Exception as err:
            _LOGGER.error("%s failed: %s", self._attr_name, err)


class ThebenRamsesPairButton(CoordinatorEntity[ThebenRamsesCoordinator], ButtonEntity):
    """Diagnostic button: attempt real BLE-level pairing/bonding.

    See ThebenRamsesBLEClient.try_ble_pair() for why this is manual/opt-in
    rather than automatic. Check the Home Assistant log after pressing.
    """

    @property
    def device_info(self):
        """Group under the shared Theben RAMSES device."""
        return self.coordinator.device_info

    _attr_has_entity_name = True
    _attr_name = "Try BLE Pairing"
    _attr_icon = "mdi:bluetooth-connect"
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ThebenRamsesCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator._client._address}_try_ble_pair"

    async def async_press(self) -> None:
        """Press the button: attempt BLE pairing."""
        await self.coordinator.async_try_ble_pair()
