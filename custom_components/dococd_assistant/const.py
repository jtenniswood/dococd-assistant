"""Constants for Doco-CD monitoring."""

DOMAIN = "dococd_assistant"
CONF_CADVISOR_URL = "cadvisor_url"
CONF_CONTEXT = "context"
CONF_POLL_INTERVAL = "poll_interval"
DEFAULT_CONTEXT = "default"
DEFAULT_POLL_INTERVAL = 60

CONTAINER_STATES = (
    "created",
    "dead",
    "exited",
    "healthy",
    "paused",
    "removing",
    "restarting",
    "running",
    "starting",
    "unhealthy",
)
HEALTH_STATES = ("healthy", "starting", "unhealthy")
RUN_STATES = ("accepted", "running", "succeeded", "failed", "skipped")
