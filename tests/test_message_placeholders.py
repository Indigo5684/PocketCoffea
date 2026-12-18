"""Messages must not show an f-string placeholder literally.

A message such as ``print("saved at {outputdir}")`` without the ``f`` prefix prints the
braces and the name instead of the value.
"""
import ast
import re
from pathlib import Path

import pocket_coffea

PACKAGE = Path(pocket_coffea.__file__).parent
MESSAGE_CALLS = {"print", "rprint", "debug", "info", "warning", "warn", "error", "exit"}
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z_0-9.]*\}")


def unformatted_messages(path):
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name not in MESSAGE_CALLS:
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and PLACEHOLDER.search(arg.value):
                yield f"{path.relative_to(PACKAGE)}:{node.lineno}: {arg.value!r}"


def test_no_message_shows_a_placeholder():
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        try:
            found += unformatted_messages(path)
        except SyntaxError:
            continue
    assert found == []
