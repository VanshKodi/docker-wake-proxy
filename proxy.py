#!/usr/bin/env python3
"""
Docker wake-on-request reverse proxy — daemon + CLI

Usage:
    proxy start                         start daemon in a new terminal window
    proxy stop                          stop the daemon
    proxy status                        show all services + container state
    proxy list                          list services from config.json
    proxy add                           add a service (interactive prompts)
    proxy remove <container_id>         remove a service by container_id

Daemon reads config.json from the same folder as this script.
Status endpoint runs on 127.0.0.1:19999 (internal use only).
"""

import asyncio
import time
import sys
import os
import json
import subprocess
import signal
import logging
import urllib.request
import urllib.error
from dataclasses import dataclass

# ── Resolve paths relative to this script ─────────────────────────────────────

SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "config.json")
PID_FILE    = os.path.join(SCRIPT_DIR, ".proxy.pid")
STATUS_PORT = 19999
STATUS_URL  = f"http://127.0.0.1:{STATUS_PORT}/_proxy/status"


# ══════════════════════════════════════════════════════════════════════════════
#  DAEMON
# ══════════════════════════════════════════════════════════════════════════════

def run_daemon():
    """Entry point when this process IS the daemon (launched via 'proxy start')."""
    import aiohttp
    from aiohttp import web
    import docker

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    log = logging.getLogger("proxy")

    docker_client = docker.from_env()
    _starting: set[str] = set()
    _starting_lock = asyncio.Lock()
    last_accessed: dict[str, float] = {}

    @dataclass
    class Mapping:
        listen_port: int
        target_port: int
        container_id: str
        retry_after: int = 5
        startup_timeout: int = 30
        idle_timeout: int = 600

    # ── Docker helpers ─────────────────────────────────────────────────────────

    def get_container(container_id):
        try:
            return docker_client.containers.get(container_id)
        except docker.errors.NotFound:
            log.error(f"Container '{container_id}' not found.")
            return None

    def is_running(container) -> bool:
        container.reload()
        return container.status == "running"

    async def ensure_running(mapping: Mapping) -> bool:
        container = get_container(mapping.container_id)
        if container is None:
            return False
        if is_running(container):
            return True
        async with _starting_lock:
            if mapping.container_id in _starting:
                return False
            _starting.add(mapping.container_id)
        try:
            log.info(f"Starting '{mapping.container_id}' ...")
            await asyncio.to_thread(container.start)
            for _ in range(mapping.startup_timeout):
                await asyncio.sleep(1)
                if is_running(container):
                    log.info(f"'{mapping.container_id}' is up.")
                    last_accessed[mapping.container_id] = time.monotonic()
                    return True
            log.warning(f"'{mapping.container_id}' did not start in time.")
            return False
        except Exception as e:
            log.error(f"Failed to start '{mapping.container_id}': {e}")
            return False
        finally:
            async with _starting_lock:
                _starting.discard(mapping.container_id)

    # ── Sleep watcher ──────────────────────────────────────────────────────────

    async def sleep_watcher(mappings: list, check_interval: int):
        while True:
            await asyncio.sleep(check_interval)
            now = time.monotonic()
            for m in mappings:
                last = last_accessed.get(m.container_id)
                if last is None:
                    continue
                idle_for = now - last
                if idle_for < m.idle_timeout:
                    continue
                container = get_container(m.container_id)
                if container is None or not is_running(container):
                    continue
                log.info(f"'{m.container_id}' idle {idle_for:.0f}s → stopping.")
                try:
                    await asyncio.to_thread(container.stop)
                    log.info(f"'{m.container_id}' stopped.")
                except Exception as e:
                    log.error(f"Failed to stop '{m.container_id}': {e}")

    # ── Proxy handler ──────────────────────────────────────────────────────────

    HOPBYHOP = {
        "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
        "te", "trailers", "transfer-encoding", "upgrade",
    }

    async def handle_request(request: web.Request, mapping: Mapping) -> web.Response:
        container = get_container(mapping.container_id)
        if container is None:
            return web.Response(status=503, text="Container not found.")
        if not is_running(container):
            asyncio.create_task(ensure_running(mapping))
            log.info(f"[:{mapping.listen_port}] Sleeping → waking, 503 Retry-After:{mapping.retry_after}")
            return web.Response(
                status=503,
                headers={"Retry-After": str(mapping.retry_after)},
                text=f"Container '{mapping.container_id}' is waking up. Retry in {mapping.retry_after}s.",
            )
        target_url = f"http://127.0.0.1:{mapping.target_port}{request.path_qs}"
        log.info(f"[:{mapping.listen_port}] {request.method} {request.path} → {target_url}")
        fwd_headers = {
            k: v for k, v in request.headers.items()
            if k.lower() not in HOPBYHOP and k.lower() != "host"
        }
        try:
            body = await request.read()
            async with aiohttp.ClientSession() as session:
                async with session.request(
                    method=request.method,
                    url=target_url,
                    headers=fwd_headers,
                    data=body,
                    allow_redirects=False,
                ) as upstream:
                    resp_body = await upstream.read()
                    resp_headers = {
                        k: v for k, v in upstream.headers.items()
                        if k.lower() not in HOPBYHOP
                    }
                    log.info(f"[:{mapping.listen_port}] ← {upstream.status}")
                    last_accessed[mapping.container_id] = time.monotonic()
                    return web.Response(status=upstream.status, headers=resp_headers, body=resp_body)
        except aiohttp.ClientConnectionError as e:
            log.warning(f"[:{mapping.listen_port}] Upstream error: {e}")
            return web.Response(status=502, text=f"Could not reach container: {e}")

    def make_proxy_app(mapping: Mapping) -> web.Application:
        app = web.Application()
        async def handler(request):
            return await handle_request(request, mapping)
        app.router.add_route("*", "/{path_info:.*}", handler)
        return app

    # ── Status endpoint ────────────────────────────────────────────────────────

    def make_status_app(mappings: list) -> web.Application:
        app = web.Application()
        async def status_handler(request):
            now = time.monotonic()
            services = []
            for m in mappings:
                container = get_container(m.container_id)
                if container:
                    running = is_running(container)
                else:
                    running = False
                last = last_accessed.get(m.container_id)
                idle_for = int(now - last) if last is not None else None
                services.append({
                    "container_id": m.container_id,
                    "listen_port":  m.listen_port,
                    "target_port":  m.target_port,
                    "running":      running,
                    "idle_seconds": idle_for,
                    "idle_timeout": m.idle_timeout,
                })
            return web.Response(
                content_type="application/json",
                text=json.dumps({"services": services}, indent=2),
            )
        app.router.add_get("/_proxy/status", status_handler)
        return app

    # ── Config loader ──────────────────────────────────────────────────────────

    def load_config():
        with open(CONFIG_FILE) as f:
            data = json.load(f)
        check_interval      = data.get("check_interval", 300)
        default_retry_after = data.get("retry_after", 5)
        mappings = []
        for item in data.get("services", []):
            mappings.append(Mapping(
                listen_port    = item["listen_port"],
                target_port    = item["target_port"],
                container_id   = item["container_id"],
                retry_after    = item.get("retry_after", default_retry_after),
                startup_timeout= item.get("startup_timeout", 30),
                idle_timeout   = item.get("idle_timeout", 600),
            ))
        return mappings, check_interval

    # ── Async main ─────────────────────────────────────────────────────────────

    async def async_main():
        mappings, check_interval = load_config()

        # Write PID so CLI can find us
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

        runners = []

        # One proxy server per service
        for m in mappings:
            app    = make_proxy_app(m)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "0.0.0.0", m.listen_port)
            await site.start()
            log.info(f"Proxy :{m.listen_port} → '{m.container_id}' @ 127.0.0.1:{m.target_port} (idle={m.idle_timeout}s)")
            runners.append(runner)

        # Status server
        status_runner = web.AppRunner(make_status_app(mappings))
        await status_runner.setup()
        await web.TCPSite(status_runner, "127.0.0.1", STATUS_PORT).start()
        log.info(f"Status endpoint on 127.0.0.1:{STATUS_PORT}/_proxy/status")

        # Sleep watcher
        watcher = asyncio.create_task(sleep_watcher(mappings, check_interval))
        log.info(f"Sleep watcher every {check_interval}s. Ctrl+C to stop.")

        try:
            await asyncio.Event().wait()
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            if os.path.exists(PID_FILE):
                os.remove(PID_FILE)
            watcher.cancel()
            for r in runners + [status_runner]:
                await r.cleanup()

    asyncio.run(async_main())


# ══════════════════════════════════════════════════════════════════════════════
#  CLI COMMANDS
# ══════════════════════════════════════════════════════════════════════════════

def read_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return {"check_interval": 300, "retry_after": 5, "services": []}
    with open(CONFIG_FILE) as f:
        return json.load(f)


def write_config(data: dict):
    with open(CONFIG_FILE, "w") as f:
        json.dump(data, f, indent=2)
    print(f"config.json updated.")


def cmd_start():
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            pid = f.read().strip()
        print(f"Daemon appears to be running already (PID {pid}).")
        print("Run 'proxy stop' first if you want to restart.")
        return

    script = os.path.abspath(__file__)
    # Open a new visible terminal window running the daemon
    subprocess.Popen(
        ["cmd", "/c", "start", "Proxy Daemon", "python", script, "__daemon__"],
        shell=False,
    )
    print("Daemon started in a new terminal window.")


def cmd_stop():
    if not os.path.exists(PID_FILE):
        print("No PID file found — daemon may not be running.")
        return
    with open(PID_FILE) as f:
        pid = int(f.read().strip())
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"Sent stop signal to daemon (PID {pid}).")
    except ProcessLookupError:
        print(f"Process {pid} not found — cleaning up stale PID file.")
        os.remove(PID_FILE)
    except Exception as e:
        print(f"Error stopping daemon: {e}")


def cmd_status():
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=3) as resp:
            data = json.loads(resp.read())
    except urllib.error.URLError:
        print("Daemon is not running (could not reach status endpoint).")
        return

    services = data.get("services", [])
    if not services:
        print("No services configured.")
        return

    print(f"\n{'CONTAINER':<25} {'LISTEN':>7} {'TARGET':>7} {'STATE':<10} {'IDLE':>10} {'TIMEOUT':>10}")
    print("─" * 75)
    for s in services:
        state   = "running" if s["running"] else "stopped"
        idle    = f"{s['idle_seconds']}s" if s["idle_seconds"] is not None else "never hit"
        timeout = f"{s['idle_timeout']}s"
        print(f"{s['container_id']:<25} {s['listen_port']:>7} {s['target_port']:>7} {state:<10} {idle:>10} {timeout:>10}")
    print()


def cmd_list():
    data     = read_config()
    services = data.get("services", [])
    if not services:
        print("No services in config.json.")
        return
    print(f"\n{'CONTAINER':<25} {'LISTEN':>7} {'TARGET':>7} {'IDLE TIMEOUT':>13} {'RETRY':>6}")
    print("─" * 65)
    for s in services:
        print(
            f"{s['container_id']:<25} {s['listen_port']:>7} {s['target_port']:>7} "
            f"{s.get('idle_timeout', 600):>12}s {s.get('retry_after', 5):>5}s"
        )
    print()


def cmd_add():
    print("\n" + "=" * 60)
    print("  ADD A NEW PROXY SERVICE")
    print("=" * 60)

    # ── Show running Docker containers ──────────────────────────────────────
    print("\n  Step 1 — Find your container")
    print("  ───────────────────────────")
    print("  Run this in another terminal to see your containers:\n")
    print("    docker ps --format \"table {{.Names}}\t{{.ID}}\t{{.Ports}}\"")
    print()
    try:
        result = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}\t{{.ID}}\t{{.Ports}}"],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0 and result.stdout.strip():
            lines = result.stdout.strip().splitlines()
            print(f"  {'NAME':<25} {'ID':<15} {'PORTS'}")
            print(f"  {'─'*25} {'─'*15} {'─'*40}")
            for line in lines:
                parts = line.split("\t")
                name = parts[0] if len(parts) > 0 else "?"
                cid  = parts[1][:12] if len(parts) > 1 else "?"
                ports = parts[2] if len(parts) > 2 else ""
                print(f"  {name:<25} {cid:<15} {ports}")
        else:
            print("  (no running containers found)")
    except FileNotFoundError:
        print("  (Docker not found — is Docker installed?)")
    except subprocess.TimeoutExpired:
        print("  (docker ps timed out)")

    # ── Container ID ────────────────────────────────────────────────────────
    print()
    container_id = input("  Enter container name or ID: ").strip()
    while not container_id:
        print("  Container name/ID cannot be empty.")
        container_id = input("  Enter container name or ID: ").strip()


    # ── Listen port ─────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Step 2 — Listen port")
    print("  ───────────────────")
    print("  This is the port the proxy will listen on locally.")
    print("  Clients (browser, curl) will connect here.\n")
    listen_port = input("  Listen port (e.g. 15000): ").strip()
    while not listen_port.isdigit():
        print("  Must be a number.")
        listen_port = input("  Listen port (e.g. 15000): ").strip()
    listen_port = int(listen_port)


    # ── Target port ─────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Step 3 — Target port")
    print("  ───────────────────")
    print("  This is the port on the host that your container binds to.")
    print("  It must match the host-side port in your docker run -p flag.\n")
    print("  ⚠  IMPORTANT: Make sure your container uses a STATIC port mapping.")
    print("     If you used `-P` (random port), or didn't publish ports,")
    print("     the proxy won't know which port to reach.\n")
    print("     ✅  docker run -p 15001:80 ...    (static: host 15001 → container 80)")
    print("     ❌  docker run -P ...             (random port — avoid)\n")
    target_port = input("  Target port (e.g. 15001): ").strip()
    while not target_port.isdigit():
        print("  Must be a number.")
        target_port = input("  Target port (e.g. 15001): ").strip()
    target_port = int(target_port)


    # ── Optional settings ───────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Step 4 — Optional settings (press Enter for defaults)")
    print("  ────────────────────────────────────────────────────")
    idle_timeout  = input("  Idle timeout seconds   [600]: ").strip() or "600"
    retry_after   = input("  Retry-After seconds      [5]: ").strip() or "5"
    startup_timeout = input("  Startup timeout seconds  [30]: ").strip() or "30"


    # ── Save ────────────────────────────────────────────────────────────────
    data     = read_config()
    services = data.setdefault("services", [])

    if any(s["container_id"] == container_id for s in services):
        print(f"\n  Service '{container_id}' already exists. Remove it first.")
        return

    services.append({
        "container_id":    container_id,
        "listen_port":     listen_port,
        "target_port":     target_port,
        "idle_timeout":    int(idle_timeout),
        "retry_after":     int(retry_after),
        "startup_timeout": int(startup_timeout),
    })
    write_config(data)

    print("\n" + "=" * 60)
    print(f"  ✓ Service '{container_id}' added.")
    print("=" * 60)
    print("\n  Next steps:")
    print("    1. Restart the daemon:  proxy stop  →  proxy start")
    print("    2. Add a tunnel entry in your cloudflared config / Cloudflare dashboard:")
    print(f"       http://host.docker.internal:{listen_port}")
    print("       (use host.docker.internal when cloudflared runs inside Docker)")


def cmd_remove(container_id: str):
    data     = read_config()
    services = data.get("services", [])
    before   = len(services)
    data["services"] = [s for s in services if s["container_id"] != container_id]
    if len(data["services"]) == before:
        print(f"No service with container_id '{container_id}' found.")
        return
    write_config(data)
    print(f"Removed '{container_id}'. Restart the daemon for changes to take effect.")


# ══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def usage():
    print("""
Usage:
  proxy start                   Start daemon in a new terminal window
  proxy stop                    Stop the running daemon
  proxy status                  Show live container states
  proxy list                    List services from config.json
  proxy add                     Add a service (interactive)
  proxy remove <container_id>   Remove a service
""")


if __name__ == "__main__":
    args = sys.argv[1:]

    if not args:
        usage()
        sys.exit(0)

    cmd = args[0].lower()

    if cmd == "__daemon__":
        run_daemon()
    elif cmd == "start":
        cmd_start()
    elif cmd == "stop":
        cmd_stop()
    elif cmd == "status":
        cmd_status()
    elif cmd == "list":
        cmd_list()
    elif cmd == "add":
        cmd_add()
    elif cmd == "remove":
        if len(args) < 2:
            print("Usage: proxy remove <container_id>")
            sys.exit(1)
        cmd_remove(args[1])
    else:
        print(f"Unknown command: {cmd}")
        usage()
        sys.exit(1)