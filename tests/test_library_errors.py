"""The functions that other code calls raise an exception; only the commands turn it into an exit status."""
import pytest
from click.testing import CliRunner

from pocket_coffea.scripts import merge_outputs as merge
from pocket_coffea.scripts import runner
from pocket_coffea.utils.logging import try_and_log_error


@pytest.mark.parametrize("inputs, options, command_options, message", [
    ([], {}, [], "No input files"),
    ([], {"replace": True}, ["--replace"], "--replace only works"),
    (["a.coffea"], {"replace": True}, ["--replace"], "--replace needs a base file"),
    (["a.coffea"], {"outputfile": None}, None, "Need to specify outputfile"),
    (["a.coffea"], {"outputfile": "exists.coffea"}, None, "exists.coffea already exists"),
])
def test_merge_outputs_errors(inputs, options, command_options, message, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "exists.coffea").touch()
    arguments = {"outputfile": "merged.coffea", **options}
    with pytest.raises(Exception, match=message):
        merge.merge_outputs(inputs, **arguments)

    output_option = ["-o", arguments["outputfile"]] if arguments["outputfile"] else []
    result = CliRunner().invoke(merge.main, inputs + output_option + (command_options or []))
    assert result.exit_code == 1
    assert message in result.output and "Traceback" not in result.output
    assert not (tmp_path / "merged.coffea").exists()


def test_run_into_an_existing_jobs_directory(tmp_path, monkeypatch):
    """The refusal of the manual-job executor is one line and exit status 1 for the user."""
    class FakeConfig:
        loaded = False
        filesets = {"A": {"files": ["f.root"], "metadata": {"year": "2018", "sample": "A", "nevents": "10"}}}

        def load_datasets(self):
            pass

        def set_filesets_manually(self, filesets):
            self.filesets = filesets

    monkeypatch.setattr(runner, "load_config", lambda *args, **kwargs: FakeConfig())
    (tmp_path / "job").mkdir()
    result = CliRunner().invoke(runner.run, ["--cfg", "config.py", "-o", str(tmp_path), "-e", "condor@lxplus",
                                             "--ignore-grid-certificate"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), result.exception
    assert f"Jobs directory {tmp_path / 'job'} already exists" in result.output.replace("\n", "")


@pytest.mark.parametrize("answer", ["n", "y"])
def test_desy_submission_refused_on_the_terminal(answer, tmp_path, monkeypatch):
    pytest.importorskip("parsl")
    from pocket_coffea.executors import executors_DESY_NAF as desy

    class Continued(Exception):
        pass

    def load(config):
        raise Continued

    monkeypatch.setattr("builtins.input", lambda *args: answer)
    monkeypatch.setattr(desy.parsl, "load", load)
    monkeypatch.setattr(desy.ParslCondorExecutorFactory, "setup_proxyfile",
                        lambda self: setattr(self, "x509_path", "/afs/desy.de/user/proxy"))
    monkeypatch.setattr(desy.ParslCondorExecutorFactory, "get_worker_env", lambda self: [])
    options = {"walltime": "12:00:00", "ignore-grid-certificate": False, "scaleout": 1, "disk-per-worker": "4GB",
               "retries": 0}
    with pytest.raises(RuntimeError if answer == "n" else Continued):
        desy.ParslCondorExecutorFactory(options, str(tmp_path))


def test_logged_error_is_raised_again(tmp_path):
    error_file = tmp_path / "error" / "run.err"

    def fail():
        raise OSError("Operation expired")

    with pytest.raises(OSError, match="Operation expired"):
        try_and_log_error(str(error_file), exit_on_error=True)(fail)()
    assert "Operation expired" in error_file.read_text()
    assert try_and_log_error(str(error_file), exit_on_error=False)(fail)() is None
