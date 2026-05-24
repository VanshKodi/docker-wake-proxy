import asyncio
import time


def get_container(docker_client, container_id, log):
    try:
        return docker_client.containers.get(container_id)
    except Exception:
        log.error(f"Container '{container_id}' not found.")
        return None


def is_running(container) -> bool:
    container.reload()
    return container.status == "running"


async def ensure_running(docker_client, mapping, log, starting, starting_lock, last_accessed):
    container = get_container(docker_client, mapping.container_id, log)
    if container is None:
        return False
    if is_running(container):
        return True
    async with starting_lock:
        if mapping.container_id in starting:
            return False
        starting.add(mapping.container_id)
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
        async with starting_lock:
            starting.discard(mapping.container_id)


async def sleep_watcher(docker_client, mappings, log, check_interval, last_accessed):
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
            container = get_container(docker_client, m.container_id, log)
            if container is None or not is_running(container):
                continue
            log.info(f"'{m.container_id}' idle {idle_for:.0f}s \u2192 stopping.")
            try:
                await asyncio.to_thread(container.stop)
                log.info(f"'{m.container_id}' stopped.")
            except Exception as e:
                log.error(f"Failed to stop '{m.container_id}': {e}")
