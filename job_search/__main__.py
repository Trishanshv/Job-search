import argparse
import os
from pathlib import Path
import sqlite3
import webbrowser

from .db import Store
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
    args = parser.parse_args()
    store = Store(args.db)
    try:
        if args.command == "restore":
            store.restore_to(args.snapshot, store.path)
            print(f"Restored workspace to {store.path}")
        elif args.command == "backup":
            store.backup(args.destination)
            print(f"Saved backup to {args.destination}")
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
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Job Search: {error}\n")


if __name__ == "__main__":
    main()
