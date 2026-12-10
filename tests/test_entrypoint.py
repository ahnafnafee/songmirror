"""#171: the docker entrypoint must fail loud and clear when the data
directory is not writable by the runtime user, instead of letting every
sync die with sqlite 'unable to open database file'."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = REPO_ROOT / "docker-entrypoint.sh"


@pytest.mark.skipif(os.name == "nt", reason="POSIX entrypoint")
def test_entrypoint_refuses_unwritable_data_dir(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    data_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)

    env = {
        **os.environ,
        "SONGMIRROR_DATA_DIR": str(data_dir),
        "SONGMIRROR_UID": "1000",
        "SONGMIRROR_GID": "1000",
    }
    try:
        result = subprocess.run(
            ["sh", str(ENTRYPOINT), "true"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
    finally:
        data_dir.chmod(stat.S_IRWXU)

    # A root test runner takes the chown+drop-privileges path instead,
    # which is also correct behaviour.
    if os.geteuid() == 0:
        assert "not writable" not in result.stderr
        return

    assert result.returncode == 1
    assert "not writable" in result.stderr
    assert str(data_dir) in result.stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX entrypoint")
def test_entrypoint_exists_and_is_executable():
    assert ENTRYPOINT.is_file()
    assert ENTRYPOINT.stat().st_mode & stat.S_IXUSR
