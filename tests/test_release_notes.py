"""Release metadata integration tests with disposable Git histories."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest


RELEASE_SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "release_notes.py"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.email", "release-test@example.invalid")
    git(tmp_path, "config", "user.name", "Release Test")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "tag.gpgSign", "false")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n')
    git(tmp_path, "add", "pyproject.toml")
    git(tmp_path, "commit", "-m", "chore: create project")
    git(tmp_path, "switch", "-c", "feat/release-notes")
    notes = tmp_path / ".github" / "release-notes"
    notes.mkdir(parents=True)
    shutil.copyfile(RELEASE_SCRIPT, notes.parent / RELEASE_SCRIPT.name)
    (notes / "spotify.md").write_text(
        "# Better Shazam to Spotify playlist imports\n\nImport a Shazam CSV into Spotify.\n",
        encoding="utf-8",
    )
    git(tmp_path, "add", ".github")
    git(tmp_path, "commit", "-m", "feat: improve Spotify imports")
    git(tmp_path, "switch", "main")
    git(tmp_path, "merge", "--no-ff", "-m", "feat: introduce automated releases", "feat/release-notes")
    return tmp_path


def metadata(repo, revision="HEAD"):
    body, output = repo / "notes.out", repo / "metadata.out"
    output.unlink(missing_ok=True)
    subprocess.run(
        [sys.executable, str(RELEASE_SCRIPT), revision, "--notes", str(body), "--output", str(output)],
        cwd=repo, check=True,
    )
    values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    return values, body.read_text(encoding="utf-8")


def test_first_release_uses_project_version_and_curated_headline(repo):
    values, body = metadata(repo)
    assert values == {
        "tag": "v0.1.0",
        "title": "SongMirror v0.1.0 — Better Shazam to Spotify playlist imports",
        "previous_tag": "",
    }
    assert body.startswith("Import a Shazam CSV into Spotify.\n\n## Download and verify\n")
    assert "/releases/download/v0.1.0/songmirror-v0.1.0.tar.gz)" in body
    assert "/releases/download/v0.1.0/songmirror-v0.1.0.tar.gz.sigstore.json)" in body
    assert f"/blob/{git(repo, 'rev-parse', 'HEAD')}/docs/releases.md#verify-a-release)" in body
    install = body.split("## Install with Docker\n", 1)[1].split("## Update an existing installation", 1)[0]
    installer_root = "https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts"
    assert (
        f'```bash\nscript=$(curl -fsSL {installer_root}/install.sh) && sh -c "$script" sh 0.1.0\n```'
        in install
    )
    assert f"```powershell\n& ([scriptblock]::Create((irm {installer_root}/install.ps1))) 0.1.0\n```" in install
    assert "docker compose up -d --build" not in install
    assert "## Update an existing installation" in body and "docker compose up -d --pull always" in body


def test_versions_bump_automatically_and_require_a_mainline_major_request(repo):
    git(repo, "tag", "v0.1.0")
    git(repo, "commit", "--allow-empty", "-m", "fix(spotify): preserve album credits (#123)")
    patch_commit = git(repo, "rev-parse", "HEAD")
    assert metadata(repo)[0]["tag"] == "v0.1.1"
    git(repo, "switch", "-c", "feat/import-search")
    git(repo, "commit", "--allow-empty", "-m", "feat!: add album search", "-m", "Release-As: major")
    git(repo, "commit", "--allow-empty", "-m", "feat: filter recordings by venue")
    git(repo, "switch", "main")
    git(repo, "merge", "--no-ff", "-m", "Merge pull request #124", "-m", "feat: expand import search",
        "feat/import-search")
    assert metadata(repo)[0]["tag"] == "v0.2.0"
    git(repo, "tag", "v0.2.0")
    git(repo, "commit", "--allow-empty", "-m", "fix!: replace obsolete playlist identifiers",
        "-m", "BREAKING CHANGE: playlist identifiers have changed.")
    assert metadata(repo)[0]["tag"] == "v0.2.1"
    git(repo, "commit", "--allow-empty", "-m", "chore: request a major release", "-m", "Release-As: major")
    assert metadata(repo)[0]["tag"] == "v1.0.0"
    values, body = metadata(repo, patch_commit)
    assert values == {
        "tag": "v0.1.1",
        "title": "SongMirror v0.1.1 — Preserve album credits",
        "previous_tag": "v0.1.0",
    }
    assert "(#123)" not in body and "Shazam CSV" not in body
    assert "/releases/download/v0.1.1/songmirror-v0.1.1.tar.gz)" in body
    assert f"/blob/{patch_commit}/docs/docker-image.md)" in body
    assert 'sh -c "$script" sh 0.1.1\n' in body
    assert "install.ps1))) 0.1.1\n" in body
