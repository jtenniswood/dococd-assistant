"""Constants for Doco-CD monitoring."""

DOMAIN = "dococd_assistant"
CONF_CONTEXT = "context"
DEFAULT_CONTEXT = "default"
POLL_INTERVAL = 30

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
