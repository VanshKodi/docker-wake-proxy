import asyncio
import html
import json
import time

import aiohttp
from aiohttp import web

from .config import Mapping
from .docker import get_container, is_running, ensure_running

REDIRECT_HTML = """\
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="5;url={url}">
<title>Redirecting...</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; text-align: center; margin-top: 10%; color: #333; }}
h2 {{ font-size: 1.8rem; margin-bottom: 0.5rem; }}
p {{ font-size: 1.1rem; color: #666; }}
.count {{ font-size: 3rem; font-weight: bold; color: #0078d4; margin: 1rem 0; }}
</style>
</head>
<body>
<h2>Starting service...</h2>
<p>The container is being woken up. You will be redirected shortly.</p>
<div class="count" id="countdown">5</div>
<script>
var seconds = 5;
var el = document.getElementById('countdown');
var t = setInterval(function() {{
  seconds--;
  el.textContent = seconds;
  if (seconds <= 0) {{
    clearInterval(t);
    window.location.href = '{url_js}';
  }}
}}, 1000);
</script>
</body>
</html>"""

HOPBYHOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}


def make_redirect_page(url: str) -> str:
    return REDIRECT_HTML.format(
        url=html.escape(url, quote=True),
        url_js=html.escape(url, quote=True),
    )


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

    redirect_to = mapping.redirect_to
    if redirect_to:
        target = redirect_to + request.path_qs
        if not is_running(container):
            asyncio.create_task(
                ensure_running(docker_client, mapping, log, starting, starting_lock, last_accessed)
            )
            log.info(f"[:{mapping.listen_port}] Sleeping \u2192 waking, redirect page")
            return web.Response(
                status=200,
                content_type="text/html; charset=utf-8",
                text=make_redirect_page(target),
            )
        log.info(f"[:{mapping.listen_port}] Running \u2192 302 {target}")
        last_accessed[mapping.container_id] = time.monotonic()
        raise web.HTTPFound(location=target)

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
                "redirect_to": m.redirect_to,
            })
        return web.Response(
            content_type="application/json",
            text=json.dumps({"services": services}, indent=2),
        )

    app.router.add_get("/_proxy/status", status_handler)
    return app
