"""Read resource measurements from a machine's cAdvisor instance."""

import re
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

_DOCKER_CGROUP = re.compile(r"(?:docker-)?([0-9a-f]{64})(?:\.scope)?")

type ContainerMetrics = dict[str, int | float]


class CAdvisorError(Exception):
    """cAdvisor could not provide container statistics."""


class CAdvisorClient:
    """Fetch two samples per Docker container in a single request."""

    def __init__(self, session: ClientSession, base_url: URL) -> None:
        self._session = session
        self._url = base_url / "api/v2.0/stats"

    async def async_fetch(self) -> dict[str, ContainerMetrics]:
        """Return the latest measurements indexed by full Docker container ID."""
        try:
            async with self._session.get(
                self._url,
                params={"type": "docker", "recursive": "true", "count": "2"},
                allow_redirects=False,
                timeout=ClientTimeout(total=5),
            ) as response:
                if response.status != 200:
                    raise CAdvisorError(f"cAdvisor returned HTTP {response.status}")
                payload = await response.json()
        except ClientError, ValueError, TimeoutError:
            raise CAdvisorError("Could not read the cAdvisor stats API") from None

        if not isinstance(payload, dict) or any(
            not isinstance(samples, list) for samples in payload.values()
        ):
            raise CAdvisorError("Unexpected cAdvisor stats response")

        metrics = {}
        for path, samples in payload.items():
            match = _DOCKER_CGROUP.fullmatch(path.rsplit("/", 1)[-1])
            if match and samples and isinstance(samples[-1], dict):
                metrics[match[1]] = _parse_sample(samples[-1])
        return metrics


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _uint(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value < 2**64 else None


def _sum_counters(records: Any, key: str) -> int | None:
    if not isinstance(records, list):
        return None
    values = [
        value
        for record in records
        if (value := _uint(_object(record).get(key))) is not None
    ]
    return sum(values) if values else None


def _parse_sample(sample: dict[str, Any]) -> ContainerMetrics:
    cpu_usage = _object(_object(sample.get("cpu_inst")).get("usage"))
    cpu_nanocores = _uint(cpu_usage.get("total"))
    # The v2.0 response includes zero-filled structs for unsupported resources.
    memory = _object(sample.get("memory")) if sample.get("has_memory") else {}
    interfaces = _object(sample.get("network")).get("interfaces")
    disks = _object(sample.get("diskio")).get("io_service_bytes")
    devices = (
        [_object(entry).get("stats") for entry in disks]
        if isinstance(disks, list)
        else []
    )
    return {
        key: value
        for key, value in {
            "cpu": round(cpu_nanocores / 10_000_000, 2)
            if cpu_nanocores is not None
            else None,
            "memory": _uint(memory.get("working_set")),
            "network_received": _sum_counters(interfaces, "rx_bytes"),
            "network_sent": _sum_counters(interfaces, "tx_bytes"),
            "disk_read": _sum_counters(devices, "Read"),
            "disk_written": _sum_counters(devices, "Write"),
        }.items()
        if value is not None
    }
