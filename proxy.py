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
import sys


if __name__ == "__main__":
    args = sys.argv[1:]

    if not args:
        from utils.cli import usage
        usage()
        sys.exit(0)

    cmd = args[0].lower()

    if cmd == "__daemon__":
        from utils.daemon import run_daemon
        run_daemon()
    elif cmd == "start":
        from utils.cli import cmd_start
        cmd_start()
    elif cmd == "stop":
        from utils.cli import cmd_stop
        cmd_stop()
    elif cmd == "status":
        from utils.cli import cmd_status
        cmd_status()
    elif cmd == "list":
        from utils.cli import cmd_list
        cmd_list()
    elif cmd == "add":
        from utils.cli import cmd_add
        cmd_add()
    elif cmd == "remove":
        if len(args) < 2:
            print("Usage: proxy remove <container_id>")
            sys.exit(1)
        from utils.cli import cmd_remove
        cmd_remove(args[1])
    else:
        print(f"Unknown command: {cmd}")
        from utils.cli import usage
        usage()
        sys.exit(1)
