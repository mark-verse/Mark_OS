"""What every window's brain shares for the life of the core: config, database, tools, usage meter,
speaker."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from jarvis.brain.agent import local_now
from jarvis.brain.gemini import make_gemini_model, make_gemini_searcher
from jarvis.brain.search import SearcherFactory, WebSearch
from jarvis.brain.types import ChatModel, Searcher
from jarvis.brain.usage import UsageMeter
from jarvis.config import JarvisConfig
from jarvis.storage.settings import AppSettings, KeyType
from jarvis.tools.catalog import build_registry
from jarvis.tools.registry import ToolRegistry
from jarvis.voice.speaker import Speaker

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
    speaker: Speaker = field(default_factory=Speaker)  # spoken alerts; Stop and the kill switch silence it

    @classmethod
    def create(cls, config: JarvisConfig, conn: sqlite3.Connection, model_factory: ModelFactory | None = None,
               searcher_factory: SearcherFactory | None = None) -> BrainServices:
        settings = AppSettings(conn)
        meter = UsageMeter(conn, config, settings)

        def gemini(key: str, key_type: KeyType) -> ChatModel:
            return make_gemini_model(key, key_type, config.brain.request_timeout_s)

        def gemini_search(key: str) -> Searcher:
            return make_gemini_searcher(key, config.brain.request_timeout_s)

        web = WebSearch(config, settings, meter, searcher_factory or gemini_search)
        return cls(config, conn, build_registry(config, conn, web_search=web), settings, meter,
                   model_factory or gemini)
