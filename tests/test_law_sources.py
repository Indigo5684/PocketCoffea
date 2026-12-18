"""A changed configuration makes the law tasks run again (law_tasks.sources): the Runner
writes under a directory named by the configuration's hash, PrepareJobs prepares again."""
import json

import pytest

law = pytest.importorskip("law")

import pocket_coffea  # noqa: E402
from pocket_coffea.law_tasks import sources  # noqa: E402
from pocket_coffea.law_tasks.tasks import runner as runner_task  # noqa: E402

CONFIG = '''"""An analysis."""
import os

from cuts import presel
from pocket_coffea.parameters import defaults

HERE = os.path.dirname(__file__)
parameters = defaults.merge_parameters_from_files({}, f"{HERE}/params/common.yaml")
cfg = {"preselections": [presel], "pt": 25}
'''


@pytest.fixture
def analysis(tmp_path, monkeypatch):
    directory = tmp_path / "analysis"
    (directory / "params").mkdir(parents=True)
    (directory / "config.py").write_text(CONFIG)
    (directory / "cuts.py").write_text("def presel(events):\n    return events.nJet > 2\n")
    (directory / "unused.py").write_text("x = 1\n")
    (directory / "params" / "common.yaml").write_text("jets: {pt: 25}\n")
    (directory / "params" / "plotting_style.yaml").write_text("colors: {}\n")
    monkeypatch.setenv("ANALYSIS_STORE", str(directory / "store"))
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    return directory


def digest(analysis):
    return sources.sources_hash(str(analysis / "config.py"))


def test_comments_docstrings_and_formatting_do_not_count(analysis):
    before = digest(analysis)
    text = CONFIG.replace('"""An analysis."""', '"""An analysis of Z to mumu."""')
    text = text.replace('"pt": 25}', '"pt":   25}  # the threshold')
    (analysis / "config.py").write_text(text)
    assert digest(analysis) == before


def test_a_changed_config_module_or_parameter_file_counts(analysis, monkeypatch):
    seen = {digest(analysis)}
    (analysis / "config.py").write_text(CONFIG.replace('"pt": 25', '"pt": 30'))
    seen.add(digest(analysis))
    (analysis / "cuts.py").write_text("def presel(events):\n    return events.nJet > 3\n")
    seen.add(digest(analysis))
    (analysis / "params" / "common.yaml").write_text("jets: {pt: 30}\n")
    seen.add(digest(analysis))
    monkeypatch.setattr(pocket_coffea, "__version__", "99.0.0")
    seen.add(digest(analysis))
    assert len(seen) == 5


def test_what_the_config_does_not_use_does_not_count(analysis):
    before = digest(analysis)
    (analysis / "unused.py").write_text("x = 2\n")  # not imported
    (analysis / "params" / "plotting_style.yaml").write_text("colors: {TT: red}\n")  # not named
    (analysis / "store" / "v1" / "Runner").mkdir(parents=True)  # the tasks' own outputs
    (analysis / "store" / "v1" / "Runner" / "common.yaml").write_text("written: 1\n")
    (analysis / "parameters_dump.yaml").write_text("written: 1\n")
    assert digest(analysis) == before


def test_imports_are_followed_into_packages_and_relative_imports(analysis):
    (analysis / "lib").mkdir()
    (analysis / "lib" / "__init__.py").write_text("")
    (analysis / "lib" / "objects.py").write_text("from .helpers import pt_cut\n")
    (analysis / "lib" / "helpers.py").write_text("pt_cut = 25\n")
    (analysis / "config.py").write_text(CONFIG + "from lib.objects import pt_cut\n")
    trees, _ = sources.python_sources(str(analysis / "config.py"))
    assert {p.name for p in trees} == {"config.py", "cuts.py", "__init__.py", "objects.py", "helpers.py"}
    before = digest(analysis)
    (analysis / "lib" / "helpers.py").write_text("pt_cut = 30\n")
    assert digest(analysis) != before


def runner(analysis):
    return runner_task.Runner(cfg=str(analysis / "config.py"), version="v1")


def test_the_runner_of_a_changed_config_writes_beside_the_earlier_output(analysis):
    first = runner(analysis).output()["coffea"].path
    assert f"/v1/Runner/src-{digest(analysis)}/" in first
    (analysis / "config.py").write_text(CONFIG + "# a comment\n")
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    assert runner(analysis).output()["coffea"].path == first
    (analysis / "cuts.py").write_text("def presel(events):\n    return events.nJet > 3\n")
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    second = runner(analysis).output()["coffea"].path
    assert second != first and second.rsplit("/src-", 1)[0] == first.rsplit("/src-", 1)[0]


def test_prepare_jobs_is_prepared_again_after_a_change(tmp_path, monkeypatch):
    from tests.test_law_jobs import FILESETS, RUN_OPTIONS, fake_loader
    from pocket_coffea.law_tasks.tasks import jobs as job_tasks

    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    monkeypatch.setattr(job_tasks, "load_analysis_config", fake_loader(FILESETS, RUN_OPTIONS))
    cfg = tmp_path / "config.py"
    cfg.write_text("cfg = 1\n")
    task = job_tasks.PrepareJobs(cfg=str(cfg), version="v1")
    assert not task.complete()
    task.run()
    record = json.loads(open(task.output()["jobs"].path).read())
    assert record["sources"] == sources.sources_hash(str(cfg)) and task.complete()
    cfg.write_text("cfg = 1  # a comment\n")
    assert task.complete()
    cfg.write_text("cfg = 2\n")
    assert not task.complete()
    task.run()
    assert task.complete()
    assert json.loads(open(task.output()["jobs"].path).read())["preparation"] != record["preparation"]
