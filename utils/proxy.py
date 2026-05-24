import asyncio
import json
import time

import aiohttp
from aiohttp import web

from .config import Mapping
from .docker import get_container, is_running, ensure_running

HOPBYHOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}


async def handle_request(
    request: web.Request,
    mapping: Mapping,
    docker_client,
    log,
    last_accessed,
    starting,
    starting_lock,
) -> web.Response:
    container = get_container(docker_client, mapping.container_id, log)
    if container is None:
        return web.Response(status=503, text="Container not found.")
    if not is_running(container):
        asyncio.create_task(
            ensure_running(docker_client, mapping, log, starting, starting_lock, last_accessed)
        )
        log.info(
            f"[:{mapping.listen_port}] Sleeping \u2192 waking, "
            f"503 Retry-After:{mapping.retry_after}"
        )
        return web.Response(
            status=503,
            headers={"Retry-After": str(mapping.retry_after)},
            text=f"Container '{mapping.container_id}' is waking up. "
                 f"Retry in {mapping.retry_after}s.",
        )
    target_url = f"http://127.0.0.1:{mapping.target_port}{request.path_qs}"
    log.info(f"[:{mapping.listen_port}] {request.method} {request.path} \u2192 {target_url}")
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
                log.info(f"[:{mapping.listen_port}] \u2190 {upstream.status}")
                last_accessed[mapping.container_id] = time.monotonic()
                return web.Response(status=upstream.status, headers=resp_headers, body=resp_body)
    except aiohttp.ClientConnectionError as e:
        log.warning(f"[:{mapping.listen_port}] Upstream error: {e}")
        return web.Response(status=502, text=f"Could not reach container: {e}")


def make_proxy_app(mapping, docker_client, log, last_accessed, starting, starting_lock) -> web.Application:
    app = web.Application()

    async def handler(request):
        return await handle_request(
            request, mapping, docker_client, log, last_accessed, starting, starting_lock
        )

    app.router.add_route("*", "/{path_info:.*}", handler)
    return app


def make_status_app(mappings, docker_client, log, last_accessed) -> web.Application:
    app = web.Application()

    async def status_handler(request):
        now = time.monotonic()
        services = []
        for m in mappings:
            container = get_container(docker_client, m.container_id, log)
            running = is_running(container) if container else False
            last = last_accessed.get(m.container_id)
            idle_for = int(now - last) if last is not None else None
            services.append({
                "container_id": m.container_id,
                "listen_port": m.listen_port,
                "target_port": m.target_port,
                "running": running,
                "idle_seconds": idle_for,
                "idle_timeout": m.idle_timeout,
            })
        return web.Response(
            content_type="application/json",
            text=json.dumps({"services": services}, indent=2),
        )

    app.router.add_get("/_proxy/status", status_handler)
    return app
