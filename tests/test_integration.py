"""Exercise Home Assistant's setup and sensors over the Doco-CD HTTP contract."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import ConfigEntries, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.setup import async_setup_component


def container(health: str = "", state: str = "running") -> dict:
    return {
        "Name": "photos-web-1",
        "State": state,
        "Health": health,
        "Service": "web",
        "Image": "example/photos:1",
        "Labels": {
            "cd.doco.deployment.target.sha": "revision1",
            "example.secret": "should-never-be-exposed",
        },
    }


def run(status: str, context: str, job_id: str, trigger: str = "poll") -> dict:
    return {
        "job_id": job_id,
        "status": status,
        "trigger": trigger,
        "deployments": [{"context": context, "stack": "photos"}],
        "message": "raw logs should never be exposed",
        "repository": "https://credentials@example.com/photos.git",
    }


@dataclass
class DocoServer:
    """Simulate the documented API responses, including empty project 404s."""

    url: str = ""
    key: str = "secret"
    permitted: bool = True
    runs_down: bool = False
    down: set[str] = field(default_factory=set)
    projects: dict = field(default_factory=dict)
    runs: list[dict] = field(default_factory=list)
    stats_url: str = ""
    stats_down: bool = False
    stats: dict = field(default_factory=dict)

    async def get_stats(self, request: web.Request) -> web.Response:
        assert request.method == "GET"
        assert "x-api-key" not in request.headers
        assert request.query == {"type": "docker", "recursive": "true", "count": "2"}
        if self.stats_down:
            return web.json_response({}, status=503)
        return web.json_response(self.stats)

    async def get(self, request: web.Request) -> web.Response:
        assert request.method == "GET"
        if request.headers.get("x-api-key") != self.key:
            return web.json_response({"error": "unauthorized"}, status=401)
        if not self.permitted:
            return web.json_response({"error": "forbidden"}, status=403)
        path = request.match_info["path"]
        if path == "runs":
            if self.runs_down:
                return web.json_response({}, status=503)
            return web.json_response({"content": self.runs, "job_id": "request"})
        context = request.query.get("context", "default")
        if context in self.down:
            return web.json_response({"error": "docker unavailable"}, status=503)
        headers = {"X-Doco-CD-Context": context}
        projects = self.projects.get(context)
        if projects is None:
            return web.json_response(
                {"error": f"unknown docker context: {context}"},
                status=400,
                headers=headers,
            )
        if path == "projects":
            assert request.query["all"] == "true"
            if not projects:
                return web.json_response(
                    {"error": "no projects found"}, status=404, headers=headers
                )
            return web.json_response(
                {"content": [{"Name": project} for project in projects]},
                headers=headers,
            )
        name = path.removeprefix("project/")
        if not projects.get(name):
            return web.json_response(
                {"error": f"project not found: {name}"}, status=404, headers=headers
            )
        return web.json_response({"content": projects[name]}, headers=headers)


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = ConfigEntries(instance, {})
    loader.async_setup(instance)
    assert await async_load_base_functionality(instance)
    assert await async_setup_component(instance, "network", {})
    try:
        yield instance
    finally:
        await instance.async_stop(force=True)


@pytest.fixture
async def server():
    instance = DocoServer()
    app = web.Application()
    app.router.add_get("/proxy/v1/api/{path:.*}", instance.get, allow_head=False)
    app.router.add_get("/monitor/api/v2.0/stats", instance.get_stats, allow_head=False)
    async with TestServer(app) as test_server:
        instance.url = str(test_server.make_url("/proxy/"))
        instance.stats_url = str(test_server.make_url("/monitor/"))
        yield instance


async def add_machine(hass, server, name, context="", key="secret"):
    result = await hass.config_entries.flow.async_init(
        "dococd_assistant", context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"url": server.url, "api_key": key},
    )

    if result.get("step_id") == "machine":
        target = context or "default"
        options = result["data_schema"].schema["machine"].config["options"]
        if target not in {option["value"] for option in options}:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"machine": "/manual"}
            )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"machine": target}
        )
    if result.get("step_id") == "confirm":
        expected = sum(
            len(items) for items in server.projects[context or "default"].values()
        )
        preview = result["description_placeholders"]
        assert preview["summary"] == str(expected)
        assert len(preview["preview"].splitlines()) == expected
        if expected:
            assert "photos-web-1" in preview["preview"]
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": name}
        )
    return result


def state(hass, platform, entry, suffix):
    entity_id = entity_registry.async_get(hass).async_get_entity_id(
        platform, "dococd_assistant", f"{entry.entry_id}:{suffix}"
    )
    return hass.states.get(entity_id) if entity_id else None


async def test_machine_isolation_and_dynamic_discovery(hass, server):
    """The same project and container names can appear on different machines."""
    server.projects = {
        "default": {"photos": [container("healthy")]},
        "remote": {"photos": [container("unhealthy")]},
    }
    server.runs = [
        run("failed", "remote", "job2"),
        run("succeeded", "default", "job1"),
    ]
    local = (await add_machine(hass, server, "NAS"))["result"]
    remote = (await add_machine(hass, server, "Media Server", "remote"))["result"]
    await hass.async_block_till_done()
    assert local.state is ConfigEntryState.LOADED
    assert remote.state is ConfigEntryState.LOADED
    registry = device_registry.async_get(hass)
    for entry in (local, remote):
        project = registry.async_get_device_by_identifier(
            ("dococd_assistant", f"{entry.entry_id}:photos"), entry.entry_id
        )
        assert project.name == "photos"
        assert project.via_device_id == entry.runtime_data.device_id
    suffix = "photos:container:photos-web-1"
    healthy = state(hass, "sensor", local, suffix)
    assert healthy.state == "healthy"
    assert healthy.attributes["deployed_revision"] == "revision1"
    assert "example.secret" not in healthy.attributes
    assert state(hass, "sensor", remote, suffix).state == "unhealthy"
    assert state(hass, "sensor", local, "photos:deployment").state == "succeeded"
    assert state(hass, "sensor", remote, "photos:deployment").state == "failed"
    latest = state(hass, "sensor", local, "deployment")
    assert latest.state == "failed"
    assert latest.attributes["job_id"] == "job2"
    assert "repository" not in latest.attributes
    assert "message" not in latest.attributes

    server.down.add("default")
    await local.runtime_data.async_refresh()
    assert state(hass, "binary_sensor", local, "connection").state == "off"
    assert state(hass, "sensor", local, suffix).state == "unavailable"
    assert state(hass, "binary_sensor", remote, "connection").state == "on"
    assert state(hass, "sensor", remote, suffix).state == "unhealthy"

    server.down.clear()
    server.projects["default"]["photos"] = [
        container(state="exited"),
        {**container(), "Name": "photos-web-2"},
        {
            **container(),
            "Name": "photos-web-run-oneoff",
            "Labels": {"com.docker.compose.oneoff": "True"},
        },
    ]
    await local.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", local, "connection").state == "on"
    assert state(hass, "sensor", local, suffix).state == "exited"
    assert (
        state(hass, "sensor", local, "photos:container:photos-web-2").state == "running"
    )
    assert not state(hass, "sensor", local, "photos:container:photos-web-run-oneoff")

    server.projects["default"] = {}
    await local.runtime_data.async_refresh()
    assert state(hass, "binary_sensor", local, "connection").state == "on"
    assert state(hass, "sensor", local, suffix).state == "unavailable"
    assert state(hass, "sensor", local, "photos:deployment").state == "unavailable"
    assert state(hass, "sensor", local, "photos:last_deployed").state == "unavailable"
    assert await hass.config_entries.async_unload(local.entry_id)
    assert local.state is ConfigEntryState.NOT_LOADED
    assert state(hass, "sensor", local, suffix).attributes["restored"]
    assert state(hass, "sensor", remote, suffix).state == "unhealthy"


async def test_setup_validation_and_empty_inventory(hass, server):
    """Empty machines can be set up while bad credentials and contexts are rejected."""
    server.projects = {"default": {}}
    invalid = await add_machine(hass, server, "NAS", key="wrong")
    assert invalid["errors"] == {"api_key": "invalid_auth"}
    server.permitted = False
    forbidden = await add_machine(hass, server, "NAS")
    assert forbidden["errors"] == {"api_key": "missing_permissions"}
    server.permitted = True
    unknown = await add_machine(hass, server, "NAS", "unknown")
    assert unknown["errors"] == {"base": "unknown_context"}

    result = await add_machine(hass, server, "NAS")
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", entry, "deployment").state == "no_runs"
    duplicate = await add_machine(hass, server, "Same machine", "default")
    assert duplicate["reason"] == "already_configured"


async def test_reconfigure_retains_entity_identity(hass, server):
    """Rotating a key and changing the label preserve the container entity ID."""
    server.projects = {"default": {"photos": [container("healthy")]}}
    entry = (await add_machine(hass, server, "NAS"))["result"]
    await hass.async_block_till_done()
    suffix = "photos:container:photos-web-1"
    before = state(hass, "sensor", entry, suffix).entity_id
    registry = device_registry.async_get(hass)
    project = registry.async_get_device_by_identifier(
        ("dococd_assistant", f"{entry.entry_id}:photos"), entry.entry_id
    )
    registry.async_update_device(
        project.id, name="NAS photos", name_by_user="My photos"
    )
    result = await hass.config_entries.flow.async_init(
        "dococd_assistant",
        context={"source": "reconfigure", "entry_id": entry.entry_id},
    )
    server.key = "new-secret"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Renamed NAS", "url": server.url, "api_key": server.key},
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.title == "Renamed NAS"
    assert state(hass, "sensor", entry, suffix).entity_id == before
    assert state(hass, "sensor", entry, suffix).state == "healthy"
    project = registry.async_get(project.id)
    assert project.name == "photos"
    assert project.name_by_user == "My photos"


async def test_large_inventory_and_monitoring_options(hass, server):
    """Preview and monitor more than 20 containers and apply a new check interval."""
    server.projects = {
        "default": {
            "photos": [{**container(), "Name": f"photos-web-{i}"} for i in range(1, 26)]
        },
        "remote": {},
    }
    local = (await add_machine(hass, server, "NAS"))["result"]
    remote = (await add_machine(hass, server, "Remote", "remote"))["result"]
    await hass.async_block_till_done()
    for i in range(1, 26):
        assert state(hass, "sensor", local, f"photos:container:photos-web-{i}")
    assert local.runtime_data.update_interval == timedelta(seconds=60)

    result = await hass.config_entries.options.async_init(local.entry_id)
    assert result["data_schema"]({}) == {"poll_interval": 60}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"poll_interval": 90}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert local.runtime_data.update_interval == timedelta(seconds=90)
    assert remote.runtime_data.update_interval == timedelta(seconds=60)
    result = await hass.config_entries.options.async_init(local.entry_id)
    assert result["data_schema"]({}) == {"poll_interval": 90}


async def test_optional_container_resource_sensors(hass, server):
    """Match readings by Docker ID and keep health working through a stats outage."""
    container_id = "a" * 64
    replacement_id = "b" * 64
    local_container = {**container("healthy"), "ID": container_id}
    server.projects = {
        "default": {"photos": [local_container]},
        "remote": {"photos": [{**container(), "ID": replacement_id}]},
    }
    sample = {
        "cpu_inst": {"usage": {"total": 1_250_000_000}},
        "has_memory": True,
        "memory": {"working_set": 2_097_152},
        "network": {
            "interfaces": [
                {"rx_bytes": 1_048_576, "tx_bytes": 0},
                {"rx_bytes": 2_097_152, "tx_bytes": 1_048_576},
            ]
        },
        "diskio": {"io_service_bytes": [{"stats": {"Read": 4_194_304, "Write": 0}}]},
    }
    server.stats = {
        f"/system.slice/docker-{container_id}.scope": [{}, sample],
        f"/docker/{replacement_id}": [
            {"has_memory": False, "memory": {"working_set": 0}}
        ],
    }
    local = (await add_machine(hass, server, "NAS"))["result"]
    remote = (await add_machine(hass, server, "Remote", "remote"))["result"]
    prefix = "photos:container:photos-web-1"
    assert state(hass, "sensor", local, f"{prefix}:cpu") is None

    registry = entity_registry.async_get(hass)
    retired_sensors = [
        registry.async_get_or_create(
            "sensor",
            local.domain,
            f"{local.entry_id}:{prefix}:{key}",
            config_entry=local,
            suggested_object_id=f"photos_web_1_{key}",
        )
        for key in ("disk_read", "disk_written", "network_received", "network_sent")
    ]

    result = await hass.config_entries.options.async_init(local.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"poll_interval": 60, "cadvisor_url": "not-a-url"}
    )
    assert result["errors"] == {"cadvisor_url": "invalid_stats_url"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"poll_interval": 60, "cadvisor_url": server.stats_url}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    readings = {
        "cpu": 125,
        "memory": 2,
    }
    for key, expected in readings.items():
        sensor_state = state(hass, "sensor", local, f"{prefix}:{key}")
        assert float(sensor_state.state) == expected
        assert sensor_state.attributes["unit_of_measurement"] == (
            "%" if key == "cpu" else "MiB"
        )
    memory = state(hass, "sensor", local, f"{prefix}:memory")
    assert (
        registry.async_get(memory.entity_id).options["sensor"][
            "suggested_display_precision"
        ]
        == 1
    )
    assert state(hass, "sensor", remote, f"{prefix}:cpu") is None
    for retired in retired_sensors:
        assert registry.async_get(retired.entity_id) is None
        assert (
            registry.async_get_entity_id("sensor", local.domain, retired.unique_id)
            is None
        )

    server.stats_down = True
    await local.runtime_data.async_refresh()
    assert state(hass, "sensor", local, f"{prefix}:cpu").state == "unavailable"
    assert state(hass, "sensor", local, prefix).state == "healthy"
    assert state(hass, "binary_sensor", local, "connection").state == "on"

    server.stats_down = False
    await local.runtime_data.async_refresh()
    cpu = state(hass, "sensor", local, f"{prefix}:cpu")
    assert float(cpu.state) == 125
    local_container["ID"] = replacement_id
    await local.runtime_data.async_refresh()
    cpu_after_recreate = state(hass, "sensor", local, f"{prefix}:cpu")
    assert cpu_after_recreate.entity_id == cpu.entity_id
    assert cpu_after_recreate.state == "unavailable"
    assert state(hass, "sensor", local, f"{prefix}:memory").state == "unavailable"

    local_container.update(ID=container_id, State="exited")
    await local.runtime_data.async_refresh()
    assert state(hass, "sensor", local, f"{prefix}:cpu").state == "unavailable"
    assert state(hass, "sensor", local, prefix).state == "exited"

    result = await hass.config_entries.options.async_init(local.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"poll_interval": 60, "cadvisor_url": ""}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert "cadvisor_url" not in local.options
    assert local.runtime_data.stats_client is None
    assert state(hass, "sensor", local, prefix).state == "exited"


async def test_rejected_key_triggers_reauth(hass, server):
    """A refused key opens Home Assistant's reauthentication flow."""
    server.projects = {"default": {}}
    entry = (await add_machine(hass, server, "NAS"))["result"]
    server.key = "rotated"
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler("dococd_assistant")
    reauth = next(flow for flow in flows if flow["context"]["source"] == "reauth")
    result = await hass.config_entries.flow.async_configure(
        reauth["flow_id"], {"api_key": "rotated"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", entry, "connection").state == "on"


async def test_two_doco_cd_addresses(hass, server):
    """Two independent Doco-CD servers can both use the default context."""
    server.projects = {"default": {"photos": [container("healthy")]}}
    second = DocoServer(
        key="different", projects={"default": {"photos": [container("starting")]}}
    )
    app = web.Application()
    app.router.add_get("/proxy/v1/api/{path:.*}", second.get, allow_head=False)
    async with TestServer(app) as second_server:
        second.url = str(second_server.make_url("/proxy"))
        first_entry = (await add_machine(hass, server, "NAS"))["result"]
        second_entry = (await add_machine(hass, second, "Mini PC", key=second.key))[
            "result"
        ]
        await hass.async_block_till_done()
        suffix = "photos:container:photos-web-1"
        assert state(hass, "sensor", first_entry, suffix).state == "healthy"
        assert state(hass, "sensor", second_entry, suffix).state == "starting"


async def test_health_during_history_outage(hass, server):
    """Docker health remains current even when run history fails."""
    server.projects = {"default": {"photos": [container("healthy")]}}
    entry = (await add_machine(hass, server, "NAS"))["result"]
    await hass.async_block_till_done()
    assert state(hass, "sensor", entry, "unhealthy_count").state == "0"
    server.runs_down = True
    server.projects["default"]["photos"] = [container("unhealthy")]
    await entry.runtime_data.async_refresh()
    count = state(hass, "sensor", entry, "unhealthy_count")
    assert count.state == "1"
    assert count.attributes["containers"] == ["photos-web-1"]
    assert (
        state(hass, "sensor", entry, "photos:container:photos-web-1").state
        == "unhealthy"
    )
    assert state(hass, "sensor", entry, "deployment").state == "unavailable"
    assert state(hass, "sensor", entry, "photos:deployment").state == "unavailable"
    server.runs_down = False
    server.projects["default"]["photos"] = [container()]
    await entry.runtime_data.async_refresh()
    assert state(hass, "sensor", entry, "unhealthy_count").state == "0"
    assert (
        state(hass, "sensor", entry, "photos:container:photos-web-1").state == "running"
    )
    assert state(hass, "sensor", entry, "deployment").state == "no_runs"


async def test_last_deployed_uses_container_labels(hass, server):
    """Show the newest valid deployment time even when run history is unavailable."""
    server.projects = {"default": {"photos": [container()]}}
    entry = (await add_machine(hass, server, "NAS"))["result"]
    await hass.async_block_till_done()
    suffix = "photos:last_deployed"
    assert state(hass, "sensor", entry, suffix).state == "unknown"

    server.runs_down = True
    for index, timestamp in enumerate(
        (
            "2026-12-27T11:00:00Z",
            "2026-12-27T12:30:00+02:00",
            "2026-12-28T12:00:00",
            "invalid",
            "2026-12-28T12:00:00Z",
        ),
        start=2,
    ):
        item = container(state="exited")
        item["Name"] = f"photos-web-{index}"
        item["Labels"]["cd.doco.deployment.timestamp"] = timestamp
        if index == 6:
            item["Labels"]["com.docker.compose.oneoff"] = "True"
        server.projects["default"]["photos"].append(item)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    deployed = state(hass, "sensor", entry, suffix)
    assert deployed.attributes["device_class"] == "timestamp"
    assert deployed.attributes["friendly_name"] == "photos Last deployed"
    assert deployed.state == "2026-12-27T11:00:00+00:00"


async def test_saved_address_and_webhook(hass, server):
    """A saved server can connect another context without exposing its key."""
    server.projects = {"default": {}, "nas": {}}
    server.url += "v1/webhook"
    first = (await add_machine(hass, server, "Fleet"))["result"]
    assert first.data["url"].endswith("/proxy")
    flow = hass.config_entries.flow
    form = await flow.async_init("dococd_assistant", context={"source": "user"})
    assert "context" not in form["data_schema"].schema
    server.runs = [run("succeeded", "nas", "a"), run("failed", "nas", "b")]
    machines = await flow.async_configure(form["flow_id"], {"url": first.data["url"]})
    assert machines["step_id"] == "machine"
    options = machines["data_schema"].schema["machine"].config["options"]
    assert [option["value"] for option in options] == ["nas", "/manual"]
    preview = await flow.async_configure(form["flow_id"], {"machine": "nas"})
    assert preview["step_id"] == "confirm"
    entry = (await flow.async_configure(form["flow_id"], {}))["result"]
    assert entry.title == "nas"
    assert entry.state is ConfigEntryState.LOADED


def test_setup_address():
    from custom_components.dococd_assistant.config_flow import setup_address

    assert str(setup_address("192.168.1.50")) == "http://192.168.1.50:8080"
    assert str(setup_address("nas.local:8090")) == "http://nas.local:8090"
    assert (
        str(setup_address("https://cd.example.com/v1/health"))
        == "https://cd.example.com"
    )
    with pytest.raises(ValueError):
        setup_address("https://user:secret@host")


async def test_empty_history_and_offline_machine(hass, server):
    server.projects = {"default": {}, "studio": {}}
    server.runs = [run("succeeded", "old", "last")]
    flow = hass.config_entries.flow
    form = await flow.async_init("dococd_assistant", context={"source": "user"})
    machines = await flow.async_configure(
        form["flow_id"], {"url": server.url, "api_key": server.key}
    )
    assert machines["step_id"] == "machine"
    retry = await flow.async_configure(form["flow_id"], {"machine": "old"})
    assert retry["errors"] == {"base": "unknown_context"}
    manual = await flow.async_configure(form["flow_id"], {"machine": "/manual"})
    assert manual["step_id"] == "other_machine"
    preview = await flow.async_configure(form["flow_id"], {"machine": "studio"})
    assert preview["step_id"] == "confirm"


async def test_address_change_requires_key(hass, server):
    server.projects = {"default": {}}
    entry = (await add_machine(hass, server, "NAS"))["result"]
    flow = hass.config_entries.flow
    form = await flow.async_init(
        "dococd_assistant",
        context={"source": "reconfigure", "entry_id": entry.entry_id},
    )
    result = await flow.async_configure(
        form["flow_id"], {"name": "NAS", "url": "nas.local:8080"}
    )
    assert result["errors"] == {"api_key": "new_address_key"}
