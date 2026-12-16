"""Checks that statements and examples of the documentation under docs/ agree with the code.

Each test reads the page it checks, so that a later change of the code or of the page
that makes them disagree again fails here.
"""
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"


def read_page(name):
    return (DOCS / name).read_text()


def test_documented_default_calibrator_sequence_matches_code():
    from pocket_coffea.lib.calibrators.common import default_calibrators_sequence

    names = [c.__name__ for c in default_calibrators_sequence]
    page = read_page("calibrators.md")
    match = re.search(r"`default_calibrators_sequence` runs these in the order `\[([^\]]*)\]`", page)
    assert match, "the calibrators page no longer states the default order"
    assert [n.strip() for n in match.group(1).split(",")] == names

    conf = read_page("configuration.md")
    block = re.search(r"default_calibrators_sequence = \[(.*?)\]", conf, re.S)
    assert [n.strip() for n in block.group(1).split(",") if n.strip()] == names


def _year_group(year):
    if year.startswith("20") and int(year[:4]) >= 2022:
        return "run3"
    return "v15" if year.endswith("_v15") else "v9"


def test_lepton_calibrator_year_table_matches_parameters():
    import yaml

    params = yaml.safe_load(
        (DOCS.parent / "pocket_coffea/parameters/lepton_scale_factors.yaml").read_text()
    )["lepton_scale_factors"]
    switches = {
        "ElectronsScaleCalibrator": params["electron_sf"]["scale_and_smearing"]["apply"],
        "MuonsCalibrator": params["muon_sf"]["scale_and_resolution"]["apply"],
        "MuonsRochesterCalibrator": params["muon_sf"]["rochester"]["apply"],
    }
    page = read_page("calibrators.md")
    for calibrator, apply in switches.items():
        row = re.search(rf"^\| `{calibrator}` \|[^|]*\|([^|]*)\|([^|]*)\|([^|]*)\|$", page, re.M)
        assert row, f"no row for {calibrator}"
        documented = dict(zip(["v9", "v15", "run3"], [c.strip() for c in row.groups()]))
        for year, on in apply.items():
            assert documented[_year_group(year)] == ("on" if on else "off"), (calibrator, year)


def _code_block_after(page, marker):
    text = read_page(page)
    start = text.index(marker)
    block = re.search(r"```python[ \t]*\n(.*?)```", text[start:], re.S)
    return block.group(1)


def test_custom_weight_example_runs_and_keeps_its_weight_in_shape_passes():
    import numpy as np

    from pocket_coffea.lib.weights.weights import WeightDataMultiVariation

    code = _code_block_after("configuration.md", "WeightWrapper](pocket_coffea")
    sf = {"nominal": np.full(3, 1.2), "up_stat": np.full(3, 1.3), "down_stat": np.full(3, 1.1)}

    class _SF:
        @staticmethod
        def compute(sf_file, events):
            return sf

    namespace = {"sf_function": _SF}
    exec(code, namespace)  # conftest restores the weight registry after the test
    params = {"top_sf": {"json_file": "x.json",
                         "variations": {"names": ["stat"], "up": ["up_stat"], "down": ["down_stat"]}}}
    weight = namespace["CustomTopSF"](params, metadata={})
    assert weight.variations == ["stat"]

    nominal = weight.compute(events=None, size=3, shape_variation="nominal")
    assert isinstance(nominal, WeightDataMultiVariation)
    assert list(nominal.up[0]) == [1.3] * 3

    # In a shape-variation pass the nominal weight must still be the scale factor
    shifted = weight.compute(events=None, size=3, shape_variation="JES_TotalUp")
    assert list(shifted.nominal) == [1.2] * 3


def test_configuration_example_imports_resolve():
    code = _code_block_after("configuration.md", "A full simplified example is available")
    imports = [line for line in code.splitlines() if line.startswith("from pocket_coffea")]
    namespace = {}
    exec("\n".join(imports), namespace)
    for name in ["ColOut", "StandardSelection", "CartesianSelection", "MultiCut", "get_nObj_eq",
                 "Axis", "HistConf", "default_calibrators_sequence"]:
        assert name in namespace, name


def test_categorization_snippets_build_selections():
    from pocket_coffea.lib.categorization import CartesianSelection, StandardSelection

    namespace = {}
    exec(
        "from pocket_coffea.lib.cut_functions import get_nBtagEq, get_nObj_eq, get_nObj_min\n"
        "from pocket_coffea.lib.categorization import StandardSelection, CartesianSelection, MultiCut\n"
        "from pocket_coffea.parameters.cuts import passthrough\n",
        namespace,
    )
    for marker, cls in [("- **StandardSelection**:", StandardSelection),
                        ("- **CartesianSelection**:", CartesianSelection)]:
        code = _code_block_after("configuration.md", marker)
        local = dict(namespace)
        exec("\n".join(line[4:] for line in code.splitlines()), local)
        assert isinstance(local["categories"], cls)


def test_workflow_options_table_lists_the_keys_the_base_processor_reads():
    source = (DOCS.parent / "pocket_coffea/workflows/base.py").read_text()
    read_keys = set(re.findall(r"workflow_options(?:\.get\(|\[)[\"'](\w+)[\"']", source))
    page = read_page("configuration.md")
    documented = set(re.findall(r"^\| `(\w+)` \| [^|]+ \| [^|]+ \|$", page, re.M))
    assert read_keys, "no workflow option found in base.py"
    assert read_keys <= documented, read_keys - documented


def test_shape_variation_examples_use_calibrator_names():
    from pocket_coffea.lib.calibrators.calibrator import Calibrator
    import pocket_coffea.lib.calibrators.common.common  # noqa: F401  (registers the calibrators)

    def all_subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from all_subclasses(sub)

    names = {c.name for c in all_subclasses(Calibrator)}
    page = read_page("configuration.md")
    found = []
    for match in re.finditer(r'"shape": \{', page):
        window = page[match.end(): match.end() + 600]
        for lst in re.findall(r'"inclusive": \[([^\]]*)\]', window):
            found += re.findall(r'"(\w+)"', lst)
    assert found, "no shape-variation example found"
    assert set(found) <= names, set(found) - names


def _yaml_block_after(page, marker):
    text = read_page(page)
    start = text.index(marker)
    return re.search(r"```yaml[ \t]*\n(.*?)```", text[start:], re.S).group(1)


@pytest.fixture(scope="module")
def default_parameters():
    from pocket_coffea.parameters import defaults

    try:
        return defaults.get_default_parameters()
    except FileNotFoundError as err:  # the defaults read /cvmfs/cms-griddata.cern.ch
        pytest.skip(f"default parameters not available: {err}")


@pytest.mark.parametrize("page, marker", [
    ("recipes.md", "The user can also enable only some of the variations"),
    ("calibrators.md", "Example for jet calibration:"),
])
def test_jet_variation_yaml_examples_follow_jet_type_then_year(default_parameters, page, marker):
    from omegaconf import OmegaConf

    block = OmegaConf.create(_yaml_block_after(page, marker))
    variations = block.jets_calibration.variations
    merged = OmegaConf.merge(default_parameters, {"jets_calibration": {"variations": variations}})
    jet_types = set(default_parameters.jets_calibration.jet_types.keys())
    assert set(merged.jets_calibration.variations.keys()) <= jet_types
    for jet_type, by_year in variations.items():
        for year, names in by_year.items():
            assert list(merged.jets_calibration.variations[jet_type][year]) == list(names)


def test_parameters_cross_reference_example_resolves(default_parameters):
    from omegaconf import OmegaConf

    block = OmegaConf.create(_yaml_block_after("parameters.md", "helps removing a lot of repetition"))
    merged = OmegaConf.merge(default_parameters, block)
    OmegaConf.to_container(merged.jets_calibration, resolve=True)


def test_met_recalibration_recipe_uses_the_keys_of_met_calibrator(default_parameters):
    from omegaconf import OmegaConf

    block = OmegaConf.create(_yaml_block_after("recipes.md", "#### MET Recalibration"))
    assert "met_calibration" in block
    for year, cfg in block.met_calibration.items():
        assert set(cfg.keys()) <= set(default_parameters.met_calibration[year].keys())


def test_configuration_page_lists_every_common_weight():
    from pocket_coffea.lib.weights.common.common import common_weights

    page = read_page("configuration.md")
    start = page.index("The weights of `common_weights`")
    section = page[start: page.index("### On-the-flight custom weights")]
    documented = set(re.findall(r"\*\*(\w+)\*\*", section))
    assert {w.name for w in common_weights} <= documented, {w.name for w in common_weights} - documented


def test_parameters_page_snippets_run(default_parameters):
    from pocket_coffea.parameters import defaults

    page = read_page("parameters.md")
    get_call = re.search(r"default_parameters = defaults\.get_default_parameters\((.*?)\n\)\n", page, re.S).group(1)
    exec(f"defaults.get_default_parameters({get_call}\n)", {"defaults": defaults})

    exec(_code_block_after("parameters.md", "The most direct way to modify parameters"), {})


def test_pinned_tag_example_output_and_override(default_parameters):
    from omegaconf import OmegaConf

    page = read_page("parameters.md")
    shown = re.search(r"#   '2022_preEE': \{\n#     'file': '([^']+)'", page).group(1)
    assert default_parameters.jet_scale_factors.btagSF["2022_preEE"].file == shown

    override = OmegaConf.create(_yaml_block_after("parameters.md", "To use another tag for a pinned file"))
    merged = OmegaConf.merge(default_parameters, override)
    tag = re.search(r",(\d{4}-\d{2}-\d{2})\}", page[page.index("To use another tag for a pinned file"):]).group(1)
    assert f"/{tag}/" in merged.jet_scale_factors.btagSF["2022_preEE"].file


def _click_option_names(command):
    names = set()
    for param in command.params:
        names.update(param.opts)
        names.update(param.secondary_opts)
    return names


def _options_on_page(page, command_name):
    """Every --long-option written on a line of the page that names the command, or in a list item."""
    found = set()
    for line in read_page(page).splitlines():
        if command_name in line or line.lstrip().startswith("- `--"):
            found.update(re.findall(r"(?<![\w-])(--[a-zA-Z][\w-]*)", line))
    return found


def test_plots_page_options_exist():
    from pocket_coffea.scripts.plot.make_plots import make_plots

    known = _click_option_names(make_plots) | {"--help"}
    used = _options_on_page("plots.md", "make-plots")
    assert used, "no option found on the plots page"
    assert used <= known, used - known


def test_plots_page_style_example_is_valid_yaml():
    from omegaconf import OmegaConf

    conf = OmegaConf.create(_yaml_block_after("plots.md", "The structure of the additional `.yaml` config file"))
    assert conf.plotting_style.rescale_samples.ttbar == 1.12


def _shell_commands(page, command):
    """The command lines of the page's bash blocks that start with `command`, joined over backslashes."""
    commands = []
    for block in re.findall(r"```bash[ \t]*\n(.*?)```", read_page(page), re.S):
        joined = re.sub(r"\\\n\s*", " ", block)
        for line in joined.splitlines():
            line = line.strip()
            if line.startswith(command):
                commands.append(line)
    return commands


def test_plot_cutflow_commands_parse():
    import shlex

    from pocket_coffea.scripts.plot.plot_cutflow import plot_cutflow

    commands = _shell_commands("cutflow_plots.md", "plot-cutflow")
    assert commands
    for line in commands:
        args = shlex.split(line)[1:]
        # make_context parses the options without running the command
        plot_cutflow.make_context("plot-cutflow", args)


def test_statistical_analysis_page_lists_every_datacard_argument():
    import inspect

    from pocket_coffea.utils.stat.combine import Datacard

    page = read_page("statistical_analysis.md")
    documented = set(re.findall(r"^\| `(\w+)`", page, re.M))
    arguments = set(inspect.signature(Datacard.__init__).parameters) - {"self"}
    assert arguments - documented == set()
    # the shape-only section is part of the page, not an HTML comment
    assert "<!-- ### Shape-only" not in page
    for helper in ("add_norm_variation", "add_binwise_variation", "rescale_histograms"):
        assert helper in page


def test_running_page_names_group_outputs_per_period():
    page = read_page("running.md")
    section = page[page.index("### Process datasets separately and group samples"):page.index("### Resubmit failed jobs")]
    assert "output_<group>_<year>.coffea" in section
    assert "output_signal.coffea" not in section


def _heading_slugs(page):
    """The anchors MyST generates for the headings of a page (myst_heading_anchors)."""
    text = re.sub(r"```.*?```", "", read_page(page), flags=re.S)
    slugs = set()
    for heading in re.findall(r"^#{1,5} +(.+?)\s*$", text, re.M):
        heading = heading.replace("`", "").lower()
        slugs.add(re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", heading)))
        # docutils also gives the section an id with runs of other characters collapsed
        slugs.add(re.sub(r"[^a-z0-9]+", "-", heading).strip("-"))
    explicit = re.findall(r"^\((.+?)\)=\s*$", text, re.M)
    return slugs | set(explicit)


def test_docs_heading_links_resolve():
    conf = (DOCS / "conf.py").read_text()
    assert re.search(r"^myst_heading_anchors = 5$", conf, re.M)
    broken = []
    for path in sorted(DOCS.glob("*.md")):
        text = re.sub(r"```.*?```", "", path.read_text(), flags=re.S)
        for target_page, anchor in re.findall(r"\]\((?:\./)?([\w-]*\.md)?#([^)\s]+)\)", text):
            target = target_page or path.name
            if not (DOCS / target).exists():
                continue
            if anchor not in _heading_slugs(target):
                broken.append(f"{path.name} -> {target}#{anchor}")
    assert broken == []


def test_docs_use_only_known_admonitions():
    unknown = [p.name for p in DOCS.glob("*.md") if re.search(r"^\s*:{3,}\{alert\}", p.read_text(), re.M)]
    assert unknown == []


def test_every_page_is_in_the_index_toctree():
    toctree = re.search(r"```\{toctree\}(.*?)```", read_page("index.md"), re.S).group(1)
    listed = set(re.findall(r"^([\w-]+\.md)$", toctree, re.M))
    # contributing.md is copied from .github/CONTRIBUTING.md by conf.py during the build
    pages = {p.name for p in DOCS.glob("*.md")} | {"contributing.md"}
    assert pages - listed - {"index.md"} == set()


def test_api_page_lists_every_subpackage():
    package = DOCS.parent / "pocket_coffea"
    listed = re.findall(r"^ +modules/pocket_coffea\.(\w+)$", read_page("api.rst"), re.M)
    assert listed == sorted(p.parent.name for p in package.glob("*/__init__.py"))
    # conf.py drops the page of the top-level package, where a public module at that level would be documented
    assert [p.name for p in package.glob("*.py") if not p.name.startswith("_")] == []


def test_recipes_page_has_no_repeated_section():
    headings = re.findall(r"^#{2,4} .+$", re.sub(r"```.*?```", "", read_page("recipes.md"), flags=re.S), re.M)
    repeated = {h for h in headings if headings.count(h) > 1}
    assert repeated == set()


def test_running_page_run_options_match_defaults():
    import yaml

    defaults = yaml.safe_load((DOCS.parent / "pocket_coffea" / "parameters" / "executor_options_defaults.yaml").read_text())
    shown = yaml.safe_load(_yaml_block_after("running.md", "For example (the `general` and `dask@lxplus` sections):"))
    for section, options in shown.items():
        assert options == defaults[section], section


def test_running_page_help_lists_every_command_and_run_option():
    from pocket_coffea.__main__ import cli
    from pocket_coffea.scripts.runner import run

    page = read_page("running.md")
    top = page[page.index("$> pocket-coffea --help"):]
    top = top[:top.index("```")]
    assert set(cli.commands) <= set(re.findall(r"^  ([\w-]+)", top.split("Commands:")[1], re.M))
    assert "--version BOOLEAN" not in top
    run_help = page[page.index("$> pocket-coffea run --help"):]
    run_help = run_help[:run_help.index("```")]
    for param in run.params:
        for opt in param.opts:
            assert opt in run_help, opt


def test_datasets_page_build_datasets_options_exist():
    from pocket_coffea.scripts.dataset.build_datasets import build_datasets

    options = {opt for param in build_datasets.params for opt in param.opts} | {"-h", "--help"}
    page = read_page("datasets.md")
    used = set()
    for line in _shell_commands("datasets.md", "pocket-coffea build-datasets"):
        used |= set(re.findall(r"(?<!\S)(--?[a-zA-Z][\w-]*)", line))
    # options named in the text, as `-x/--long` or `--long`
    used |= set(re.findall(r"`(--?[a-z][\w-]*)", page))
    assert used - options == set()
    assert "-p 8" not in page


def test_performance_page_profiling_command_runs(tmp_path):
    import shlex
    import subprocess
    import sys

    page = read_page("performance.rst")
    commands = [line.strip() for line in page.splitlines() if "-m cProfile" in line]
    assert len(commands) == 1
    args = shlex.split(commands[0])
    assert args[:2] == ["python", "-m"]
    assert "scripts/runner.py" not in page
    profile = tmp_path / "output.prof"
    run_args = args[args.index("run") + 1:]
    assert "-o" in run_args
    # The page's command up to the run options, asking for the help only
    command = [sys.executable] + args[1:args.index("run") + 1] + ["--help"]
    command[command.index("profiling/output.prof")] = str(profile)
    result = subprocess.run(command, capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    assert profile.exists()


def _apptainer_shell_commands(page):
    import shlex

    commands = []
    for block in re.findall(r"```bash[ \t]*\n(.*?)```", read_page(page), re.S):
        joined = re.sub(r"\\\n", " ", block)
        commands += [shlex.split(line) for line in joined.splitlines() if line.strip().startswith("apptainer shell")]
    return commands


@pytest.mark.parametrize("page", ["installation.md", "analysis_example.md"])
def test_apptainer_shell_commands_bind_cvmfs_and_name_the_image(page):
    commands = _apptainer_shell_commands(page)
    assert commands
    for args in commands:
        # a backslash before a space makes " -B" one argument
        assert all(a == a.strip() for a in args), args
        binds = [args[i + 1] for i, a in enumerate(args) if a == "-B"]
        # the default parameters read /cvmfs/cms-griddata.cern.ch
        assert "/cvmfs" in binds, binds
        # every -B has a path, and the image is the last argument of the same command
        assert all(b.startswith(("/", "$")) for b in binds), binds
        assert args[-1].startswith("/cvmfs/unpacked.cern.ch/"), args


def test_skim_recipe_merges_job_outputs_with_jobs_config():
    import shlex

    from pocket_coffea.scripts import merge_outputs

    commands = _shell_commands("recipes.md", "pocket-coffea merge-outputs")
    assert commands
    for line in commands:
        args = shlex.split(line)[2:]
        ctx = merge_outputs.main.make_context("merge-outputs", args)
        # the job outputs are postprocessed, which -jc does and an explicit-file merge does not
        assert ctx.params["jobs_config"] and not ctx.params["inputfiles"]
    page = read_page("recipes.md")
    assert "dataset_definition_file.json" not in page
    assert "merge-outputs output/output_job_*.coffea" not in read_page("running.md")


def test_running_page_run_commands_give_the_output_dir():
    import shlex

    from pocket_coffea.scripts.runner import run

    page = re.sub(r"```.*?```", "", read_page("running.md"), flags=re.S)
    commands = [c.strip("`") for c in re.findall(r"`pocket-coffea run --cfg [^`]*`", page)]
    commands += [line.lstrip("$> ").strip() for line in _shell_commands("running.md", "$ pocket-coffea run")]
    commands += _shell_commands("running.md", "pocket-coffea run")
    assert commands
    for line in commands:
        args = shlex.split(line)[2:]
        if "--help" in args or "--fileset" in args:
            continue
        run.make_context("run", args)  # raises when -o is missing


def test_custom_executor_example_loads_from_its_path(tmp_path):
    from pocket_coffea.utils.utils import path_import

    code = _code_block_after("running.md", "The factory returns an instance of a Executor that is passed to the coffea Runner.")
    assert "def get_executor_factory" in code
    module_file = tmp_path / "my_custom_executor.py"
    module_file.write_text(code)
    module = path_import(str(module_file))  # how the runner loads --executor-custom-setup
    import yaml

    defaults = yaml.safe_load((DOCS.parent / "pocket_coffea" / "parameters" / "executor_options_defaults.yaml").read_text())
    run_options = {**defaults["general"], "ignore-grid-certificate": True}
    factory = module.get_executor_factory("iterative", run_options=run_options, outputdir=str(tmp_path))
    assert factory is not None


def test_onnx_recipe_keeps_the_dask_lxplus_executor():
    import shlex

    from pocket_coffea.scripts.runner import run

    commands = [c for c in _shell_commands("recipes.md", "pocket-coffea run") if "--executor-custom-setup" in c]
    assert commands
    for line in commands:
        params = run.make_context("run", shlex.split(line)[2:]).params
        # the executor name selects the default run options the lxplus factory needs
        assert params["executor"] == "dask@lxplus"
    assert "not installed in the singularity container" not in read_page("recipes.md")


def test_met_xy_recipe_call_matches_the_signature():
    import ast
    import inspect

    from pocket_coffea.lib.jets import met_xy_correction

    code = _code_block_after("recipes.md", "these corrections can be applied using the `met_xy_correction()` function")
    call = next(n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "met_xy_correction")
    inspect.signature(met_xy_correction).bind(*call.args)


def test_law_page_lists_the_datacard_module_and_stat_config_names():
    page = read_page("law_tasks.md")
    modules = re.search(r"^\[modules\](.*?)```", page, re.S | re.M).group(1)
    assert "pocket_coffea.law_tasks.tasks.datacard" in modules
    for name in ("`processes`", "`systematics`", "`data_processes`"):
        assert name in page
    assert "datasets_definition.json" not in page


@pytest.mark.parametrize("command", ["build-datasets", "make-plots"])
def test_analysis_example_help_lists_every_option(command):
    from pocket_coffea.__main__ import cli

    page = read_page("analysis_example.md")
    start = page.index(f"$ pocket-coffea {command} --help")
    help_text = page[start:page.index("```", start)]
    for param in cli.commands[command].params:
        for opt in param.opts:
            assert re.search(rf"(?<![\w-]){re.escape(opt)}(?![\w-])", help_text), opt
