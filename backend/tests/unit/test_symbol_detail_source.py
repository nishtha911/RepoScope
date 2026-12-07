"""Verify /api/symbols/{id} extracts source_code, signature, docstring, and complexity from Chunk."""

import json
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from reposcope.api import repos
from reposcope.contracts.chunking import SOURCE_SEPARATOR
from reposcope.parsing.chunk_metadata import extract_chunk_metadata


def test_extract_chunk_metadata_dedents_source_and_computes_complexity():
    header = json.dumps({
        "file_path": "pkg/mod.py",
        "qualname": "Worker.run",
        "kind": "method",
        "signature": "def run(self, flag: bool) -> int:",
        "docstring": "Execute worker step.",
    })
    body = "    def run(self, flag: bool) -> int:\n        if flag:\n            return 1\n        return 0\n"
    meta = extract_chunk_metadata(f"{header}{SOURCE_SEPARATOR}{body}", "method")
    assert meta.signature == "def run(self, flag: bool) -> int:"
    assert meta.docstring == "Execute worker step."
    assert meta.docstring_known is True
    assert meta.cyclomatic_complexity == 2
    assert meta.source_code == "def run(self, flag: bool) -> int:\n    if flag:\n        return 1\n    return 0"


def test_get_symbol_detail_returns_chunk_source_and_metadata(monkeypatch):
    engine = create_engine("sqlite://")
    header = json.dumps({
        "file_path": "gunicorn/asgi/parser.py",
        "qualname": "PythonProtocol.feed",
        "kind": "method",
        "signature": "def feed(self, data: bytes) -> None:",
        "docstring": "Feed bytes into the parser buffer.",
    })
    body = "    def feed(self, data: bytes) -> None:\n        if data:\n            self._buf.extend(data)\n"
    chunk_text = f"{header}{SOURCE_SEPARATOR}{body}"

    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE files (id INTEGER PRIMARY KEY, repository_id INTEGER, snapshot_id INTEGER, path TEXT, language TEXT)")
        conn.exec_driver_sql("CREATE TABLE symbols (id INTEGER PRIMARY KEY, file_id INTEGER, name TEXT, qualname TEXT, kind TEXT, start_line INTEGER, end_line INTEGER)")
        conn.exec_driver_sql("CREATE TABLE chunks (id INTEGER PRIMARY KEY, repo_id INTEGER, file_id INTEGER, symbol_id INTEGER, text TEXT)")
        conn.execute(text("INSERT INTO files VALUES (1, 43, 1, 'gunicorn/asgi/parser.py', 'python')"))
        conn.execute(text("INSERT INTO symbols VALUES (11814, 1, 'feed', 'PythonProtocol.feed', 'method', 224, 226)"))
        conn.execute(
            text("INSERT INTO chunks VALUES (1, 43, 1, 11814, :chunk_text)"),
            {"chunk_text": chunk_text},
        )

    monkeypatch.setattr(repos, "SessionLocal", lambda: Session(engine))
    try:
        detail = repos.get_symbol_detail(11814)
        assert detail.signature == "def feed(self, data: bytes) -> None:"
        assert detail.docstring == "Feed bytes into the parser buffer."
        assert detail.cyclomatic_complexity == 2
        assert detail.source_code == "def feed(self, data: bytes) -> None:\n    if data:\n        self._buf.extend(data)"
    finally:
        engine.dispose()
