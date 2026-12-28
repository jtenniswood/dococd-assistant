"""Monitor Docker Compose projects and deployment runs from Doco-CD."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry

from .const import DOMAIN
from .coordinator import DocoCoordinator, DocoEntry

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: DocoEntry) -> bool:
    """Start monitoring one machine."""
    coordinator = DocoCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    coordinator.device_id = (
        device_registry.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            model="Doco-CD connection",
        )
        .id
    )
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DocoEntry) -> bool:
    """Stop monitoring one machine."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
