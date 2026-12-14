import importlib.util
import sys
from types import ModuleType
from unittest.mock import MagicMock

# The services pin uvicorn 0.13.4, which needs click 7, but black in this venv needs click 8. The tests import the
# service main.py, which only imports names from uvicorn and never starts a server.
# The stand-in has only the top-level Config, Server and run. A test that needs more of uvicorn must install it.
if importlib.util.find_spec("uvicorn") is None:
    _uvicorn = ModuleType("uvicorn")
    _uvicorn.__dict__.update(Config=MagicMock(), Server=MagicMock(), run=MagicMock())
    sys.modules["uvicorn"] = _uvicorn
