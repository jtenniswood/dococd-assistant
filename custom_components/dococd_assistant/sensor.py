"""Expose deployment statuses and Compose container health."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Container, Run
from .const import CONTAINER_STATES, DOMAIN, HEALTH_STATES, RUN_STATES
from .coordinator import DocoEntry
from .entity import DocoEntity

_RESOURCE_SENSORS = (
    SensorEntityDescription(
        key="cpu",
        translation_key="container_cpu",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:cpu-64-bit",
    ),
    SensorEntityDescription(
        key="memory",
        translation_key="container_memory",
        native_unit_of_measurement=UnitOfInformation.BYTES,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_unit_of_measurement=UnitOfInformation.MEBIBYTES,
    ),
    *(
        SensorEntityDescription(
            key=key,
            translation_key=f"container_{key}",
            native_unit_of_measurement=UnitOfInformation.BYTES,
            device_class=SensorDeviceClass.DATA_SIZE,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_unit_of_measurement=UnitOfInformation.MEBIBYTES,
        )
        for key in ("network_received", "network_sent")
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DocoEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Discover existing and new Compose containers without restarting."""
    # Remove disk sensors registered by versions that exposed cAdvisor disk I/O.
    registry = entity_registry.async_get(hass)
    for registered in entity_registry.async_entries_for_config_entry(
        registry, entry.entry_id
    ):
        if (
            registered.platform == DOMAIN
            and registered.domain == "sensor"
            and registered.unique_id.rpartition(":container:")[2].endswith(
                (":disk_read", ":disk_written")
            )
        ):
            registry.async_remove(registered.entity_id)

    coordinator = entry.runtime_data
    seen_projects: set[str] = set()
    seen_containers: set[tuple[str, str]] = set()
    async_add_entities([DocoRunSensor(entry), UnhealthyCount(entry, "unhealthy_count")])

    @callback
    def add_projects() -> None:
        if not coordinator.last_update_success:
            return
        entities: list[SensorEntity] = []
        for project, containers in coordinator.data.projects.items():
            if project not in seen_projects:
                entities.append(DocoRunSensor(entry, project))
                entities.append(DocoLastDeployedSensor(entry, project))
                seen_projects.add(project)
            for name in sorted(containers):
                pair = (project, name)
                if pair not in seen_containers:
                    entities.append(DocoContainerSensor(entry, project, name))
                    if coordinator.stats_client is not None:
                        entities.extend(
                            DocoResourceSensor(entry, project, name, description)
                            for description in _RESOURCE_SENSORS
                        )
                    seen_containers.add(pair)
        if entities:
            async_add_entities(entities)

    add_projects()
    entry.async_on_unload(coordinator.async_add_listener(add_projects))


class UnhealthyCount(DocoEntity, SensorEntity):
    """Count containers with a failed Docker health check on this machine."""

    _attr_translation_key = "unhealthy_count"

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.unhealthy)

    @property
    def extra_state_attributes(self) -> dict[str, list[str]]:
        return {"containers": self.coordinator.data.unhealthy}


class DocoRunSensor(DocoEntity, SensorEntity):
    """Show the latest observed Doco-CD run or the latest run targeting a project."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*RUN_STATES, "no_runs"]

    def __init__(self, entry: DocoEntry, project: str | None = None) -> None:
        super().__init__(entry, "deployment", project=project)
        self._project = project
        self._attr_translation_key = "latest_run" if project is None else "project_run"

    @property
    def available(self) -> bool:
        """Require a successful refresh and a present project."""
        return (
            super().available
            and self.coordinator.data.runs_available
            and (
                self._project is None or self._project in self.coordinator.data.projects
            )
        )

    @property
    def _run(self) -> Run | None:
        data = self.coordinator.data
        return (
            data.latest_run
            if self._project is None
            else data.project_runs.get(self._project)
        )

    @property
    def native_value(self) -> str:
        """Report the whole run's status as provided by Doco-CD."""
        run = self._run
        return run.status if run else "no_runs"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose useful run metadata without raw logs or repository URLs."""
        run = self._run
        if run is None:
            return None
        return {
            key: value
            for key, value in {
                "job_id": run.job_id,
                "trigger": run.trigger,
                "created_at": run.created_at,
                "finished_at": run.finished_at,
                "revision": run.revision,
            }.items()
            if value is not None
        }


class DocoLastDeployedSensor(DocoEntity, SensorEntity):
    """Show the newest deployment timestamp recorded on a project's containers."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "last_deployed"

    def __init__(self, entry: DocoEntry, project: str) -> None:
        super().__init__(entry, "last_deployed", project=project)
        self._project = project

    @property
    def available(self) -> bool:
        """Require a successful refresh and a present project."""
        return super().available and self._project in self.coordinator.data.projects

    @property
    def native_value(self) -> datetime | None:
        """Use the latest label when services were deployed at different times."""
        containers = self.coordinator.data.projects.get(self._project, {})
        return max(
            (
                container.deployed_at
                for container in containers.values()
                if container.deployed_at is not None
            ),
            default=None,
        )


class DocoContainerSensor(DocoEntity, SensorEntity):
    """Show Docker health when available and lifecycle state otherwise."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*CONTAINER_STATES, "unknown"]
    _attr_translation_key = "container_status"

    def __init__(self, entry: DocoEntry, project: str, name: str) -> None:
        super().__init__(entry, f"container:{name}", project=project)
        self._project = project
        self._container = name
        self._attr_translation_placeholders = {"container": name}

    @property
    def _record(self) -> Container | None:
        return self.coordinator.data.projects.get(self._project, {}).get(
            self._container
        )

    @property
    def available(self) -> bool:
        """Become unavailable when the container is removed or polling fails."""
        return super().available and self._record is not None

    @property
    def native_value(self) -> str | None:
        """Return the current health or lifecycle state."""
        record = self._record
        return record.state if record else None

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Return the service, image and deployed revision when provided."""
        record = self._record
        if record is None:
            return None
        return {
            key: value
            for key, value in {
                "service": record.service,
                "image": record.image,
                "deployed_revision": record.revision,
            }.items()
            if value is not None
        }


class DocoResourceSensor(DocoEntity, SensorEntity):
    """Expose one cAdvisor measurement for a Compose container."""

    def __init__(
        self,
        entry: DocoEntry,
        project: str,
        name: str,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(entry, f"container:{name}:{description.key}", project=project)
        self.entity_description = description
        self._project = project
        self._container = name
        self._attr_translation_placeholders = {"container": name}

    @property
    def available(self) -> bool:
        """Require a current resource reading for this sensor."""
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> int | float | None:
        """Use Docker's ID to avoid mixing readings from recreated containers."""
        data = self.coordinator.data
        container = data.projects.get(self._project, {}).get(self._container)
        if (
            container is None
            or container.container_id is None
            or container.state not in ("running", "paused", *HEALTH_STATES)
        ):
            return None
        return data.container_metrics.get(container.container_id, {}).get(
            self.entity_description.key
        )
