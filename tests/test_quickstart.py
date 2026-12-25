"""The quick start works in an empty folder, as after `pip install`, and never starts anything on a dry run."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def run(script, *args, cwd):
    result = subprocess.run([sys.executable, str(ROOT / script), *args], cwd=cwd, capture_output=True, timeout=60,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8", "TELEGRAFPY_LOG_FILE": str(cwd / "log")})
    return result.returncode, result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")


def test_dry_run_creates_a_valid_configuration_and_starts_nothing(tmp_path):
    code, out = run("quickstart.py", "--dry-run", cwd=tmp_path)
    assert code == 0 and "Nothing was started" in out and "Inputs:      2" in out, out
    (tmp_path / "telegrafpy.toml").write_text("[global]\ninterval = 5\n[inputs.nonsense]\n")
    for script, args in (("quickstart.py", ["--dry-run"]), ("validate_config.py", ["telegrafpy.toml"])):
        code, out = run(script, *args, cwd=tmp_path)
        assert code == 1 and "unknown plugin type" in out, out  # and the file was not overwritten
