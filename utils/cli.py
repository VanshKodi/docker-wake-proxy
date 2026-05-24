import json
import os
import signal
import subprocess
import urllib.request
import urllib.error

from .config import (
    read_config, write_config,
    CONFIG_FILE, PID_FILE, STATUS_URL, PROJECT_DIR,
)


def cmd_start():
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            pid = f.read().strip()
        if pid and _pid_alive(int(pid)):
            print(f"Daemon appears to be running already (PID {pid}).")
            print("Run 'proxy stop' first if you want to restart.")
            return
        print(f"Stale PID file found (PID {pid}) -- cleaning up.")
        os.remove(PID_FILE)

    script = os.path.join(PROJECT_DIR, "proxy.py")
    subprocess.Popen(
        ["cmd", "/c", "start", "Proxy Daemon", "python", script, "__daemon__"],
        shell=False,
    )
    print("Daemon started in a new terminal window.")


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_stop():
    if not os.path.exists(PID_FILE):
        print("No PID file found -- daemon may not be running.")
        return
    with open(PID_FILE) as f:
        pid = int(f.read().strip())
    if not _pid_alive(pid):
        print(f"Process {pid} not found -- cleaning up stale PID file.")
        os.remove(PID_FILE)
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True)
        else:
            os.kill(pid, signal.SIGTERM)
        print(f"Sent stop signal to daemon (PID {pid}).")
    except ProcessLookupError:
        print(f"Process {pid} not found -- cleaning up stale PID file.")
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

    print(f"\n{'CONTAINER':<25} {'LISTEN':>7} {'TARGET':>7} {'STATE':<10} {'IDLE':>10} {'TIMEOUT':>10}  {'MODE':<15}")
    print("-" * 95)
    for s in services:
        state = "running" if s["running"] else "stopped"
        idle = f"{s['idle_seconds']}s" if s["idle_seconds"] is not None else "never hit"
        timeout = f"{s['idle_timeout']}s"
        mode = "redirect" if s.get("redirect_to") else "proxy"
        target = s.get("target_port", 0) or "-"
        print(f"{s['container_id']:<25} {s['listen_port']:>7} {str(target):>7} {state:<10} {idle:>10} {timeout:>10}  {mode:<15}")
    print()


def cmd_list():
    data = read_config()
    services = data.get("services", [])
    if not services:
        print("No services in config.json.")
        return
    print(f"\n{'CONTAINER':<25} {'LISTEN':>7} {'TARGET':>7} {'IDLE TIMEOUT':>13} {'RETRY':>6}  {'MODE':<30}")
    print("-" * 95)
    for s in services:
        mode = s.get("redirect_to") or "proxy"
        target = s.get("target_port", 0) or "-"
        print(
            f"{s['container_id']:<25} {s['listen_port']:>7} {str(target):>7} "
            f"{s.get('idle_timeout', 600):>12}s {s.get('retry_after', 5):>5}s  {mode:<30}"
        )
    print()


def cmd_add():
    print("\n" + "=" * 60)
    print("  ADD A NEW PROXY SERVICE")
    print("=" * 60)

    print("\n  Step 1 -- Find your container")
    print("  " + "-" * 27)
    print("  Run this in another terminal to see your containers:\n")
    print("    docker ps --format \"table {{.Names}}\t{{.ID}}\t{{.Ports}}\"")
    print()
    try:
        result = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}\t{{.ID}}\t{{.Ports}}"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            lines = result.stdout.strip().splitlines()
            print(f"  {'NAME':<25} {'ID':<15} {'PORTS'}")
            print(f"  {'-'*25} {'-'*15} {'-'*40}")
            for line in lines:
                parts = line.split("\t")
                name = parts[0] if len(parts) > 0 else "?"
                cid = parts[1][:12] if len(parts) > 1 else "?"
                ports = parts[2] if len(parts) > 2 else ""
                print(f"  {name:<25} {cid:<15} {ports}")
        else:
            print("  (no running containers found)")
    except FileNotFoundError:
        print("  (Docker not found -- is Docker installed?)")
    except subprocess.TimeoutExpired:
        print("  (docker ps timed out)")

    print()
    container_id = input("  Enter container name or ID: ").strip()
    while not container_id:
        print("  Container name/ID cannot be empty.")
        container_id = input("  Enter container name or ID: ").strip()

    print("\n" + "=" * 60)
    print("  Step 2 -- Listen port")
    print("  " + "-" * 19)
    print("  This is the port the proxy will listen on locally.")
    print("  Clients (browser, curl) will connect here.\n")
    print("  This should be treated as actual port other services should utilize this port to communicate.\n")
    listen_port = input("  Listen port (e.g. 15000): ").strip()
    while not listen_port.isdigit():
        print("  Must be a number.")
        listen_port = input("  Listen port (e.g. 15000): ").strip()
    listen_port = int(listen_port)

    print("\n" + "=" * 60)
    print("  Step 3 -- Redirect mode (optional)")
    print("  " + "-" * 33)
    print("  If set, the proxy will redirect browsers directly to this URL")
    print("  instead of proxying traffic. Use this for sites that need")
    print("  WebSockets, SSE, or other non-HTTP features.\n")
    print("  Leave empty for normal HTTP proxy mode.\n")
    redirect_to = input("  Redirect URL (e.g. http://192.168.1.100:15001): ").strip() or ""

    if not redirect_to:
        print("\n" + "=" * 60)
        print("  Step 4 -- Target port")
        print("  " + "-" * 19)
        print("  This is the port on the host that your container binds to.")
        print("  It must match the host-side port in your docker run -p flag.\n")
        print("  [!] IMPORTANT: Make sure your container uses a STATIC port mapping.")
        print("     If you used `-P` (random port), or didn't publish ports,")
        print("     the proxy won't know which port to reach.\n")
        print("     [OK]  docker run -p 15001:80 ...    (static: host 15001 -> container 80)")
        print("     [NO]  docker run -P ...             (random port -- avoid)\n")
        target_port = input("  Target port (e.g. 15001): ").strip()
        while not target_port.isdigit():
            print("  Must be a number.")
            target_port = input("  Target port (e.g. 15001): ").strip()
        target_port = int(target_port)
    else:
        target_port = 0

    step_num = "4" if redirect_to else "5"
    print(f"\n{'=' * 60}")
    print(f"  Step {step_num} -- Optional settings (press Enter for defaults)")
    print("  " + "-" * 44)
    idle_timeout = input("  Idle timeout seconds   [600]: ").strip() or "600"
    retry_after = input("  Retry-After seconds      [5]: ").strip() or "5"
    startup_timeout = input("  Startup timeout seconds  [30]: ").strip() or "30"

    data = read_config()
    services = data.setdefault("services", [])

    if any(s["container_id"] == container_id for s in services):
        print(f"\n  Service '{container_id}' already exists. Remove it first.")
        return

    svc = {
        "container_id": container_id,
        "listen_port": listen_port,
        "target_port": target_port,
        "idle_timeout": int(idle_timeout),
        "retry_after": int(retry_after),
        "startup_timeout": int(startup_timeout),
    }
    if redirect_to:
        svc["redirect_to"] = redirect_to
    services.append(svc)
    write_config(data)

    print("\n" + "=" * 60)
    print(f"  [OK] Service '{container_id}' added.")
    print("=" * 60)
    print("\n  Next steps:")
    print("    1. Restart the daemon:  proxy stop -> proxy start")
    if redirect_to:
        print("    2. Add a tunnel entry in your Cloudflare dashboard:")
    else:
        print("    2. Add a tunnel entry in your cloudflared config / Cloudflare dashboard:")
    print(f"       http://host.docker.internal:{listen_port}")
    print("       (use host.docker.internal when cloudflared runs inside Docker)")


def cmd_remove(container_id: str):
    data = read_config()
    services = data.get("services", [])
    before = len(services)
    data["services"] = [s for s in services if s["container_id"] != container_id]
    if len(data["services"]) == before:
        print(f"No service with container_id '{container_id}' found.")
        return
    write_config(data)
    print(f"Removed '{container_id}'. Restart the daemon for changes to take effect.")


def cmd_set_scan_every(seconds: str):
    if not seconds.isdigit() or int(seconds) < 1:
        print("Error: scan interval must be a positive integer (seconds).")
        return
    data = read_config()
    data["check_interval"] = int(seconds)
    write_config(data)
    print(f"Scan interval set to {seconds}s. Restart the daemon for changes to take effect.")


def cmd_edit(container_id: str):
    data = read_config()
    services = data.get("services", [])
    svc = next((s for s in services if s["container_id"] == container_id), None)
    if svc is None:
        print(f"No service with container_id '{container_id}' found.")
        return

    print(f"\n  Editing service '{container_id}' (press Enter to keep current value, type 'null' to clear redirect)\n")

    listen_port = input(f"  Listen port      [{svc['listen_port']}]: ").strip()
    if listen_port:
        while not listen_port.isdigit():
            print("  Must be a number.")
            listen_port = input(f"  Listen port      [{svc['listen_port']}]: ").strip()
        svc["listen_port"] = int(listen_port)

    current_target = svc.get("target_port", 0) or "-"
    target_port = input(f"  Target port      [{current_target}]: ").strip()
    if target_port:
        if target_port.lower() in ("0", "-", "null"):
            svc["target_port"] = 0
        else:
            while not target_port.isdigit():
                print("  Must be a number.")
                target_port = input(f"  Target port      [{current_target}]: ").strip()
            svc["target_port"] = int(target_port)

    idle_timeout = input(f"  Idle timeout (s) [{svc.get('idle_timeout', 600)}]: ").strip()
    if idle_timeout:
        while not idle_timeout.isdigit():
            print("  Must be a number.")
            idle_timeout = input(f"  Idle timeout (s) [{svc.get('idle_timeout', 600)}]: ").strip()
        svc["idle_timeout"] = int(idle_timeout)

    retry_after = input(f"  Retry-After (s)  [{svc.get('retry_after', 5)}]: ").strip()
    if retry_after:
        while not retry_after.isdigit():
            print("  Must be a number.")
            retry_after = input(f"  Retry-After (s)  [{svc.get('retry_after', 5)}]: ").strip()
        svc["retry_after"] = int(retry_after)

    startup_timeout = input(f"  Startup timeout  [{svc.get('startup_timeout', 30)}]: ").strip()
    if startup_timeout:
        while not startup_timeout.isdigit():
            print("  Must be a number.")
            startup_timeout = input(f"  Startup timeout  [{svc.get('startup_timeout', 30)}]: ").strip()
        svc["startup_timeout"] = int(startup_timeout)

    current_redirect = svc.get("redirect_to") or "(none)"
    redirect_to = input(f"  Redirect URL     [{current_redirect}]: ").strip()
    if redirect_to:
        if redirect_to.lower() == "null":
            svc.pop("redirect_to", None)
        else:
            svc["redirect_to"] = redirect_to

    write_config(data)
    print(f"\n  [OK] Service '{container_id}' updated. Restart the daemon for changes to take effect.")


def usage():
    print("""
Usage:
  proxy start                   Start daemon in a new terminal window
  proxy stop                    Stop the running daemon
  proxy status                  Show live container states
  proxy list                    List services from config.json
  proxy add                     Add a service (interactive)
  proxy remove <container_id>   Remove a service
  proxy edit <container_id>     Edit an existing service
  proxy set scan-every <sec>    Set daemon scan interval
""")
