import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import sqlite3
import webbrowser

from .db import Store
from .monitor import PushError, publish_test, run_cycle
from .pilot import pilot_summary, start_pilot
from .web import create_server


def default_database():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return base / "JobSearch" / "workspace.sqlite3"


def main():
    parser = argparse.ArgumentParser(description="Run or back up the local Job Search workspace.")
    parser.add_argument("--db", type=Path, default=default_database(), help="Workspace SQLite file")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Open the local workspace server")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--open", action="store_true", help="Open the workspace in your default browser")
    backup = commands.add_parser("backup", help="Save a SQLite snapshot to a new file")
    backup.add_argument("destination", type=Path)
    restore = commands.add_parser("restore", help="Restore a snapshot to a new database")
    restore.add_argument("snapshot", type=Path)
    commands.add_parser("monitor", help="Run one due monitoring cycle")
    commands.add_parser("monitor-test", help="Send a test notification to the configured phone topic")
    commands.add_parser("pilot-start", help="Start the seven-day pilot once")
    commands.add_parser("pilot-status", help="Print the current pilot report")
    configuration = commands.add_parser("monitor-configure", help="Configure the monitoring worker")
    mode = configuration.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true")
    mode.add_argument("--pause", action="store_true")
    topic = configuration.add_mutually_exclusive_group()
    topic.add_argument("--use-prototype-topic", action="store_true")
    topic.add_argument("--generate-topic", action="store_true")
    configuration.add_argument("--interval", type=int)
    args = parser.parse_args()
    store = Store(args.db)
    try:
        if args.command == "restore":
            store.restore_to(args.snapshot, store.path)
            print(f"Restored workspace to {store.path}")
        elif args.command == "backup":
            store.backup(args.destination)
            print(f"Saved backup to {args.destination}")
        elif args.command in {"pilot-start", "pilot-status"}:
            store.initialize()
            report = start_pilot(store) if args.command == "pilot-start" else pilot_summary(store)
            print(json.dumps(report, indent=2))
        elif args.command == "monitor":
            store.path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(store.path.with_name("monitor.log"), maxBytes=300_000,
                                          backupCount=2, encoding="utf-8")
            logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
            try:
                store.initialize()
                result = run_cycle(store)
                logging.info("Worker tick completed, %s boards checked.", len(result))
            except Exception:
                logging.exception("Worker tick failed")
                return 1
        elif args.command in {"monitor-test", "monitor-configure"}:
            store.initialize()
            if args.command == "monitor-test":
                print(f"ntfy accepted the test ({publish_test(store)}).")
                return 0
            settings = store.monitor_settings()
            selected_topic = settings["topic"]
            if args.use_prototype_topic:
                old = Path(os.environ["LOCALAPPDATA"]) / "JobMonitor" / "topic.txt"
                selected_topic = old.read_text(encoding="ascii").strip()
            elif args.generate_topic:
                selected_topic = "job-alerts-" + secrets.token_hex(19)
            enabled = (not args.pause) if args.enable or args.pause else bool(settings["enabled"])
            interval = args.interval if args.interval is not None else settings["interval_minutes"]
            store.configure_monitor(selected_topic, enabled, interval)
            print(f"Job Search monitoring {'enabled' if enabled else 'paused'}.")
        else:
            if not 0 <= args.port <= 65535:
                raise ValueError("Choose a port between 0 and 65535.")
            store.initialize()
            with create_server(store, port=args.port) as server:
                url = f"http://127.0.0.1:{server.server_port}"
                print(f"Job Search is running at {url}. Press Ctrl+C to stop.", flush=True)
                if args.open:
                    webbrowser.open(url)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except (OSError, ValueError, sqlite3.Error, PushError) as error:
        parser.exit(1, f"Job Search: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
