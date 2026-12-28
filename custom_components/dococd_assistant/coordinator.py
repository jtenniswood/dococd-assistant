"""Poll Doco-CD independently for each configured machine."""

import logging
from dataclasses import replace
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from yarl import URL

from .api import DocoAuthError, DocoClient, DocoError, Snapshot
from .cadvisor import CAdvisorClient, CAdvisorError
from .const import (
    CONF_CADVISOR_URL,
    CONF_CONTEXT,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

type DocoEntry = ConfigEntry[DocoCoordinator]


class DocoCoordinator(DataUpdateCoordinator[Snapshot]):
    """Provide a snapshot for one Doco-CD endpoint and Docker context."""

    device_id: str

    def __init__(self, hass: HomeAssistant, entry: DocoEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
            ),
            always_update=False,
        )
        session = async_get_clientsession(hass)
        self.client = DocoClient(
            session,
            URL(entry.data[CONF_URL]),
            entry.data[CONF_API_KEY],
            entry.data[CONF_CONTEXT],
        )
        stats_url = entry.options.get(CONF_CADVISOR_URL)
        self.stats_client = (
            CAdvisorClient(session, URL(stats_url)) if stats_url else None
        )

    async def _async_update_data(self) -> Snapshot:
        try:
            snapshot = await self.client.async_fetch(require_runs=False)
        except DocoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DocoError as err:
            raise UpdateFailed(str(err)) from err

        if self.stats_client is None:
            return snapshot
        try:
            metrics = await self.stats_client.async_fetch()
        except CAdvisorError as err:
            _LOGGER.debug("Container resource readings unavailable: %s", err)
            return snapshot
        return replace(snapshot, container_metrics=metrics)
