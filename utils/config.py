import json
import os
from dataclasses import dataclass

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(PROJECT_DIR, "config.json")
CONFIG_EXAMPLE_FILE = os.path.join(PROJECT_DIR, "config.example.json")
PID_FILE    = os.path.join(PROJECT_DIR, ".proxy.pid")
STATUS_PORT = 19999
STATUS_URL  = f"http://127.0.0.1:{STATUS_PORT}/_proxy/status"


@dataclass
class Mapping:
    listen_port: int
    target_port: int
    container_id: str
    retry_after: int = 5
    startup_timeout: int = 30
    idle_timeout: int = 600


def read_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        if os.path.exists(CONFIG_EXAMPLE_FILE):
            import shutil
            shutil.copy(CONFIG_EXAMPLE_FILE, CONFIG_FILE)
            print(f"Created config.json from {CONFIG_EXAMPLE_FILE}")
        else:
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
            target_port=item["target_port"],
            container_id=item["container_id"],
            retry_after=item.get("retry_after", default_retry_after),
            startup_timeout=item.get("startup_timeout", 30),
            idle_timeout=item.get("idle_timeout", 600),
        ))
    return mappings, check_interval
