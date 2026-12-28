"""Set up Doco-CD connections from the Home Assistant UI."""

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from yarl import URL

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
from .cadvisor import CAdvisorClient, CAdvisorError
from .const import (
    CONF_CADVISOR_URL,
    CONF_CONTEXT,
    CONF_POLL_INTERVAL,
    DEFAULT_CONTEXT,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
)

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def setup_address(value: str) -> URL:
    """Accept the suggested Docker mapping, an explicit address or a Doco-CD link."""
    address = value.strip()
    if not address or any(char.isspace() for char in address):
        raise ValueError("Invalid server address")
    if "://" not in address:
        address = "http://" + address
        url = normalize_url(address)
        if url.explicit_port is None:
            address = str(url.with_port(8080))
    url = normalize_url(address)
    for suffix in ("/v1/webhook", "/v1/health", "/v1/api"):
        if url.raw_path.endswith(suffix):
            return url.with_path(url.raw_path.removesuffix(suffix), encoded=True)
    return url


class DocoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one connection per Doco-CD URL and Docker context."""

    _pending: dict[str, str]
    _snapshot: Snapshot
    _machines: list[str]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> DocoOptionsFlow:
        """Open the monitoring settings for this machine."""
        return DocoOptionsFlow()

    async def async_step_confirm(self, user_input=None) -> ConfigFlowResult:
        """Preview the inventory before enabling automatic discovery."""
        if user_input is not None:
            self._abort_if_unique_id_configured()
            name = user_input.get(CONF_NAME, "").strip() or self._pending[CONF_NAME]
            return self.async_create_entry(
                title=name, data={**self._pending, CONF_NAME: name}
            )

        projects = self._snapshot.projects
        rows = [
            f"- `{project}` / `{name}` — {container.state}"
            for project, containers in projects.items()
            for name, container in sorted(containers.items())
        ]
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_NAME, default=self._pending[CONF_NAME]
                    ): TextSelector()
                }
            ),
            description_placeholders={
                "summary": str(len(rows)),
                "preview": "\n".join(rows),
                "poll_interval": str(DEFAULT_POLL_INTERVAL),
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a machine."""
        saved = {entry.data[CONF_URL]: entry for entry in self._async_current_entries()}
        errors = {}
        suggested = user_input or {}
        if user_input is not None:
            try:
                url = setup_address(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                key = user_input.get(CONF_API_KEY, "").strip()
                previous = saved.get(str(url))
                if previous and not key:
                    key = previous.data[CONF_API_KEY]
                data = {CONF_URL: str(url), CONF_API_KEY: key}
                if not key:
                    errors[CONF_API_KEY] = "key_required"
                else:
                    errors = await self._async_validate(data)
                if not errors:
                    self._pending = data
                    return await self.async_step_machine()

        address = TextSelector()
        if saved:
            address = SelectSelector(
                SelectSelectorConfig(
                    options=sorted(saved),
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_URL): address,
                vol.Optional(CONF_API_KEY): _PASSWORD,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {CONF_URL: suggested[CONF_URL]} if CONF_URL in suggested else {},
            ),
            errors=errors,
            description_placeholders={
                "setup_url": "https://github.com/jtenniswood/dococd-assistant#prepare-doco-cd"
            },
        )

    async def async_step_machine(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """List the main host and recent deployment targets for this server."""
        if user_input is not None:
            if user_input["machine"] == "/manual":
                return await self.async_step_other_machine()
            return await self._async_preview_machine(user_input["machine"])

        host = URL(self._pending[CONF_URL]).host
        configured = {
            entry.data[CONF_CONTEXT]
            for entry in self._async_current_entries()
            if entry.data[CONF_URL] == self._pending[CONF_URL]
        }
        options = [
            {
                "value": name,
                "label": f"Main machine ({host})" if name == DEFAULT_CONTEXT else name,
            }
            for name in self._machines
            if name not in configured
        ]
        options.append({"value": "/manual", "label": "My machine is missing"})
        return self.async_show_form(
            step_id="machine",
            data_schema=vol.Schema(
                {
                    vol.Required("machine"): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_other_machine(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow a named machine that is absent from the server's retained history."""
        if user_input is not None:
            name = user_input["machine"].strip()
            if name:
                return await self._async_preview_machine(name)
        return self.async_show_form(
            step_id="other_machine",
            data_schema=vol.Schema({vol.Required("machine"): TextSelector()}),
            errors={"machine": "name_required"} if user_input is not None else {},
        )

    async def _async_preview_machine(self, context: str) -> ConfigFlowResult:
        url = self._pending[CONF_URL]
        await self.async_set_unique_id(f"{url} {context}")
        self._abort_if_unique_id_configured()
        data = {
            **self._pending,
            CONF_CONTEXT: context,
            CONF_NAME: URL(url).host if context == DEFAULT_CONTEXT else context,
        }
        errors = await self._async_validate(data)
        if errors:
            if CONF_API_KEY in errors:
                form = await self.async_step_user()
                form["errors"] = errors
                return form
            form = await self.async_step_machine()
            form["errors"] = errors
            return form
        self._pending = data
        return await self.async_step_confirm()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change a machine's name, address or key."""
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            data = {
                **entry.data,
                CONF_NAME: user_input[CONF_NAME].strip(),
                CONF_URL: user_input[CONF_URL].strip(),
                CONF_API_KEY: user_input.get(CONF_API_KEY, "").strip()
                or entry.data[CONF_API_KEY],
            }
            try:
                data[CONF_URL] = str(setup_address(data[CONF_URL]))
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            if not data[CONF_NAME]:
                errors[CONF_NAME] = "name_required"
            if (
                not errors
                and data[CONF_URL] != entry.data[CONF_URL]
                and not user_input.get(CONF_API_KEY, "").strip()
            ):
                errors[CONF_API_KEY] = "new_address_key"
            if not errors:
                errors = await self._async_validate(data)
            if not errors:
                unique_id = f"{data[CONF_URL]} {data[CONF_CONTEXT]}"
                await self.async_set_unique_id(unique_id)
                if any(
                    other.entry_id != entry.entry_id and other.unique_id == unique_id
                    for other in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, title=data[CONF_NAME], data=data
                )
        suggested = user_input or entry.data
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_NAME, default=suggested[CONF_NAME]
                    ): TextSelector(),
                    vol.Required(CONF_URL, default=suggested[CONF_URL]): TextSelector(),
                    vol.Optional(CONF_API_KEY): _PASSWORD,
                }
            ),
            errors=errors,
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

    async def _async_validate(self, data: dict[str, Any]) -> dict[str, str]:
        try:
            url = normalize_url(data[CONF_URL])
        except ValueError:
            return {CONF_URL: "invalid_url"}
        key = data[CONF_API_KEY]
        if not key or any(not 32 <= ord(char) <= 126 for char in key):
            return {CONF_API_KEY: "invalid_auth"}

        client = DocoClient(
            async_get_clientsession(self.hass),
            url,
            key,
            data.get(CONF_CONTEXT, DEFAULT_CONTEXT),
        )
        try:
            if CONF_CONTEXT in data:
                self._snapshot = await client.async_fetch()
            else:
                self._machines = await client.async_discover_machines()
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


class DocoOptionsFlow(OptionsFlowWithReload):
    """Configure how often Home Assistant checks this machine."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the check interval and optional cAdvisor address."""
        errors = {}
        if user_input is not None:
            options = {**user_input}
            address = options.pop(CONF_CADVISOR_URL, "").strip()
            if address:
                try:
                    url = normalize_url(address)
                except ValueError:
                    errors[CONF_CADVISOR_URL] = "invalid_stats_url"
                else:
                    client = CAdvisorClient(async_get_clientsession(self.hass), url)
                    try:
                        await client.async_fetch()
                    except CAdvisorError:
                        errors[CONF_CADVISOR_URL] = "stats_unreachable"
                    else:
                        options[CONF_CADVISOR_URL] = str(url)
            if not errors:
                return self.async_create_entry(data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(
                            CONF_POLL_INTERVAL,
                            default=self.config_entry.options.get(
                                CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
                            ),
                        ): vol.All(int, vol.Range(min=1)),
                        vol.Optional(CONF_CADVISOR_URL): TextSelector(),
                    }
                ),
                user_input if user_input is not None else self.config_entry.options,
            ),
            errors=errors,
        )
