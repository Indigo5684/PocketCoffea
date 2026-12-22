import importlib
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python < 3.11
    import tomli as tomllib

from pocket_coffea.__main__ import cli

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
# subcommands whose standalone script has another name
SCRIPT_NAMES = {"run": "runner"}


def test_every_subcommand_has_its_own_script():
    scripts = tomllib.loads(PYPROJECT.read_text())["project"]["scripts"]
    for name, command in cli.commands.items():
        name = SCRIPT_NAMES.get(name, name)
        assert name in scripts, name
        module, attr = scripts[name].split(":")
        assert getattr(importlib.import_module(module), attr) is command, name
