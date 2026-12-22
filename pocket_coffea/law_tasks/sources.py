"""A short hash of what an analysis configuration is made of, for the law tasks to tell
when it changed (``sources_hash``):

- the config file and the Python modules it imports from its own directory, followed
  through their imports, by their syntax tree: comments, docstrings and formatting do
  not count;
- the YAML files under the config's directory whose names appear in these Python files
  (the parameter files they load: "params/2018.yaml", f"{HERE}/params/{year}.yaml"
  through its constant parts), by content, except what lies in $ANALYSIS_STORE and the
  parameters_dump.yaml the tasks write. A YAML file named elsewhere (a plotting style
  given on the command line) is not;
- the PocketCoffea version.

It is worked out without running the config, so before the dataset definitions exist.
Code or files outside the config's directory (an installed package, a parameter file
elsewhere) are not in it, nor are the dataset definitions (the jobs' dataset keys
cover those)."""

import ast
import functools
import hashlib
import os
from pathlib import Path

import pocket_coffea

PARAMETER_SUFFIXES = (".yaml", ".yml")
# written by the tasks themselves
SKIPPED_NAMES = ("parameters_dump.yaml",)
HASH_LENGTH = 12


def _without_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    return tree


@functools.lru_cache(maxsize=1024)
def _parsed(path, content):
    """(digest of the syntax tree, imports, names of YAML files in its strings) of a
    Python file; cached on its content."""
    tree = ast.parse(content, filename=path)
    imports, yaml_names = [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value.strip().endswith(PARAMETER_SUFFIXES):
            yaml_names.append(node.value.strip().lstrip("./"))
        if isinstance(node, ast.Import):
            imports += [(0, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imports.append((node.level, module))
            imports += [(node.level, f"{module}.{alias.name}".strip(".")) for alias in node.names]
    digest = hashlib.sha256(ast.dump(_without_docstrings(tree)).encode()).hexdigest()
    return digest, tuple(imports), tuple(yaml_names)


def _parse(path):
    with open(path, "rb") as f:
        return _parsed(str(path), f.read())


def _module_files(root, start_dir, level, name):
    """The files under ``root`` that an import of ``name`` (``level``: relative) from a
    file in ``start_dir`` reads: the module and its packages' __init__.py."""
    base = Path(start_dir)
    for _ in range(max(level - 1, 0)):
        base = base.parent
    bases = [base] if level else [Path(root), Path(start_dir)]
    parts = [p for p in name.split(".") if p]
    found = []
    for b in bases:
        for i in range(1, len(parts) + 1):
            stem = b.joinpath(*parts[:i])
            for candidate in (stem.with_suffix(".py"), stem / "__init__.py"):
                if candidate.is_file() and Path(root) in candidate.resolve().parents:
                    found.append(candidate.resolve())
    return found


def python_sources(cfg):
    """The config file and the modules it imports from its directory, followed through
    their own imports: ({path: digest of the syntax tree}, the YAML names in their
    strings)."""
    cfg = Path(cfg).resolve()
    root = cfg.parent
    digests, yaml_names, todo = {}, set(), [cfg]
    while todo:
        path = todo.pop()
        if path in digests:
            continue
        digest, imports, names = _parse(path)
        digests[path] = digest
        yaml_names.update(names)
        for level, name in imports:
            todo += [f for f in _module_files(root, path.parent, level, name) if f not in digests]
    return digests, yaml_names


def parameter_files(cfg, yaml_names):
    """The YAML files under the config's directory whose path ends with one of
    ``yaml_names``, except those in $ANALYSIS_STORE, hidden directories and the files the
    tasks write."""
    root = Path(cfg).resolve().parent
    store = os.environ.get("ANALYSIS_STORE")
    store = Path(store).resolve() if store else None
    found = []
    for directory, subdirs, files in os.walk(root):
        here = Path(directory)
        subdirs[:] = sorted(
            d for d in subdirs
            if not d.startswith(".") and d != "__pycache__" and (store is None or (here / d).resolve() != store)
        )
        for f in sorted(files):
            if not f.endswith(PARAMETER_SUFFIXES) or f in SKIPPED_NAMES:
                continue
            relative = (here / f).relative_to(root).as_posix()
            if any(relative.endswith(name) for name in yaml_names):
                found.append(here / f)
    return found


def sources_hash(cfg):
    """The hash of the configuration ``cfg`` (see the module's docstring)."""
    root = Path(cfg).resolve().parent
    digest = hashlib.sha256(f"pocket_coffea {pocket_coffea.__version__}\n".encode())
    trees, yaml_names = python_sources(cfg)
    for path, tree_digest in sorted(trees.items()):
        digest.update(f"{path.relative_to(root)} {tree_digest}\n".encode())
    for path in parameter_files(cfg, yaml_names):
        with open(path, "rb") as f:
            content = hashlib.sha256(f.read()).hexdigest()
        digest.update(f"{path.relative_to(root)} {content}\n".encode())
    return digest.hexdigest()[:HASH_LENGTH]
