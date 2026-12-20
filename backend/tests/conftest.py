"""Test setup: a throw-away database and model folder, and import paths for backend, agent and helpers."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
for p in (BACKEND, os.path.join(os.path.dirname(BACKEND), "agent"), HERE):
    sys.path.insert(0, p)
TMP = tempfile.mkdtemp()
os.environ["KD_DB"] = os.path.join(TMP, "test.db")
os.environ["KD_MODELS"] = os.path.join(TMP, "models")
