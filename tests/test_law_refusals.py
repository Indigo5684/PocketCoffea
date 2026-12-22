"""A refusal of a law task before anything runs is logged as its message, not a
traceback (pocket_coffea.law_tasks.refusals)."""
import logging

import pytest

law = pytest.importorskip("law")
import luigi  # noqa: E402

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks import refusals  # noqa: E402
from pocket_coffea.law_tasks.tasks.base import BaseTask  # noqa: E402


class AsksMemory(BaseTask):
    """Refuses a wrong --memory when law asks whether it is complete."""

    memory = luigi.Parameter(default="2GB")

    def complete(self):
        job_utils.size_in_mb(self.memory)
        return False

    def run(self):
        pass


class Breaks(BaseTask):
    """Fails with an error that is not a refusal: a bug."""

    def complete(self):
        return {}["missing"]

    def run(self):
        pass


class MadeWithMemory(BaseTask):
    """Refuses a wrong --memory when it is made from the command line."""

    memory = luigi.Parameter(default="2GB")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        job_utils.size_in_mb(self.memory)

    def run(self):
        pass


@pytest.fixture
def luigi_log(monkeypatch, tmp_path):
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path))
    monkeypatch.delenv(refusals.TRACEBACK_ENV, raising=False)
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Keep()
    log = logging.getLogger("luigi-interface")
    log.addHandler(handler)
    yield records
    log.removeHandler(handler)


def logged(records):
    return [(r.levelname, r.getMessage(), r.exc_info) for r in records if r.getMessage().startswith(("AsksMemory", "Breaks", "Will not", "Uncaught", "Not a memory"))]


def test_a_refusal_in_complete_is_its_message(luigi_log):
    assert not luigi.build([AsksMemory(memory="lots")], local_scheduler=True)
    [(level, message, exc_info)] = logged(luigi_log)
    assert level == "ERROR" and exc_info is None
    assert message.startswith("AsksMemory(version=, memory=lots) does not run: Not a memory size: 'lots'\n")
    assert "Traceback" not in message and refusals.TRACEBACK_ENV in message


def test_a_refusal_on_the_command_line_is_its_message(luigi_log):
    with pytest.raises(SystemExit):
        luigi.retcodes.run_with_retcodes(
            ["--module", __name__, "MadeWithMemory", "--memory", "lots", "--local-scheduler"]
        )
    [(level, message, exc_info)] = logged(luigi_log)
    assert (level, exc_info) == ("ERROR", None)
    assert message.startswith("Not a memory size: 'lots'\n")


def test_a_bug_keeps_its_traceback(luigi_log):
    assert not luigi.build([Breaks()], local_scheduler=True)
    [(_, message, _)] = logged(luigi_log)
    assert "Traceback" in message and "KeyError: 'missing'" in message


def test_the_traceback_can_be_kept(luigi_log, monkeypatch):
    monkeypatch.setenv(refusals.TRACEBACK_ENV, "1")
    assert not luigi.build([AsksMemory(memory="lots")], local_scheduler=True)
    [(_, message, _)] = logged(luigi_log)
    assert "Traceback" in message and "ValueError: Not a memory size" in message


def test_only_a_raise_in_pocket_coffea_is_a_refusal():
    def text(file, line, error):
        return f'Traceback (most recent call last):\n  File "{file}", line 3, in f\n    {line}\n{error}\n'

    ours = str(refusals.PACKAGE_DIR / "law_tasks" / "jobs.py")
    said = "ValueError: two\nlines"
    assert refusals.refusal(text(ours, "raise ValueError(", said)) == "two\nlines"
    assert refusals.refusal(text(ours, "int(value)", said)) is None
    assert refusals.refusal(text("/usr/lib/numpy.py", "raise ValueError(", said)) is None
    assert refusals.refusal(text(ours, "raise KeyError(x)", "KeyError: 'x'")) is None
