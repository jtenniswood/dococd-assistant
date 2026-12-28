"""Read-only client for the Doco-CD REST API."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote

from aiohttp import ClientError, ClientSession, ClientTimeout, ContentTypeError
from yarl import URL

from .cadvisor import ContainerMetrics
from .const import CONTAINER_STATES, DEFAULT_CONTEXT, HEALTH_STATES, RUN_STATES


class DocoError(Exception):
    """Monitoring could not be completed."""


class DocoAuthError(DocoError):
    """Doco-CD rejected the API key."""


class DocoPermissionError(DocoError):
    """The API key lacks monitoring permissions."""


class DocoContextError(DocoError):
    """Doco-CD could not find the requested Docker context."""


class DocoResponseError(DocoError):
    """The server did not return the expected Doco-CD response."""


@dataclass(frozen=True)
class Container:
    """A Compose container's reported state."""

    state: str
    service: str | None
    image: str | None
    revision: str | None
    container_id: str | None
    deployed_at: datetime | None


@dataclass(frozen=True)
class Run:
    """Public fields from a Doco-CD deployment run."""

    job_id: str
    status: str
    trigger: str
    created_at: str | None
    finished_at: str | None
    revision: str | None


@dataclass(frozen=True)
class Snapshot:
    """Monitoring data for one Docker context and its Doco-CD instance."""

    projects: dict[str, dict[str, Container]]
    project_runs: dict[str, Run]
    latest_run: Run | None
    runs_available: bool
    container_metrics: dict[str, ContainerMetrics] = field(default_factory=dict)

    @property
    def unhealthy(self) -> list[str]:
        return sorted(
            name
            for project in self.projects.values()
            for name, container in project.items()
            if container.state == "unhealthy"
        )


def normalize_url(value: str) -> URL:
    """Validate a base URL, preserving a reverse proxy path prefix."""
    url = URL(value.strip())
    if (
        url.scheme not in {"http", "https"}
        or not url.host
        or url.user is not None
        or url.password is not None
        or url.query_string
        or url.fragment
    ):
        raise ValueError("A Doco-CD HTTP(S) base URL is required")
    # Access the port to reject invalid values before making a request.
    if not url.port or not 1 <= url.port <= 65535:
        raise ValueError("Invalid port")
    return url.with_path(url.raw_path.rstrip("/"), encoded=True)


def _optional_text(item: dict[str, Any], key: str) -> str | None:
    value = item.get(key)
    return value if isinstance(value, str) and value else None


def _deployment_timestamp(labels: dict[str, Any]) -> datetime | None:
    value = _optional_text(labels, "cd.doco.deployment.timestamp")
    if value is None:
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


class DocoClient:
    """Fetch Compose containers and deployment history."""

    def __init__(
        self, session: ClientSession, base_url: URL, key: str, context: str
    ) -> None:
        self._session = session
        self._base_url = base_url
        self._key = key
        self._context = context

    async def _get_list(
        self,
        path: str,
        params: dict[str, str],
        *,
        empty_error: str | None = None,
        docker_context: bool = False,
    ) -> list[dict[str, Any]]:
        url = URL(f"{str(self._base_url).rstrip('/')}/v1/api/{path}", encoded=True)
        try:
            async with self._session.get(
                url,
                params=params,
                headers={"x-api-key": self._key},
                allow_redirects=False,
                timeout=ClientTimeout(total=10),
            ) as response:
                status = response.status
                if status == HTTPStatus.UNAUTHORIZED:
                    raise DocoAuthError("Doco-CD rejected the API key")
                if status == HTTPStatus.FORBIDDEN:
                    raise DocoPermissionError("Doco-CD denied a monitoring request")
                if status not in {
                    HTTPStatus.OK,
                    HTTPStatus.BAD_REQUEST,
                    HTTPStatus.NOT_FOUND,
                }:
                    raise DocoError(f"Doco-CD returned HTTP {status}")
                selected = response.headers.get("X-Doco-CD-Context")
                payload = await response.json()
        except ContentTypeError, ValueError:
            raise DocoResponseError(
                "Doco-CD did not return a JSON API response"
            ) from None
        except ClientError, TimeoutError:
            raise DocoError("Unable to read a Doco-CD API response") from None

        if isinstance(payload, dict):
            error = payload.get("error")
            empty = (
                status == HTTPStatus.NOT_FOUND
                and empty_error is not None
                and error == empty_error
            )
            if status == HTTPStatus.BAD_REQUEST and error == (
                f"unknown docker context: {self._context}"
            ):
                raise DocoContextError("Doco-CD could not find the Docker context")
            if empty or (status == HTTPStatus.OK and "error" not in payload):
                if (
                    docker_context
                    and selected != self._context
                    and (selected is not None or self._context != DEFAULT_CONTEXT)
                ):
                    raise DocoContextError("Doco-CD did not select the Docker context")
                if empty:
                    return []
                content = payload.get("content")
                if isinstance(content, list) and all(
                    isinstance(item, dict) for item in content
                ):
                    return content

        raise DocoResponseError(
            f"Unexpected response from the Doco-CD API (HTTP {status})"
        )

    async def async_discover_machines(self) -> list[str]:
        """Doco-CD identifies remote machines in the targets of recent runs."""
        records = await self._get_list("runs", {"limit": "200"})
        names = set()
        for record in records:
            targets = record.get("deployments")
            if not isinstance(targets, list):
                continue
            for target in targets:
                if isinstance(target, dict) and (
                    name := _optional_text(target, "context")
                ):
                    names.add(name)
        names.discard(DEFAULT_CONTEXT)
        return [DEFAULT_CONTEXT, *sorted(names, key=str.casefold)]

    def _parse_history(
        self, records: list[dict[str, Any]]
    ) -> tuple[Run | None, dict[str, Run]]:
        project_runs: dict[str, Run] = {}
        latest_run = None
        for record in records:  # Doco-CD returns the newest runs first.
            run = _parse_run(record)
            if run is None:
                continue
            if latest_run is None:
                latest_run = run
            targets = record.get("deployments")
            if not isinstance(targets, list):
                continue
            for target in targets:
                if (
                    isinstance(target, dict)
                    and target.get("context") == self._context
                    and (name := _optional_text(target, "stack"))
                ):
                    project_runs.setdefault(name, run)

        return latest_run, project_runs

    async def _fetch_runs(
        self, require_runs: bool
    ) -> tuple[Run | None, dict[str, Run]] | None:
        try:
            records = await self._get_list("runs", {"limit": "200"})
            return self._parse_history(records)
        except DocoAuthError:
            raise
        except DocoError:
            if require_runs:
                raise
            return None

    async def async_fetch(self, *, require_runs: bool = True) -> Snapshot:
        """Fetch current data without retaining raw inspection payloads."""
        context = {"context": self._context}
        projects = await self._get_list(
            "projects",
            {**context, "all": "true"},
            empty_error="no projects found",
            docker_context=True,
        )
        if any(not _optional_text(project, "Name") for project in projects):
            raise DocoResponseError("A Compose project was missing its name")
        names = sorted({project["Name"] for project in projects})
        limit = asyncio.Semaphore(4)

        async def fetch_project(name: str) -> dict[str, Container]:
            async with limit:
                records = await self._get_list(
                    f"project/{quote(name, safe='')}",
                    context,
                    empty_error=f"project not found: {name}",
                    docker_context=True,
                )
            return _parse_containers(records)

        try:
            async with asyncio.TaskGroup() as tasks:
                runs = tasks.create_task(self._fetch_runs(require_runs))
                containers = {
                    name: tasks.create_task(fetch_project(name)) for name in names
                }
        except* DocoError as errors:
            raise errors.exceptions[0] from None

        history = runs.result()
        latest_run, project_runs = history or (None, {})
        return Snapshot(
            projects={
                name: project
                for name, task in containers.items()
                if (project := task.result())
            },
            project_runs=project_runs,
            latest_run=latest_run,
            runs_available=history is not None,
        )


def _parse_containers(records: list[dict[str, Any]]) -> dict[str, Container]:
    containers = {}
    for item in records:
        labels = item.get("Labels")
        if not isinstance(labels, dict):
            labels = {}
        if str(labels.get("com.docker.compose.oneoff", "")).lower() == "true":
            continue
        name = _optional_text(item, "Name")
        state = _optional_text(item, "State")
        if name is None or state is None:
            raise DocoResponseError("A Compose container was missing its name or state")
        state = state.lower()
        health = item.get("Health")
        if state == "running" and health in HEALTH_STATES:
            state = health
        containers[name] = Container(
            state=state if state in CONTAINER_STATES else "unknown",
            service=_optional_text(item, "Service"),
            image=_optional_text(item, "Image"),
            revision=_optional_text(labels, "cd.doco.deployment.target.sha"),
            container_id=_optional_text(item, "ID"),
            deployed_at=_deployment_timestamp(labels),
        )
    return containers


def _parse_run(record: dict[str, Any]) -> Run | None:
    trigger = record.get("trigger")
    if trigger not in ("poll", "webhook"):
        return None
    status = record.get("status")
    job_id = _optional_text(record, "job_id")
    if status not in RUN_STATES or job_id is None:
        raise DocoResponseError("A deployment run was missing its ID or status")
    return Run(
        job_id=job_id,
        status=status,
        trigger=trigger,
        created_at=_optional_text(record, "created_at"),
        finished_at=_optional_text(record, "finished_at"),
        revision=_optional_text(record, "revision"),
    )
