[![Doco-CD](custom_components/dococd_assistant/brand/icon.png)](https://doco.cd/latest/)

# Doco-CD for Home Assistant

Monitor Docker Compose containers and Doco-CD deployments from Home Assistant.
Choose the machines you want to monitor from each Doco-CD server.
The integration uses the Doco-CD REST API and checks each machine every 60 seconds by default.

## What you need

- **Home Assistant 2026.11 or later** for installation through Marketplace.
- **Doco-CD managing Docker Compose containers.** The setup below uses the API available in Doco-CD 0.143.0 and later.
- **A server address** that Home Assistant can reach. For example, a local IP address like `192.168.1.50` with port `8080` published, or an existing HTTPS address.
- **A Doco-CD API key** with permission to inspect projects and read deployment history. One key can cover several machines managed by the same Doco-CD server.

You can skip straight to [connecting a machine](#connect-a-machine) after installation if you already have the address and key. Health and deployment monitoring use the Doco-CD HTTP API. Port 9120 can stay closed.

For **Healthy** or **Unhealthy** readings, each container needs a Docker health check. Without one, you still get its status, such as **Running** or **Exited**.

<!-- ha-marketplace:exclude-start -->
## Install Doco-CD

[![Open Doco-CD in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jtenniswood&repository=dococd-assistant&category=integration)

On Home Assistant 2026.11 or later, open the button above, confirm the repository,
choose **Install**, then restart Home Assistant. Connect GitHub if prompted.

You can also go to **Settings → Marketplace → Add from link** and paste
`https://github.com/jtenniswood/dococd-assistant`.
<!-- ha-marketplace:exclude-end -->

## Prepare Doco-CD

### 1. Find your server address

If you already use a Doco-CD webhook, try its address without the ending
`/v1/webhook`. For example, `https://cd.example.com/v1/webhook` becomes
`https://cd.example.com`. Your reverse proxy must also allow the API paths.

Otherwise, run this on the Docker machine hosting Doco-CD.

```sh
docker ps --filter name=doco
```

Look under **PORTS**. These examples assume the machine's local IP is `192.168.1.50`.

| What Docker shows | What to do |
| --- | --- |
| `80/tcp, 9120/tcp` | Docker has no published port. If you have no reverse proxy or shared Docker network, add the port mapping below. |
| `0.0.0.0:8080->80/tcp` | Enter `192.168.1.50:8080`. |
| `0.0.0.0:8090->80/tcp` | Enter `192.168.1.50:8090`. The number before the arrow is the one to use. |

### 2. Enable access once per Doco-CD server

If you need a port or key, edit the **existing Doco-CD service** in your Docker
Compose file. Add only the settings you need. Keep any existing ports, environment
variables and keys. If you use `API_KEYS_FILE`, add the key to that file instead of
setting `API_KEYS`.

This example binds port 8080 to the Docker machine's local address. Replace
`192.168.1.50` with **your Docker machine's LAN IP**. Use a trusted private
network or HTTPS and keep the API off the public internet.

```yaml
ports:
  - "192.168.1.50:8080:80"
environment:
  API_KEYS: |
    - key: "${DOCO_HA_KEY:?Set DOCO_HA_KEY in .env}"
      permissions:
        - projects:inspect
        - runs:read
```

Generate a long random key with a password manager or run `openssl rand -hex 32`.
Save it in the `.env` file beside your Compose file as `DOCO_HA_KEY=your-generated-key`.
Keep that file out of Git. You will paste the same key into Home Assistant.

Apply the change by recreating the Doco-CD container. For a local Compose
installation, run `docker compose up -d` in the directory containing the Compose file.

### 3. Check the connection

Open `http://192.168.1.50:8080/v1/health` using your own address. A response
containing `"details": "healthy"` means the server is responding. Home Assistant
will check the key and permissions during setup.

[Doco-CD API setup and permissions](https://doco.cd/latest/Endpoints/REST-API/)

## Connect a machine

[![Set up Doco-CD in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=dococd_assistant)

1. Use the setup button after restarting, or open **Settings → Devices & services → Add integration → Doco-CD**.
2. Enter your server address and API key. A plain IP address uses HTTP on port 8080.
   You can also paste a full HTTPS address or a webhook URL ending in `/v1/webhook`.
3. Choose a machine from the list. Home Assistant checks that Doco-CD can
   reach it and shows its containers.
4. Check the preview, edit the suggested name if you like, then submit.

To change how often a machine is checked, open **Settings → Devices & services → Doco-CD**,
select **Configure** for that machine, and set **Check interval (seconds)**.

**Adding another machine?** Start setup again. Select the saved server and leave
the API key blank to reuse it. Machines already added are hidden. For a separate
Doco-CD server, enter its own address and key.

**Missing a machine?** Doco-CD has no API to list every connected machine.
Home Assistant shows the main host and machines mentioned in up to 200 recent
runs. A machine can disappear from the list after a Doco-CD restart or when
its deployment history expires. Try again after its next deployment or choose
**My machine is missing** and enter its name from Doco-CD.

## What you can monitor

| Entity | What it shows |
| --- | --- |
| **Connection** | Whether Home Assistant could read the Compose inventory on the last poll. |
| **Unhealthy containers** | Number of containers that Docker explicitly reports as unhealthy on this machine. Open the sensor to see their names. Stopped containers and containers without a health check are excluded. |
| **Latest Doco-CD run** | The most recent webhook or polling run across the Doco-CD server. Entries sharing a Doco-CD URL see the same server-wide run here. |
| **Latest deployment run** | The most recent run which targeted this Compose project in this Docker context. A run can cover multiple deployments, so its result is for the whole run. |
| **Last deployed** | The newest Doco-CD deployment timestamp on the project's containers. On an Entities dashboard card, set the time format to **Relative** to display a value like **3 hours ago**. |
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

If deployment history becomes unavailable, container health and **Last deployed**
continue to refresh. **Last deployed** shows **Unknown** until a container in
the project has a valid Doco-CD deployment timestamp.

To get alerts, add a Home Assistant automation for **Container status** changing
to **Unhealthy** or **Exited**, or **Latest Doco-CD run** changing to **Failed**.

## Add container resource sensors

### 1. Start cAdvisor on each Docker machine

Run one cAdvisor container on every Linux Docker host whose containers you want to
monitor. If cAdvisor is already running on a host, use its existing address.

On each host, create a `cadvisor` directory and save the following as `compose.yaml`
inside it. Replace `192.168.1.50` with that host's LAN IP. The example publishes
cAdvisor on port 8091 so it can run alongside Doco-CD on port 8080. If port 8091
is already taken, change the middle number in the port mapping.

```yaml
services:
  cadvisor:
    image: ghcr.io/google/cadvisor:v0.62.0
    restart: unless-stopped
    privileged: true
    cgroup: host
    devices:
      - /dev/kmsg:/dev/kmsg
    volumes:
      - /:/rootfs:ro
      - /var/run:/var/run:ro
      - /sys:/sys:ro
      - /var/lib/docker:/var/lib/docker:ro
      - /dev/disk:/dev/disk:ro
    ports:
      - "192.168.1.50:8091:8080"
```

This example uses the standard Linux Docker paths and gives cAdvisor access to
host statistics. The web interface and stats API are open to clients that can
reach the port. Keep it on your private network, allow access from Home Assistant,
and avoid forwarding it through your router. For hosts with a different Docker
layout or device paths, see the [cAdvisor running instructions](https://github.com/google/cadvisor/blob/master/docs/running.md).

Run these commands from the directory containing `compose.yaml`.

```sh
docker compose up -d
docker compose ps
```

Open `http://192.168.1.50:8091` in a browser on your private network. To check the
same stats API Home Assistant uses, run this with your host's IP and port.

```sh
curl --fail --silent --show-error 'http://192.168.1.50:8091/api/v2.0/stats?type=docker&recursive=true&count=2'
```

Look for a JSON response with Docker container IDs. If cAdvisor fails to start or
shows no Docker containers, check `docker compose logs --tail=50 cadvisor` on that host.

### 2. Connect each cAdvisor host in Home Assistant

Go to **Settings → Devices & services → Doco-CD** and open **Configure** for that
machine. Set **cAdvisor address** to its base URL, for example
`http://192.168.1.50:8091`, and save. Repeat for each machine, using its own cAdvisor
address even when several machines share one Doco-CD server. If Home Assistant
cannot save the address, check that it can reach the host and port.

Resource sensors appear under the same Compose project devices as container
status. They use the machine's check interval. CPU uses 100% for one fully
used core, and memory shows the working set. Network and disk sensors show
cumulative transferred bytes since the container started. Readings are
unavailable when a container is stopped or cAdvisor cannot report that metric.
Container health and deployment monitoring continue during cAdvisor outages.

## Troubleshooting

- If the connection fails, check that Home Assistant can reach the Doco-CD
  address and HTTP port. Use the address from step 1 above.
- If the key is rejected, check that Doco-CD has loaded it and that it has both
  permissions listed above. Use **Reconfigure** on the integration entry to
  change its address or replace the key.
- **Running** means Docker reports a running container. Configure a Docker
  health check for that container to get application-level health.

## License

This Home Assistant integration is licensed under the [Apache License 2.0](LICENSE).


## Artwork

The [Doco-CD icon](https://doco.cd/latest/images/doco-cd_containers.svg) comes from
[Kim Oliver Drechsel’s Doco-CD project](https://github.com/kimdre/doco-cd).
It was rendered as square PNGs for Home Assistant under the
[Apache License 2.0](custom_components/dococd_assistant/ARTWORK-LICENSE.txt).
