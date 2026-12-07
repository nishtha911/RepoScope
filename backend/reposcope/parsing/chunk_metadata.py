"""Extract metadata, source body, and AST complexity from persisted chunk text."""

from dataclasses import dataclass
import ast
import json
import textwrap

from reposcope.contracts.chunking import SOURCE_SEPARATOR
from reposcope.parsing.python_complexity import COMPLEXITY_POLICY, _ComplexityVisitor


@dataclass(frozen=True, slots=True)
class ExtractedChunkMetadata:
    """Structured metadata and dedented source extracted from a symbol chunk."""

    signature: str | None = None
    docstring: str | None = None
    docstring_known: bool = False
    cyclomatic_complexity: int | None = None
    complexity_policy: str | None = None
    source_code: str | None = None


def extract_chunk_metadata(
    raw_text: str | None,
    kind: str,
) -> ExtractedChunkMetadata:
    """Parse JSON metadata header, dedented source body, and callable complexity."""
    if not raw_text:
        return ExtractedChunkMetadata()

    signature: str | None = None
    docstring: str | None = None
    docstring_known = False
    body = raw_text

    if SOURCE_SEPARATOR in raw_text:
        header_raw, _, body = raw_text.partition(SOURCE_SEPARATOR)
        try:
            header = json.loads(header_raw)
            if isinstance(header, dict):
                raw_sig = header.get("signature")
                if isinstance(raw_sig, str) and raw_sig.strip():
                    signature = raw_sig
                raw_doc = header.get("docstring")
                if raw_doc is None or isinstance(raw_doc, str):
                    docstring = raw_doc
                    docstring_known = True
        except ValueError:
            pass

    normalized_body = textwrap.dedent(body.replace("\r\n", "\n")).strip("\r\n")
    source_code = normalized_body if normalized_body.strip() else None

    if kind not in {"function", "method"} or not source_code:
        return ExtractedChunkMetadata(
            signature=signature,
            docstring=docstring,
            docstring_known=docstring_known,
            source_code=source_code,
        )

    try:
        module = ast.parse(source_code)
        if len(module.body) != 1 or not isinstance(
            module.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            return ExtractedChunkMetadata(
                signature=signature,
                docstring=docstring,
                docstring_known=docstring_known,
                source_code=source_code,
            )
        visitor = _ComplexityVisitor()
        for stmt in module.body[0].body:
            visitor.visit(stmt)
        return ExtractedChunkMetadata(
            signature=signature,
            docstring=docstring,
            docstring_known=docstring_known,
            cyclomatic_complexity=visitor.total,
            complexity_policy=COMPLEXITY_POLICY,
            source_code=source_code,
        )
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return ExtractedChunkMetadata(
            signature=signature,
            docstring=docstring,
            docstring_known=docstring_known,
            source_code=source_code,
        )
