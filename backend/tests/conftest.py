"""Pytest configuration: isolate runtime state before the app is imported."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_TEST_ROOT = tempfile.mkdtemp(prefix="idp-tests-")
atexit.register(shutil.rmtree, _TEST_ROOT, True)

os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_ROOT}/idp.db"
os.environ["UPLOAD_DIR"] = f"{_TEST_ROOT}/uploads"
os.environ["EXPORT_DIR"] = f"{_TEST_ROOT}/exports"
os.environ["ENABLE_LAYOUTLM"] = "false"
os.environ["ENABLE_LAYOUTLM_CLASSIFIER"] = "false"
os.environ["ENABLE_SEMANTIC_SEARCH"] = "false"
os.environ["LOG_LEVEL"] = "ERROR"
