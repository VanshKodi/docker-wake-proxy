#!/usr/bin/env python3
"""
Docker wake-on-request reverse proxy.

Flow:
  cloudflared → proxy (listen_port) → container (target_port)

mappings.json:
  [
    {
      "listen_port": 15000,       <- proxy listens here (what cloudflared points to)
      "target_port": 15001,       <- where the container is actually bound on the host
      "container_id": "55e453ee3825"
    }
  ]

If container is running  → forward request to target_port, return response
If container is stopped  → wake it up in background, return 503 Retry-After
python proxy.py --config mappings.json
"""

import asyncio
import aiohttp
from aiohttp import web
import docker
import json
import argparse
import logging
import sys
from dataclasses import dataclass
from typing import Optional

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("proxy")

docker_client = docker.from_env()

_starting: set[str] = set()
_starting_lock = asyncio.Lock()


@dataclass
class Mapping:
    listen_port: int       # proxy listens on this port
    target_port: int       # container is bound to this port on the host
    container_id: str
    retry_after: int = 5
    startup_timeout: int = 30


# ── Docker helpers ────────────────────────────────────────────────────────────

def get_container(container_id: str):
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
        log.info(f"Starting container '{mapping.container_id}' ...")
        await asyncio.to_thread(container.start)

        for _ in range(mapping.startup_timeout):
            await asyncio.sleep(1)
            if is_running(container):
                log.info(f"Container '{mapping.container_id}' is up.")
                return True

        log.warning(f"Container '{mapping.container_id}' did not start within {mapping.startup_timeout}s.")
        return False
    except Exception as e:
        log.error(f"Failed to start container '{mapping.container_id}': {e}")
        return False
    finally:
        async with _starting_lock:
            _starting.discard(mapping.container_id)


# ── Proxy ─────────────────────────────────────────────────────────────────────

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
        log.info(f"[:{mapping.listen_port}] Container stopped → waking, returning 503 Retry-After:{mapping.retry_after}")
        return web.Response(
            status=503,
            headers={"Retry-After": str(mapping.retry_after)},
            text=(
                f"Container '{mapping.container_id}' is waking up. "
                f"Retry in {mapping.retry_after}s."
            ),
        )

    # Container is running — forward to target_port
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
                return web.Response(
                    status=upstream.status,
                    headers=resp_headers,
                    body=resp_body,
                )
    except aiohttp.ClientConnectionError as e:
        log.warning(f"[:{mapping.listen_port}] Upstream connection failed: {e}")
        return web.Response(status=502, text=f"Could not reach container: {e}")


# ── App factory ───────────────────────────────────────────────────────────────

def make_app(mapping: Mapping) -> web.Application:
    app = web.Application()

    async def handler(request):
        return await handle_request(request, mapping)

    app.router.add_route("*", "/{path_info:.*}", handler)
    return app


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(description="Docker wake-on-request HTTP proxy")
    parser.add_argument("--config", required=True, metavar="FILE",
                        help="Path to mappings JSON file")
    parser.add_argument("--retry-after", type=int, default=5)
    return parser.parse_args()


def load_mappings(args) -> list[Mapping]:
    with open(args.config) as f:
        data = json.load(f)
    mappings = []
    for item in data:
        mappings.append(Mapping(
            listen_port=item["listen_port"],
            target_port=item["target_port"],
            container_id=item["container_id"],
            retry_after=item.get("retry_after", args.retry_after),
            startup_timeout=item.get("startup_timeout", 30),
        ))
    return mappings


async def main():
    args = parse_args()
    mappings = load_mappings(args)

    runners = []
    for m in mappings:
        app = make_app(m)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", m.listen_port)
        await site.start()
        log.info(f"Proxy :{m.listen_port} → container '{m.container_id}' @ 127.0.0.1:{m.target_port}")
        runners.append(runner)

    log.info("Running. Ctrl+C to stop.")
    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        for r in runners:
            await r.cleanup()


if __name__ == "__main__":
    asyncio.run(main())