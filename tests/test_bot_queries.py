"""Mọi truy vấn mà các file của bot gọi đều phải tồn tại (từng có lệnh hỏng vì hàm bị xóa mất)."""

import ast
from pathlib import Path

import pytest

BOT = Path(__file__).parent.parent / "bot"


def names_in_queries() -> set[str]:
    names = set()
    for node in ast.parse((BOT / "queries.py").read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {alias.asname or alias.name for alias in node.names}
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
    return names


@pytest.mark.parametrize("path", sorted(BOT.glob("*.py")), ids=lambda p: p.name)
def test_every_query_used_exists(path):
    used = {node.attr for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "queries"}
    assert used <= names_in_queries()
