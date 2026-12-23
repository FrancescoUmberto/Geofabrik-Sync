"""Sphinx configuration. Build with ``make docs``."""

from importlib.metadata import version as package_version

project = "geosync"
author = "Umberto Francesco Carolini"
copyright = f"2026, {author}. Apache License 2.0"
release = package_version("geosync")

extensions = [
    "myst_parser",  # pages are written in Markdown
    "sphinx.ext.autodoc",  # the API reference comes from the docstrings
    "sphinx.ext.viewcode",
]
myst_enable_extensions = ["colon_fence"]
myst_heading_anchors = 3

autodoc_member_order = "bysource"
autodoc_typehints = "description"
autodoc_default_options = {"members": True, "undoc-members": True}

html_theme = "sphinx_rtd_theme"
html_title = f"geosync {release}"
exclude_patterns = ["_build"]
