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
