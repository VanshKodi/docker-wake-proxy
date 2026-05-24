import json
import os
from dataclasses import dataclass

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(PROJECT_DIR, "config.json")
PID_FILE    = os.path.join(PROJECT_DIR, ".proxy.pid")
STATUS_PORT = 19999
STATUS_URL  = f"http://127.0.0.1:{STATUS_PORT}/_proxy/status"


@dataclass
class Mapping:
    listen_port: int
    container_id: str
    target_port: int = 0
    retry_after: int = 5
    startup_timeout: int = 30
    idle_timeout: int = 600
    redirect_to: str | None = None


def read_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return {"check_interval": 300, "retry_after": 5, "services": []}
    with open(CONFIG_FILE) as f:
        return json.load(f)


def write_config(data: dict):
    with open(CONFIG_FILE, "w") as f:
        json.dump(data, f, indent=2)
    print("config.json updated.")


def load_config():
    data = read_config()
    check_interval = data.get("check_interval", 300)
    default_retry_after = data.get("retry_after", 5)
    mappings = []
    for item in data.get("services", []):
        mappings.append(Mapping(
            listen_port=item["listen_port"],
            container_id=item["container_id"],
            target_port=item.get("target_port", 0),
            retry_after=item.get("retry_after", default_retry_after),
            startup_timeout=item.get("startup_timeout", 30),
            idle_timeout=item.get("idle_timeout", 600),
            redirect_to=item.get("redirect_to"),
        ))
    return mappings, check_interval
