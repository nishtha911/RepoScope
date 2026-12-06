"""Bounded, read-only AST cache shared across static analysis stages."""
import ast
from functools import lru_cache


@lru_cache(maxsize=4096)
def cached_ast_parse(source_text: str, filename: str = "<unknown>") -> ast.Module:
    """Parse Python source into an AST module, caching identical inputs."""
    return ast.parse(source_text, filename=filename)
