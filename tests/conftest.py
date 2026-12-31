"""Run every test against a throwaway folder holding the made-up profile, never real data."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_tmp = Path(tempfile.mkdtemp(prefix="jobagent-test-"))
shutil.copytree(ROOT / "examples" / "profile", _tmp / "profile")
(_tmp / "logs").mkdir()
os.environ["JOBAGENT_DATA"] = str(_tmp)
sys.path.insert(0, str(ROOT))


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_tmp, ignore_errors=True)
