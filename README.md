# Docker Wake-on-Request Reverse Proxy

A lightweight reverse proxy for Docker containers that starts containers **on-demand** when a request arrives and **stops them after an idle timeout** to save resources.

Designed to work with **Cloudflare Tunnel (cloudflared)** — your containers only run when someone is actually accessing them through the tunnel.

## Problem

You have Docker containers that are rarely used (dashboards, tools, dev environments). Running them 24/7 wastes memory and CPU. Manually starting/stopping them is tedious. You want:

- Containers to **sleep when idle**
- Containers to **wake automatically** when accessed
- **Zero manual management**
- Works seamlessly behind **Cloudflare Tunnel**

## How It Works

```
Browser → Cloudflare Tunnel → proxy daemon (localhost:PORT) → Docker container
```

1. A request hits the proxy on a mapped port
2. If the container is **sleeping** → proxy starts it and responds with `503 Retry-After`
3. Client retries → container is now running → proxy forwards the request
4. After an **idle timeout** (configurable per service) with no requests → proxy stops the container

## Requirements

- **Python 3.10+**
- **Docker** (with Docker Desktop running)
- **pip** (comes with Python)

## Setup

### 1. Install dependencies

```
pip install -r requirements.txt
```

Or double-click `initial_setup.bat` (Windows) which also verifies Python and Docker are installed.

### 2. Add the proxy to your PATH (optional but convenient)

Run `add_to_path.bat`, then restart your terminal. You can then use `proxy` from any directory.

### 3. Add a service

```
proxy add
```

Follow the interactive prompts:

1. **Container name/ID** — the container to manage (can be stopped — the proxy will start it)
2. **Listen port** — the port the proxy listens on (e.g. `15000`)
3. **Target port** — the host-side port your container binds to (from `docker run -p HOST:CONTAINER`)

### 4. Start the daemon

```
proxy start
```

Opens a new terminal window with the daemon. Each service gets its own port.

### 5. Check status

```
proxy status
```

Shows container state, idle time, and timeout for each service.

### 6. Configure Cloudflare Tunnel

In your `cloudflared` config or Cloudflare Zero Trust dashboard, add a tunnel entry:

```
http://host.docker.internal:LISTEN_PORT
```

Replace `LISTEN_PORT` with the listen port you chose in step 3. Use `host.docker.internal` when cloudflared runs inside Docker on the same host.

## CLI Commands

| Command | Description |
|---|---|
| `proxy start` | Start the daemon in a new window |
| `proxy stop` | Stop the running daemon |
| `proxy status` | Show live container states |
| `proxy list` | List services from config.json |
| `proxy add` | Add a service (interactive) |
| `proxy remove <container_id>` | Remove a service |
| `proxy edit <container_id>` | Edit an existing service |
| `proxy set scan-every <seconds>` | Set how often the daemon checks for idle containers (default: 600) |

## Config

Settings are stored in `config.json` next to `proxy.py`:

- **`check_interval`** — how often (seconds) the daemon checks for idle containers
- **`retry_after`** — default Retry-After value when waking a container
- **`services`** — list of proxy mappings, each with:
  - `container_id` — Docker container name or ID
  - `listen_port` — local port the proxy listens on
  - `target_port` — host-side port of the container
  - `idle_timeout` — seconds of inactivity before stopping (default: 600)
  - `retry_after` — seconds to tell client to wait (default: 5)
  - `startup_timeout` — max seconds to wait for container to start (default: 30)

## How Container Lifecycle Works

1. **First request** → container is sleeping → daemon starts it, returns `503` with `Retry-After: 5`
2. **Retry after 5s** → container is running → request is forwarded to the container
3. **Idle for N seconds** → daemon stops the container
4. **Next request** → back to step 1

The daemon checks every `check_interval` seconds for containers that have exceeded their `idle_timeout`. Containers currently being started are tracked so only one start happens at a time.

## Project Structure

```
├── proxy.py              # CLI entry point
├── config.json           # Service configuration
├── .proxy.pid            # PID file (auto-generated)
├── proxy.bat             # Windows wrapper script
├── requirements.txt      # Python dependencies
├── initial_setup.bat     # One-time setup script
└── utils/
    ├── cli.py            # CLI commands
    ├── config.py         # Config loading
    ├── daemon.py         # Daemon main loop
    ├── docker.py         # Docker helpers
    └── proxy.py          # HTTP proxy handler
```
