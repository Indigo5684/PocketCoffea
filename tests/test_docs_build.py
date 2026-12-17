import os
import subprocess
import sys
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"


def test_docs_build_without_warnings(tmp_path):
    # Needs the `docs` extra; the API reference pages are generated into docs/modules.
    pytest.importorskip("sphinx")
    pytest.importorskip("myst_parser")
    pytest.importorskip("sphinx_book_theme")
    result = subprocess.run(
        [sys.executable, "-m", "sphinx", "-b", "html", "-q", "-W", "--keep-going",
         str(DOCS), str(tmp_path / "html")],
        capture_output=True, text=True,
        env={**os.environ, "LC_ALL": "C", "LANG": "C"},
    )
    assert result.returncode == 0, result.stderr[-5000:]
