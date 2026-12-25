"""The app must import with nothing but requirements.txt installed (no Raspberry Pi needed)."""
import importlib

import pytest


@pytest.mark.parametrize("module", ["index", "api", "collector", "sensors.am2320"])
def test_module_imports(module):
    importlib.import_module(module)
