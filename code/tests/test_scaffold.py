"""Placeholder test so pytest is green on the empty scaffold.

This test will be replaced/expanded once real modules land. Until then it
asserts only that the test runner, import paths, and packaging are wired up.
"""

import importlib


def test_packages_importable():
    for pkg in (
        "data_gen",
        "ingestion",
        "transform",
        "forecasting",
        "insights",
        "api",
        "ui",
    ):
        assert importlib.import_module(pkg) is not None
