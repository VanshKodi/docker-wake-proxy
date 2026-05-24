import asyncio
import logging
import os

from .config import load_config, PID_FILE, STATUS_PORT
from .docker import sleep_watcher
from .proxy import make_proxy_app, make_status_app


def run_daemon():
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

    async def async_main():
        mappings, check_interval = load_config()

        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

        runners = []

        for m in mappings:
            app = make_proxy_app(
                m, docker_client, log, last_accessed, _starting, _starting_lock,
            )
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "0.0.0.0", m.listen_port)
            await site.start()
            mode = f"redirect \u2192 {m.redirect_to}" if m.redirect_to else "proxy"
            target = f"127.0.0.1:{m.target_port}" if m.target_port else "(no proxy)"
            log.info(
                f"Proxy :{m.listen_port} \u2192 '{m.container_id}' "
                f"@ {target} (idle={m.idle_timeout}s, {mode})"
            )
            runners.append(runner)

        status_runner = web.AppRunner(
            make_status_app(mappings, docker_client, log, last_accessed)
        )
        await status_runner.setup()
        await web.TCPSite(status_runner, "127.0.0.1", STATUS_PORT).start()
        log.info(f"Status endpoint on 127.0.0.1:{STATUS_PORT}/_proxy/status")

        watcher = asyncio.create_task(
            sleep_watcher(docker_client, mappings, log, check_interval, last_accessed)
        )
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
