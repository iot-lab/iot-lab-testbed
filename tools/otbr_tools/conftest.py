"""Tests of otbr_agent.py without root: iotlabsudo from tools/, prctl
stubbed when python3-prctl is not installed (only used by execuser as
root)."""

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

try:
    import prctl  # noqa: F401  pylint: disable=unused-import
except ImportError:
    sys.modules['prctl'] = types.ModuleType('prctl')
