# Docker Wake-on-Request Reverse Proxy

A lightweight reverse proxy that runs Docker containers on-demand. When a request hits a proxied port, the corresponding container is started automatically. After a configurable idle timeout, the container is stopped to save resources.

Designed to work alongside **Cloudflare Tunnel (cloudflared)** so containers are only running when actually being accessed through the tunnel.

---

## How It Works

```
Internet → Cloudflare Tunnel → proxy daemon (localhost) → Docker container
```

1. The daemon listens on one or more local ports (e.g. `15000`, `15002`).
2. Each port is mapped to a Docker container and its target port.
3. When a request arrives and the container is **stopped**, the daemon:
   - Returns `503 Retry-After` to tell the client to retry.
   - Starts the container in the background.
   - On the client's next attempt, the request is proxied through.
4. A background **sleep watcher** tracks last-access time per container. If a container is idle beyond its timeout, it is stopped automatically.

---

## Project Structure

```
proxy.py                 Entry point — dispatches to CLI or daemon
config.json              Service definitions (ports, containers, timeouts)
proxy.bat                Windows batch file to run `proxy` from anywhere
add_to_path.bat          Adds the project folder to the user PATH
.proxy.pid               PID file written by the running daemon
.gitignore
utils/
├── __init__.py          Package marker
├── config.py            Mapping dataclass, path constants, config read/write/load
├── docker.py            Docker helpers: get_container, is_running, ensure_running, sleep_watcher
├── proxy.py             HTTP proxy logic: HOPBYHOP headers, request handler, proxy app, status app
├── cli.py               CLI commands: start, stop, status, list, add, remove, usage
└── daemon.py            Daemon orchestrator: run_daemon(), async_main()
```

### File Responsibilities

| File | Role |
|------|------|
| `proxy.py` | Entry point. Reads `sys.argv` and dispatches to `run_daemon()` (if called with `__daemon__`) or the appropriate CLI command. Performs lazy imports so heavy dependencies (aiohttp, docker SDK) are only loaded when the daemon runs. |
| `utils/config.py` | Defines the `Mapping` dataclass, project paths (`CONFIG_FILE`, `PID_FILE`, `STATUS_PORT`), and functions to read/write/load `config.json`. |
| `utils/docker.py` | Pure helper functions for Docker interaction. `get_container` / `is_running` for status checks, `ensure_running` to start a container with a startup-timeout loop, `sleep_watcher` to periodically stop idle containers. |
| `utils/proxy.py` | aiohttp-based reverse proxy. `handle_request` forwards incoming requests to the target container, filters hop-by-hop headers, and manages the wake-on-request 503 flow. `make_proxy_app` and `make_status_app` create aiohttp `web.Application` instances. |
| `utils/cli.py` | All non-daemon commands: `cmd_start`, `cmd_stop`, `cmd_status`, `cmd_list`, `cmd_add`, `cmd_remove`, `usage`. Reads/writes `config.json` and communicates with the daemon via the status endpoint. |
| `utils/daemon.py` | The `run_daemon()` function — sets up logging, creates the Docker client and shared state (`_starting`, `_starting_lock`, `last_accessed`), launches proxy servers, the status endpoint, and the sleep watcher. Runs the asyncio event loop. |

---

## Configuration (`config.json`)

```json
{
  "check_interval": 600,
  "retry_after": 5,
  "services": [
    {
      "container_id": "vaultwarden",
      "listen_port": 15000,
      "target_port": 15001,
      "idle_timeout": 300,
      "startup_timeout": 30
    }
  ]
}
```

| Field | Description |
|-------|-------------|
| `check_interval` | Seconds between idle-timeout checks (global, default 300) |
| `retry_after` | Default `Retry-After` seconds for all services (global, default 5) |
| `services` | Array of service definitions |
| `container_id` | Docker container name or ID |
| `listen_port` | Port the proxy listens on (clients connect here) |
| `target_port` | Port on `127.0.0.1` where the container is reachable (host-side port from `docker run -p`) |
| `idle_timeout` | Seconds of inactivity before the container is stopped (per-service, default 600) |
| `startup_timeout` | Max seconds to wait for the container to start (per-service, default 30) |
| `retry_after` | `Retry-After` header value sent while the container starts (per-service, defaults to global) |

---

## CLI Usage

```
proxy start                   Start daemon in a new terminal window
proxy stop                    Stop the running daemon
proxy status                  Show live container states (running/stopped, idle time)
proxy list                    List services from config.json
proxy add                     Add a service (interactive prompts)
proxy remove <container_id>   Remove a service
```

### Setup

Run `add_to_path.bat` once (as administrator) and open a new terminal. Then `proxy` is available everywhere.

---

## Daemon Internals

### Wake-on-Request Flow

1. Request arrives on `listen_port`.
2. If the mapped container is **not running**:
   - Daemon spawns a background task to start the container.
   - Returns HTTP `503` with `Retry-After: <n>`.
   - The caller (browser, curl, or Cloudflare Tunnel) retries after `n` seconds.
3. If the container **is running**:
   - Daemon forwards the request to `127.0.0.1:target_port`.
   - Records `last_accessed` timestamp.
   - Returns the upstream response.

### Idle Shutdown

A background coroutine (`sleep_watcher`) runs every `check_interval` seconds. For each service:

- If `last_accessed` is set and `now - last_accessed >= idle_timeout`, the container is stopped.

### Concurrent Start Prevention

A `_starting` set with an `asyncio.Lock` ensures the same container is not started twice simultaneously. If a start is already in progress, subsequent requests get `503` but do not trigger another start.

### Status Endpoint

The daemon exposes `http://127.0.0.1:19999/_proxy/status` returning JSON with container states, idle times, and timeouts. Used internally by `proxy status`.

---

## Dependencies

- **Python 3.10+** (for `asyncio.to_thread`)
- **Docker SDK for Python** (`docker` / `docker-py`)
- **aiohttp** (async HTTP server and client)

Install with:

```
pip install aiohttp docker
```

---

## Integration with Cloudflare Tunnel

Add a tunnel entry pointing to `http://host.docker.internal:<listen_port>` (when cloudflared runs inside Docker) or `http://localhost:<listen_port>` (when run natively). Cloudflare Tunnel will automatically retry on `503`, making the wake-on-request flow transparent to end users.
