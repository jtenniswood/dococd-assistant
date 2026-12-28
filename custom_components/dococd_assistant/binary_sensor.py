"""Show whether the Doco-CD connection is reporting data."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DocoEntry
from .entity import DocoEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DocoEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the connection indicator."""
    async_add_entities([DocoConnectionSensor(entry, "connection")])


class DocoConnectionSensor(DocoEntity, BinarySensorEntity):
    """Report whether the most recent poll succeeded."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "connection"

    @property
    def available(self) -> bool:
        """Report a failed connection as disconnected."""
        return True

    @property
    def is_on(self) -> bool:
        """Check if the machine's monitoring data can be refreshed."""
        return self.coordinator.last_update_success
