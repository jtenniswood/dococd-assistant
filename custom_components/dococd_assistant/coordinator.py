"""Poll Doco-CD independently for each configured machine."""

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from yarl import URL

from .api import DocoAuthError, DocoClient, DocoError, Snapshot
from .const import CONF_CONTEXT, CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL, DOMAIN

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
        self.client = DocoClient(
            async_get_clientsession(hass),
            URL(entry.data[CONF_URL]),
            entry.data[CONF_API_KEY],
            entry.data[CONF_CONTEXT],
        )

    async def _async_update_data(self) -> Snapshot:
        try:
            return await self.client.async_fetch(require_runs=False)
        except DocoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DocoError as err:
            raise UpdateFailed(str(err)) from err
