"""Entry point: load config, open the database, write the session file, serve on loopback."""

from __future__ import annotations

import json
import os
import secrets as pysecrets
from pathlib import Path

import uvicorn

from jarvis.config import JarvisConfig, data_dir, load_config
from jarvis.logging_setup import get_logger, setup_logging
from jarvis.server.app import create_app
from jarvis.storage.db import open_database


def write_session_file(directory: Path, config: JarvisConfig, token: str) -> Path:
    """The UI reads this file to find the port and the per-launch token."""
    path = directory / "session.json"
    path.write_text(json.dumps({
        "host": config.server.host, "port": config.server.port, "token": token, "pid": os.getpid(),
    }), encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)  # on Windows the per-user AppData folder is already private
    return path


def run() -> None:
    home = data_dir()
    setup_logging(home / "logs")
    log = get_logger("jarvis.main")
    config = load_config()
    open_database(home / "jarvis.db").close()
    token = pysecrets.token_urlsafe(32)
    write_session_file(home, config, token)
    log.info("core_starting", host=config.server.host, port=config.server.port)
    uvicorn.run(
        create_app(config, token),
        host=config.server.host,
        port=config.server.port,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    run()
