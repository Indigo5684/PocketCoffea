"""The law tasks' progress lines (datasets reused, Profile's measures and suggestion,
the space the jobs need, HaddSkims' rounds) are shown: law sets a logger it has no
[logging] entry for to the level of its own, WARNING by default, which hid them."""
import subprocess
import sys

import pytest

pytest.importorskip("law")

SCRIPT = """
import law
law.logger.setup_logging()  # as `law run` does, before it imports the tasks
from pocket_coffea.law_tasks.tasks import jobs
jobs.logger.info("a progress line")
"""


def test_info_lines_are_shown(tmp_path):
    done = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, cwd=tmp_path,
                          env={**__import__("os").environ, "LAW_CONFIG_FILE": str(tmp_path / "law.cfg")})
    assert done.returncode == 0, done.stderr
    assert "a progress line" in done.stdout + done.stderr


def test_a_logging_entry_of_law_cfg_still_decides(tmp_path):
    (tmp_path / "law.cfg").write_text("[logging]\npocket_coffea.law_tasks.tasks.jobs: WARNING\n")
    done = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, cwd=tmp_path,
                          env={**__import__("os").environ, "LAW_CONFIG_FILE": str(tmp_path / "law.cfg")})
    assert done.returncode == 0, done.stderr
    assert "a progress line" not in done.stdout + done.stderr
