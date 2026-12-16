# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

from __future__ import annotations

# Warning: do not change the path here. To use autodoc, you need to install the
# package first.
import datetime
import os
import shutil
import sys
from pathlib import Path


DIR = Path(__file__).parent.resolve()
BASEDIR = DIR.parent

sys.path.append(str(BASEDIR / "pocket_coffea"))


# -- Project information -----------------------------------------------------

project = "PocketCoffea"
copyright = f"2022-{datetime.date.today().year}"
author = "Davide Valsecchi, Matteo Marchegiani"


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.mathjax",
    "sphinx.ext.napoleon",
    "sphinx_copybutton",
    "sphinx_markdown_tables",
]

myst_enable_extensions = [
    "amsmath",
    "attrs_inline",
    "colon_fence",
    "deflist",
    "dollarmath",
    "fieldlist",
    "html_admonition",
    "html_image",
#    "linkify",
    "replacements",
    "smartquotes",
    "strikethrough",
    "substitution",
    "tasklist",
    # "sphinx_tippy"
]

# Add any paths that contain templates here, relative to this directory.
templates_path = []

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = ["_build", "**.ipynb_checkpoints", "Thumbs.db", ".DS_Store", ".env"]

myst_number_code_blocks = ["python"]

# Generate the anchors of headings down to level 5, for links like page.md#heading
myst_heading_anchors = 5

# Optional dependencies that are not installed in the documentation build
autodoc_mock_imports = ["lhapdf"]

# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = "sphinx_book_theme"

html_title = f"{project}"

# Read the Docs gives the canonical address of the version being built
html_baseurl = os.environ.get("READTHEDOCS_CANONICAL_URL", "")

html_theme_options = {
    "home_page_in_toc": True,
    "repository_url": "https://github.com/PocketCoffea/PocketCoffea",
    "use_repository_button": True,
    "use_issues_button": True,
    "use_edit_page_button": True,
}

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path: list[str] = []


def prepare(app):
    outer = BASEDIR / ".github"
    inner = DIR
    contributing = "CONTRIBUTING.md"
    shutil.copy(outer / contributing, inner / "contributing.md")


def run_apidoc(app):
    """Regenerate the API reference pages (docs/modules) from the package."""
    from sphinx.ext import apidoc

    modules = DIR / "modules"
    shutil.rmtree(modules, ignore_errors=True)
    package = BASEDIR / "pocket_coffea"
    apidoc.main([
        # api.rst lists the subpackages itself: no modules.rst
        "--no-toc",
        "-o", str(modules), str(package),
        # one-off script that reads a local file when imported
        str(package / "scripts" / "pileup_corrlib.py"),
        # scripts that run when imported
        str(package / "scripts" / "dataset" / "append_genweights.py"),
        str(package / "scripts" / "dataset" / "append_parents.py"),
        str(package / "scripts" / "plot" / "trigger_efficiency.py"),
        # modules that import modules which no longer exist
        str(package / "lib" / "reconstruction.py"),
        str(package / "lib" / "weights" / "test_weights_mechanism.py"),
        str(package / "workflows" / "sf_lepton_variations.py"),
    ])
    # ... and no page for the top-level package, which holds only the subpackages
    (modules / "pocket_coffea.rst").unlink()


def drop_luigi_docstrings(app, what, name, obj, options, lines):
    """Drop the luigi docstrings that the law tasks inherit.

    Every task parameter would show the docstring of luigi's Parameter class, and
    overrides of run/requires/output without a docstring show luigi's, which link
    to labels of luigi's own documentation.
    """
    if not name.startswith("pocket_coffea.law_tasks."):
        return
    try:
        import luigi
    except ImportError:
        return
    if isinstance(obj, luigi.Parameter) or (callable(obj) and getattr(obj, "__doc__", "") is None):
        lines.clear()


def clean_up(app, exception):
    inner = DIR
    os.unlink(inner / "contributing.md")


def setup(app):

    # Copy the file in
    app.connect("builder-inited", prepare)

    # Generate the API reference
    app.connect("builder-inited", run_apidoc)
    app.connect("autodoc-process-docstring", drop_luigi_docstrings)

    # Clean up the generated file
    app.connect("build-finished", clean_up)
