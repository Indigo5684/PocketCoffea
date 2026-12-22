"""`coffea.lumi_tools` is imported only when a golden JSON is applied to data (offline)."""
import json
import subprocess
import sys
from types import SimpleNamespace

import numpy as np

from pocket_coffea.lib.cut_functions import apply_golden_json


def test_workflow_import_does_not_import_lumi_tools():
    code = ("import sys, pocket_coffea.lib.cut_functions, pocket_coffea.workflows.base\n"
            "assert 'coffea.lumi_tools' not in sys.modules, 'coffea.lumi_tools was imported'")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]


def test_golden_json_selects_the_certified_lumisections(tmp_path):
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps({"1": [[1, 2]], "3": [[5, 5]]}))
    params = SimpleNamespace(lumi=SimpleNamespace(goldenJSON={"2022": str(golden)}))
    events = SimpleNamespace(run=np.array([1, 1, 1, 2, 3, 3], dtype=np.uint32),
                             luminosityBlock=np.array([1, 2, 3, 1, 5, 6], dtype=np.uint32))
    mask = apply_golden_json(events, None, "2022", params, "DATA", isMC=False)
    assert np.asarray(mask).tolist() == [True, True, False, False, True, False]


def test_golden_json_keeps_every_simulated_event():
    events = np.zeros(3)
    assert apply_golden_json(events, None, "2022", None, "DY", isMC=True).tolist() == [True] * 3
