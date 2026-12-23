"""What every window's brain shares for the life of the core: config, database, tools, usage meter."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from jarvis.brain.agent import local_now
from jarvis.brain.gemini import make_gemini_model
from jarvis.brain.types import ChatModel
from jarvis.brain.usage import UsageMeter
from jarvis.config import JarvisConfig
from jarvis.storage.settings import AppSettings, KeyType
from jarvis.tools.catalog import build_registry
from jarvis.tools.registry import ToolRegistry

ModelFactory = Callable[[str, KeyType], ChatModel]  # (API key, key type) -> a ready model client


@dataclass
class BrainServices:
    config: JarvisConfig
    conn: sqlite3.Connection
    registry: ToolRegistry
    settings: AppSettings
    meter: UsageMeter
    model_factory: ModelFactory
    clock: Callable[[], datetime] = local_now

    @classmethod
    def create(cls, config: JarvisConfig, conn: sqlite3.Connection,
               model_factory: ModelFactory | None = None) -> BrainServices:
        settings = AppSettings(conn)

        def gemini(key: str, key_type: KeyType) -> ChatModel:
            return make_gemini_model(key, key_type, config.brain.request_timeout_s)

        return cls(config, conn, build_registry(config, conn), settings, UsageMeter(conn, config, settings),
                   model_factory or gemini)
