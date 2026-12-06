"""Prepare a Python symbol index without database writes or source execution.

Initial scope: supported UTF-8 Python definitions only. This is NOT a worker,
full multi-language indexer, or historical-snapshot publication mechanism.
"""
import ast
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Callable

from reposcope.contracts.chunking import ChunkDraft
from reposcope.contracts.parsing import ParsedFile
from reposcope.ingestion.redaction import redact_secrets
from reposcope.ingestion.scanner import MAX_FILE_SIZE_BYTES, scan_repository
from reposcope.parsing.python_parser import parse_python
from reposcope.retrieval.chunker import build_symbol_chunks

from reposcope.retrieval.embeddings import EMBEDDING_DIMENSION, INDEX_VERSION, get_index_version


class IndexPreparationError(RuntimeError):
    """Preparation failed; the index must not be published as ready."""


@dataclass(frozen=True)
class PreparedPythonIndex:
    parsed_files: tuple[ParsedFile, ...]
    chunks: tuple[ChunkDraft, ...]
    embeddings: tuple[tuple[float, ...], ...]
    analysis: object
    non_python_file_count: int
    redacted_file_count: int
    index_version: str = INDEX_VERSION

    @property
    def symbol_count(self) -> int:
        return sum(len(file.symbols) for file in self.parsed_files)


def _read_scanned_file(root: Path, item) -> bytes:
    # Recheck immediately before reading. The clone/workspace must be private
    # to the worker; these checks are not a sandbox for concurrent hostile writers.
    path = Path(item.absolute_path)
    if path.is_symlink():
        raise IndexPreparationError("A scanned file became a symlink")
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise IndexPreparationError("A scanned file escaped the repository")
    if resolved.relative_to(root).as_posix() != item.relative_path:
        raise IndexPreparationError("A scanned file path changed")
    with resolved.open("rb") as handle:
        raw = handle.read(MAX_FILE_SIZE_BYTES + 1)
    if len(raw) > MAX_FILE_SIZE_BYTES:
        raise IndexPreparationError("A scanned file exceeded the size limit")
    if len(raw) != item.size_bytes:
        raise IndexPreparationError("A scanned file changed size")
    return raw


def _validate_embeddings(rows, expected: int) -> tuple[tuple[float, ...], ...]:
    try:
        rows = list(rows)
        if len(rows) != expected:
            raise ValueError("count mismatch")
        vectors = []
        for row in rows:
            values = tuple(float(value) for value in row)
            if len(values) != EMBEDDING_DIMENSION:
                raise ValueError("dimension mismatch")
            if not all(isfinite(value) for value in values):
                raise ValueError("nonfinite vector")
            if sum(value * value for value in values) <= 0:
                raise ValueError("zero vector")
            vectors.append(values)
        return tuple(vectors)
    except (TypeError, ValueError, OverflowError) as exc:
        raise IndexPreparationError("Embedding count, dimension, or values are invalid") from exc


def _is_test_path(relative_path: str) -> bool:
    parts = relative_path.lower().split("/")
    if any(part in {"tests", "test", "testing"} for part in parts[:-1]):
        return True
    filename = parts[-1]
    return filename.startswith("test_") or filename.endswith("_test.py")


def prepare_python_index(
    repository_path: Path | str,
    *,
    embedder: Callable | None = None,
    resolver: Callable | None = None,
    check_cancelled: Callable[[], None] | None = None,
    source_roots: tuple[str, ...] = (".",),
    max_python_files: int = 5000,
    max_source_bytes: int = 100 * 1024 * 1024,
    max_chunks: int = 60000,
    embedding_batch_size: int = 100,
    include_tests: bool | None = None,
    include_embeddings: bool = True,
    on_progress: Callable[[int, str], None] | None = None,
) -> PreparedPythonIndex:
    """Build a bounded index in memory; injectable services make tests offline.

    Cancellation is checked between stages/batches, not inside a model inference.
    Scanner-skipped files are outside this stage's coverage. Limits apply after
    scanning; the scanner's own metadata enumeration is not bounded here.
    """
    for name, value in (("max_python_files", max_python_files),
                        ("max_source_bytes", max_source_bytes),
                        ("max_chunks", max_chunks),
                        ("embedding_batch_size", embedding_batch_size)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    root = Path(repository_path).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("repository_path must be a directory")
    check = check_cancelled or (lambda: None)
    report = on_progress or (lambda _pct, _stage: None)
    check()
    report(15, "scanning")
    scanned = scan_repository(root)
    python_files = [item for item in scanned if item.extension == ".py"]
    if not python_files:
        raise IndexPreparationError("No supported Python files were found")
    # For very large repositories (>1000 Python files), focus on non-test source
    # files automatically so resolution and embedding stay within job budgets.
    if include_tests is False or (
        include_tests is None and max_python_files > 1000 and len(python_files) > 1000
    ):
        core_files = [item for item in python_files if not _is_test_path(item.relative_path)]
        if core_files:
            python_files = core_files
    if len(python_files) > max_python_files:
        raise IndexPreparationError(
            f"Python file count ({len(python_files)}) exceeds the configured limit ({max_python_files})"
        )
    total_python_bytes = sum(item.size_bytes for item in python_files)
    if total_python_bytes > max_source_bytes:
        raise IndexPreparationError(
            f"Python source size ({total_python_bytes} bytes) exceeds the configured limit ({max_source_bytes})"
        )

    parsed_files, chunks = [], []
    redacted_count = 0
    allow_skip_broken = len(python_files) > 1
    first_parse_error = False
    use_default_resolver = resolver is None
    total_files = len(python_files)
    parse_ceiling = 25 if include_embeddings else 40
    report(20, "parsing")
    for idx, item in enumerate(python_files, start=1):
        check()
        if idx == 1 or idx == total_files or idx % 25 == 0:
            report(20 + int((idx / total_files) * parse_ceiling), "parsing")
        raw = _read_scanned_file(root, item)
        safe = redact_secrets(raw)
        if sha256(safe).hexdigest() != item.content_hash:
            raise IndexPreparationError("A scanned file changed after scanning")
        # Existing multiline redaction can collapse source lines. Refuse rather
        # than publish citations with incorrect original-file line numbers.
        if safe.count(b"\n") != raw.count(b"\n"):
            if not allow_skip_broken:
                raise IndexPreparationError("Redaction changed source line numbering")
            continue
        redacted_count += safe != raw
        try:
            parsed = parse_python(safe, file_path=item.relative_path)
            if use_default_resolver and allow_skip_broken:
                if "\r" in parsed.source_text.replace("\r\n", ""):
                    continue
                ast.parse(parsed.source_text, filename=item.relative_path)
            drafts = build_symbol_chunks(parsed)
        except Exception as exc:
            # Large repositories (e.g. Django) include intentional syntax-error test
            # fixtures or newer Python syntax; skip isolated unparseable files.
            if not allow_skip_broken:
                raise IndexPreparationError("Python parsing or chunk construction failed") from exc
            first_parse_error = True
            continue
        parsed_files.append(parsed)
        chunks.extend(drafts)
        if len(chunks) > max_chunks:
            raise IndexPreparationError(
                f"Chunk count ({len(chunks)}) exceeds the configured limit ({max_chunks})"
            )
    if not parsed_files:
        if first_parse_error:
            raise IndexPreparationError("Python parsing or chunk construction failed")
        raise IndexPreparationError("Redaction changed source line numbering")
    if not chunks:
        raise IndexPreparationError("No indexable Python definitions were found")

    check()
    report(50 if include_embeddings else 65, "resolving")
    if resolver is None:
        from reposcope.parsing.repo_index import RepoIndexError
        from reposcope.parsing.resolver_pipeline import analyze_python_files
        resolver = analyze_python_files
        for _ in range(min(32, len(parsed_files))):
            try:
                analysis = resolver(parsed_files, source_roots=source_roots)
                break
            except RepoIndexError as exc:
                if not exc.file_path or len(parsed_files) <= 1:
                    raise IndexPreparationError(
                        f"Python resolution failed ({exc.code})"
                    ) from exc
                bad_keys = {
                    sym.local_key
                    for pf in parsed_files
                    if pf.file_path == exc.file_path
                    for sym in pf.symbols
                }
                parsed_files = [pf for pf in parsed_files if pf.file_path != exc.file_path]
                chunks = [c for c in chunks if c.symbol_key not in bad_keys]
        else:
            raise IndexPreparationError("Too many files failed Python AST resolution")
        if not parsed_files or not chunks:
            raise IndexPreparationError("No indexable Python definitions were found")
    else:
        analysis = resolver(parsed_files, source_roots=source_roots)
    check()
    check()
    embeddings = []
    if include_embeddings:
        if embedder is None:
            from reposcope.retrieval.embeddings import embed_texts
            embedder = embed_texts
        total_chunks = len(chunks)
        report(55, "embedding")
        for start in range(0, total_chunks, embedding_batch_size):
            check()
            batch = chunks[start:start + embedding_batch_size]
            values = embedder([chunk.text for chunk in batch])
            embeddings.extend(_validate_embeddings(values, len(batch)))
            done_chunks = min(total_chunks, start + len(batch))
            report(55 + int((done_chunks / max(1, total_chunks)) * 35), "embedding")
        check()
    report(92, "publishing")
    return PreparedPythonIndex(
        parsed_files=tuple(parsed_files), chunks=tuple(chunks),
        embeddings=tuple(embeddings), analysis=analysis,
        non_python_file_count=len(scanned) - len(python_files),
        redacted_file_count=redacted_count,
        index_version=get_index_version(),
    )
