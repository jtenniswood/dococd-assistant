# Doco-CD for Home Assistant

Monitor Docker Compose containers and Doco-CD deployments from Home Assistant.
Add a connection for every machine or Docker context you want to monitor.
The integration uses the Doco-CD REST API and refreshes every 30 seconds.

## 1. Prepare Doco-CD

Use Doco-CD v0.145.1 or newer. Make its HTTP API reachable from Home Assistant.
For example, use the same private HTTPS address as your Doco-CD webhook, or
publish the Doco-CD HTTP port on your private network. Use HTTPS when sending
the key over an untrusted network.

Create an API key dedicated to Home Assistant using these permissions. Add the
entry to your existing `API_KEYS` list, or use a mounted `API_KEYS_FILE`.

```yaml
environment:
  API_KEYS: |
    - key: replace-with-your-own-secret
      permissions:
        - projects:inspect
        - runs:read
```

Keep the real key out of Git. If you change the container's environment, recreate
the Doco-CD container to apply the change. Repeat on each Doco-CD instance you
plan to connect. A single Doco-CD instance with several Docker contexts can use
one key for all of them.

[Doco-CD API setup and permissions](https://doco.cd/latest/Endpoints/REST-API/)

## 2. Install in Home Assistant

Home Assistant **2026.11.0** or newer is required for the Marketplace setup.

1. Open **Settings → Marketplace → Add from link** and enter
   `https://github.com/jtenniswood/dococd-homeassistant`. Connect your GitHub
   account if prompted.
2. Install **Doco-CD**, then restart Home Assistant.
3. Open **Settings → Devices & services → Add integration** and select **Doco-CD**.
4. Enter a recognizable machine name, the Doco-CD base URL such as
   `https://doco.example.com`, and the API key. Leave **Docker context** blank for
   the default host, or enter the exact context name configured in Doco-CD.
5. Repeat **Add integration → Doco-CD** for each additional server or context.

### Try the pull request on a test instance

Download the branch from GitHub and copy its
`custom_components/dococd` directory into `custom_components` in your test
instance's Home Assistant configuration directory. Restart that instance, then
start at step 3. The parent directory should contain
`custom_components/dococd/manifest.json`.

## What you can monitor

| Entity | What it shows |
| --- | --- |
| **Connection** | Whether the last poll could read monitoring data through Doco-CD for that connection. |
| **Latest Doco-CD run** | The most recent webhook or polling run across the Doco-CD server. Entries sharing a Doco-CD URL see the same server-wide run here. |
| **Latest deployment run** | The most recent run which targeted this Compose project in this Docker context. A run can cover multiple deployments, so its result is for the whole run. |
| **Container status** | Docker health such as **Healthy**, **Starting** or **Unhealthy**, or the lifecycle state such as **Running**, **Exited** or **Restarting**. Service, image and deployed revision appear as attributes when supplied by Doco-CD. |

Each Compose project appears as a device under its machine. The integration
discovers new projects and containers during polling. Containers created for
one-off Compose jobs are excluded when Docker marks them as one-off. The
inventory covers Compose projects visible in the selected context, including
ones created outside Doco-CD. Standalone containers and Swarm workloads are
outside this integration's monitoring scope.

Projects without a matching run show **No recent runs**. Doco-CD keeps a limited
history in memory and clears it when its service restarts. Deployments may finish
between polls, so Home Assistant can miss short-lived intermediate states.
Container entities stay available while Docker reports them, including stopped
containers. Removed containers become unavailable.

To get alerts, add a Home Assistant automation for **Container status** changing
to **Unhealthy** or **Exited**, or **Latest Doco-CD run** changing to **Failed**.

## Troubleshooting

- If the connection fails, check that Home Assistant can reach the Doco-CD
  address and HTTP port. Use the base address without `/v1/api` appended.
- If the key is rejected, check that Doco-CD has loaded it and that it has both
  permissions from step 1. Use **Reconfigure** on the integration entry to
  change its address or replace the key.
- **Running** means Docker reports a running container. Configure a Docker
  health check for that container to get application-level health.
