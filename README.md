[![Doco-CD](custom_components/dococd_assistant/brand/icon.png)](https://doco.cd/latest/)

# dococd-assistant for Home Assistant

Monitor Docker Compose containers and Doco-CD deployments from Home Assistant.
Add a connection for every machine or Docker context you want to monitor.
The integration uses the Doco-CD REST API and refreshes every 30 seconds.

<!-- ha-marketplace:exclude-start -->
## Install dococd-assistant

[![Open dococd-assistant in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jtenniswood&repository=dococd-assistant&category=integration)

On Home Assistant 2026.11 or later, open the button above, confirm the repository,
choose **Install**, then restart Home Assistant. Connect GitHub if prompted.

You can also go to **Settings → Marketplace → Add from link** and paste
`https://github.com/jtenniswood/dococd-assistant`.
<!-- ha-marketplace:exclude-end -->

## Prepare Doco-CD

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

## Connect a machine

[![Set up dococd-assistant in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=dococd_assistant)

1. Use the setup button after restarting, or open **Settings → Devices & services → Add integration → dococd-assistant**.
2. Give the machine a name, such as **NAS**. Enter the base URL, such as
   `https://doco.example.com`, and your API key.
3. Leave **Docker context** blank for the default machine. If one server manages
   multiple machines, enter the context name for the machine you want to add.
4. Review the container count and status preview, then submit. An empty list
   is fine for a new host. New Compose containers appear automatically.
5. Repeat for each additional machine.

## What you can monitor

| Entity | What it shows |
| --- | --- |
| **Connection** | Whether Home Assistant could read the Compose inventory on the last poll. |
| **Unhealthy containers** | Number of containers that Docker explicitly reports as unhealthy on this machine. Open the sensor to see their names. Stopped containers and containers without a health check are excluded. |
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

If deployment history becomes unavailable, container health continues to refresh.

To get alerts, add a Home Assistant automation for **Container status** changing
to **Unhealthy** or **Exited**, or **Latest Doco-CD run** changing to **Failed**.

## Troubleshooting

- If the connection fails, check that Home Assistant can reach the Doco-CD
  address and HTTP port. Use the base address without `/v1/api` appended.
- If the key is rejected, check that Doco-CD has loaded it and that it has both
  permissions listed above. Use **Reconfigure** on the integration entry to
  change its address or replace the key.
- **Running** means Docker reports a running container. Configure a Docker
  health check for that container to get application-level health.

## License

dococd-assistant is licensed under the [Apache License 2.0](LICENSE).


## Artwork

The [Doco-CD icon](https://doco.cd/latest/images/doco-cd_containers.svg) comes from
[Kim Oliver Drechsel’s Doco-CD project](https://github.com/kimdre/doco-cd).
It was rendered as square PNGs for Home Assistant under the
[Apache License 2.0](custom_components/dococd_assistant/ARTWORK-LICENSE.txt).
