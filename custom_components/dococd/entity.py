"""Common device identity for Doco-CD entities."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DocoCoordinator, DocoEntry


class DocoEntity(CoordinatorEntity[DocoCoordinator]):
    """Link monitoring entities to their machine or Compose project."""

    _attr_has_entity_name = True

    def __init__(
        self, entry: DocoEntry, key: str, *, project: str | None = None
    ) -> None:
        super().__init__(entry.runtime_data)
        scope = entry.entry_id if project is None else f"{entry.entry_id}:{project}"
        self._attr_unique_id = f"{scope}:{key}"
        if project is None:
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, scope)},
                name=f"{entry.title} {project}",
                model="Docker Compose project",
                via_device_id=self.coordinator.device_id,
            )
