"""Registration of weight and calibrator classes when a file is loaded again."""
import importlib.util
import textwrap

import pytest

import pocket_coffea.lib.weights.common.common  # noqa: F401  (registers genWeight)
from pocket_coffea.lib.calibrators.calibrator import Calibrator
from pocket_coffea.lib.weights.weights import WeightWrapper
from pocket_coffea.utils.utils import path_import

WEIGHT_LAMBDA_FILE = '''
import numpy as np
from pocket_coffea.lib.weights.weights import WeightLambda
my_w = WeightLambda.wrap_func(name="{name}",
    function=lambda params, metadata, events, size, shape_variations: np.ones(size))
'''

WEIGHT_CLASS_FILE = '''
import numpy as np
from pocket_coffea.lib.weights.weights import WeightWrapper
class MyWeight(WeightWrapper):
    name = "{name}"
    def compute(self, events, size, shape_variation):
        return np.ones(size)
'''

CALIBRATOR_FILE = '''
from pocket_coffea.lib.calibrators.calibrator import Calibrator
class MyCalibrator(Calibrator):
    name = "{name}"
    def initialize(self, events):
        pass
    def calibrate(self, events, orig_colls, variation, already_applied_calibrators=None):
        return {{}}
'''


def _write(tmp_path, filename, template, name):
    path = tmp_path / filename
    path.write_text(textwrap.dedent(template.format(name=name)))
    return path


def _load(path, modname):
    spec = importlib.util.spec_from_file_location(modname, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("template", [WEIGHT_LAMBDA_FILE, WEIGHT_CLASS_FILE], ids=["wrap_func", "class"])
def test_weight_file_loaded_twice(tmp_path, template):
    path = _write(tmp_path, "my_weights.py", template, "qual029_weight")
    _load(path, "cfg_a")
    second = _load(path, "cfg_b")
    registered = WeightWrapper.weight_classes["qual029_weight"]
    assert registered in (getattr(second, "my_w", None), getattr(second, "MyWeight", None))


def test_calibrator_file_loaded_twice(tmp_path):
    path = _write(tmp_path, "my_calibrators.py", CALIBRATOR_FILE, "qual029_calibrator")
    _load(path, "cfg_a")
    second = _load(path, "cfg_b")
    assert Calibrator.calibrator_classes["qual029_calibrator"] is second.MyCalibrator


def test_config_loaded_twice_with_path_import(tmp_path):
    path = _write(tmp_path, "config.py", WEIGHT_LAMBDA_FILE, "qual029_config_weight")
    path_import(str(path))
    second = path_import(str(path))
    assert WeightWrapper.weight_classes["qual029_config_weight"] is second.my_w


@pytest.mark.parametrize("template", [WEIGHT_LAMBDA_FILE, WEIGHT_CLASS_FILE], ids=["wrap_func", "class"])
def test_library_weight_name_still_refused(tmp_path, template):
    path = _write(tmp_path, "clash.py", template, "genWeight")
    library_class = WeightWrapper.weight_classes["genWeight"]
    with pytest.raises(ValueError, match="genWeight already registered"):
        _load(path, "cfg_clash")
    assert WeightWrapper.weight_classes["genWeight"] is library_class


@pytest.mark.parametrize("template", [WEIGHT_LAMBDA_FILE, WEIGHT_CLASS_FILE], ids=["wrap_func", "class"])
def test_same_weight_name_in_two_files_refused(tmp_path, template):
    first = _write(tmp_path, "first.py", template, "qual029_twice")
    other = _write(tmp_path, "other.py", template, "qual029_twice")
    module = _load(first, "cfg_first")
    with pytest.raises(ValueError, match="qual029_twice already registered"):
        _load(other, "cfg_other")
    assert WeightWrapper.weight_classes["qual029_twice"] in (
        getattr(module, "my_w", None), getattr(module, "MyWeight", None))


def test_same_calibrator_name_in_two_files_refused(tmp_path):
    first = _write(tmp_path, "first_cal.py", CALIBRATOR_FILE, "qual029_cal_twice")
    other = _write(tmp_path, "other_cal.py", CALIBRATOR_FILE, "qual029_cal_twice")
    _load(first, "cfg_first")
    with pytest.raises(ValueError, match="qual029_cal_twice already registered"):
        _load(other, "cfg_other")


def test_two_classes_with_one_name_in_one_file_refused(tmp_path):
    path = tmp_path / "two.py"
    path.write_text(textwrap.dedent('''
        import numpy as np
        from pocket_coffea.lib.weights.weights import WeightLambda
        a = WeightLambda.wrap_func(name="qual029_same_file",
            function=lambda params, metadata, events, size, shape_variations: np.ones(size))
        b = WeightLambda.wrap_func(name="qual029_same_file",
            function=lambda params, metadata, events, size, shape_variations: np.zeros(size))
    '''))
    with pytest.raises(ValueError, match="qual029_same_file already registered"):
        _load(path, "cfg_two")
