from __future__ import annotations

import pytest

from railcontrol.config import PROJECT_ROOT, Settings
from railcontrol.data.ingest import IngestionService
from railcontrol.data.store import Store
from railcontrol.rag.index import KnowledgeBase


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_mode="sample",
        db_path=tmp_path / "test.db",
        sample_dir=PROJECT_ROOT / "data" / "sample",
        kb_dir=PROJECT_ROOT / "knowledge_base",
        llm_enabled=False,
        _env_file=None,
    )


@pytest.fixture
def store(settings) -> Store:
    s = Store(settings.db_path)
    yield s
    s.close()


@pytest.fixture
def ingestion(settings, store) -> IngestionService:
    svc = IngestionService(settings, store)
    svc.refresh()
    return svc


@pytest.fixture(scope="session")
def kb() -> KnowledgeBase:
    return KnowledgeBase.from_directory(PROJECT_ROOT / "knowledge_base")
