"""Set up Doco-CD connections from the Home Assistant UI."""

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    DocoAuthError,
    DocoClient,
    DocoContextError,
    DocoError,
    DocoPermissionError,
    DocoResponseError,
    Snapshot,
    normalize_url,
)
from .const import CONF_CONTEXT, DEFAULT_CONTEXT, DOMAIN

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class DocoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one connection per Doco-CD URL and Docker context."""

    _pending: dict[str, str]
    _snapshot: Snapshot

    async def async_step_confirm(self, user_input=None) -> ConfigFlowResult:
        """Preview the inventory before enabling automatic discovery."""
        if user_input is not None:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._pending[CONF_NAME], data=self._pending
            )

        projects = self._snapshot.projects
        rows = [
            f"- `{project}` / `{name}` — {container.state}"
            for project, containers in projects.items()
            for name, container in sorted(containers.items())
        ]
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "summary": str(len(rows)),
                "preview": "\n".join(rows[:20]),
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a machine."""
        return await self._async_connection_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change a machine's name, address or key."""
        return await self._async_connection_form(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Start key replacement."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate the replacement key before saving."""
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            data = {**entry.data, CONF_API_KEY: user_input[CONF_API_KEY].strip()}
            errors = await self._async_validate(data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): _PASSWORD}),
            errors=errors,
        )

    async def _async_connection_form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        existing = dict(entry.data) if entry else {}
        errors = {}
        if user_input is not None:
            data = {
                CONF_NAME: user_input[CONF_NAME].strip(),
                CONF_URL: user_input[CONF_URL].strip(),
                CONF_CONTEXT: (
                    existing.get(CONF_CONTEXT)
                    or user_input.get(CONF_CONTEXT, "").strip()
                    or DEFAULT_CONTEXT
                ),
                CONF_API_KEY: (
                    user_input.get(CONF_API_KEY, "").strip()
                    or existing.get(CONF_API_KEY, "")
                ),
            }
            if not data[CONF_NAME]:
                errors[CONF_NAME] = "name_required"
            else:
                errors = await self._async_validate(data)
            if not errors:
                unique_id = f"{data[CONF_URL]} {data[CONF_CONTEXT]}"
                await self.async_set_unique_id(unique_id)
                if entry is None:
                    self._abort_if_unique_id_configured()
                    self._pending = data
                    return await self.async_step_confirm()
                if any(
                    other.entry_id != entry.entry_id and other.unique_id == unique_id
                    for other in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, title=data[CONF_NAME], data=data
                )

        suggested = {**existing, **(user_input or {})}
        schema = {
            vol.Required(
                CONF_NAME, default=suggested.get(CONF_NAME, "")
            ): TextSelector(),
            vol.Required(CONF_URL, default=suggested.get(CONF_URL, "")): TextSelector(),
        }
        if entry is None:
            schema[
                vol.Optional(CONF_CONTEXT, default=suggested.get(CONF_CONTEXT, ""))
            ] = TextSelector()
            schema[vol.Required(CONF_API_KEY)] = _PASSWORD
        else:
            schema[vol.Optional(CONF_API_KEY)] = _PASSWORD
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={
                "setup_url": "https://github.com/jtenniswood/dococd-assistant#prepare-doco-cd",
                "https_example": "https://doco.example.com",
                "http_example": "http://nas.local:8080",
            }
            if entry is None
            else None,
        )

    async def _async_validate(self, data: dict[str, Any]) -> dict[str, str]:
        try:
            url = normalize_url(data[CONF_URL])
        except ValueError:
            return {CONF_URL: "invalid_url"}
        key = data[CONF_API_KEY]
        if not key or any(not 32 <= ord(char) <= 126 for char in key):
            return {CONF_API_KEY: "invalid_auth"}

        client = DocoClient(
            async_get_clientsession(self.hass), url, key, data[CONF_CONTEXT]
        )
        try:
            self._snapshot = await client.async_fetch()
        except DocoAuthError:
            return {CONF_API_KEY: "invalid_auth"}
        except DocoPermissionError:
            return {CONF_API_KEY: "missing_permissions"}
        except DocoContextError:
            return {"base": "unknown_context"}
        except DocoResponseError:
            return {"base": "invalid_response"}
        except DocoError:
            return {"base": "cannot_connect"}
        data[CONF_URL] = str(url)
        return {}
