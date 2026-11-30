"""Makes plugin/ importable as the package "nickeldrop" without its __init__.py, which needs calibre."""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if 'nickeldrop' not in sys.modules:
    package = types.ModuleType('nickeldrop')
    package.__path__ = [str(ROOT / 'plugin')]
    sys.modules['nickeldrop'] = package
