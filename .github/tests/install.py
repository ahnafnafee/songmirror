"""Exercise the homepage commands with an actual Linux container on each runner."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import re
import subprocess
import tempfile
import threading
from urllib.request import urlopen


REPO = Path(__file__).resolve().parents[2]
LATEST_IMAGE = "ghcr.io/ahnafnafee/songmirror:latest"
# A released image older than latest, available for both CPU architectures.
RELEASE = "0.2.5"
REVISION = "bfe0bed567f690b5293aa90154f4b475a469660b"
WINDOWS = os.name == "nt"
SHELL = ["pwsh", "-NoProfile", "-Command"] if WINDOWS else ["sh", "-c"]


def run(args, directory):
    print("+", " ".join(args), flush=True)
    subprocess.run(args, cwd=directory, check=True)


def docker_output(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def healthy():
    with urlopen("http://127.0.0.1:8888/health", timeout=10) as response:
        assert response.status == 200


def install_and_update(parent, install, update, *, pinned):
    parent.mkdir()
    directory = parent / "songmirror"
    try:
        run([*SHELL, install], parent)
        healthy()
        old_image = docker_output("inspect", "-f", "{{.Image}}", "songmirror")
        if pinned:
            label = '{{index .Config.Labels "org.opencontainers.image.revision"}}'
            revision = docker_output("image", "inspect", "-f", label, old_image)
            assert revision == REVISION, revision
            # Opt the older installation into latest before running the update.
            env = directory / ".env"
            text, count = re.subn(
                r"^SONGMIRROR_IMAGE=.+$", f"SONGMIRROR_IMAGE={LATEST_IMAGE}",
                env.read_text(), flags=re.MULTILINE,
            )
            assert count == 1
            env.write_text(text)
        run(["docker", "exec", "songmirror", "sh", "-c", "echo retained > /data/update-test"], directory)
        run([*SHELL, update], directory)
        healthy()
        assert docker_output("exec", "songmirror", "cat", "/data/update-test") == "retained"
        current = docker_output("inspect", "-f", "{{.Image}}", "songmirror")
        assert current == docker_output("image", "inspect", "-f", "{{.Id}}", LATEST_IMAGE)
        if pinned:
            assert old_image != current, "Expected the update to replace the old release image"
        print(f"{parent.name}: install and update healthy, persistent data retained", flush=True)
    except Exception:
        subprocess.run(["docker", "ps", "-a", "--filter", "name=songmirror"])
        raise
    finally:
        if (directory / "compose.yaml").exists():
            run(["docker", "compose", "down"], directory)


def main():
    # Read the same command text that the website displays.
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    quick_start = readme.split('<a id="quick-start"></a>', 1)[1]
    language = "powershell" if WINDOWS else "bash"
    install = re.search(rf"^```{language}\n([^\n]+)\n```", quick_start, re.M)[1]
    suffix = "ps1" if WINDOWS else "sh"
    script_name = f"install.{suffix}"
    url = re.search(
        rf"https://raw\.githubusercontent\.com/ahnafnafee/songmirror/[0-9a-f]{{40}}/scripts/install\.{suffix}\b",
        install,
    )[0]
    # A reviewed command must always point at the tested installer.
    with urlopen(url, timeout=30) as response:
        expected = (REPO / "scripts" / script_name).read_text(encoding="utf-8")
        assert response.read().decode("utf-8").replace("\r\n", "\n") == expected
    page = (REPO / "site/src/index.html").read_text(encoding="utf-8")
    update = re.search(r'<code id="update-command">([^<]+)</code>', page)[1]
    handler = partial(SimpleHTTPRequestHandler, directory=str(REPO / "scripts"))
    SimpleHTTPRequestHandler.extensions_map.update({".ps1": "text/plain", ".sh": "text/plain"})
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), handler) as server,
        tempfile.TemporaryDirectory(dir=Path.home(), ignore_cleanup_errors=True) as tmp,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        candidate = install.replace(url, f"http://127.0.0.1:{server.server_port}/{script_name}")
        try:
            install_and_update(Path(tmp, "public-latest"), install, update, pinned=False)
            install_and_update(Path(tmp, "candidate-latest"), candidate, update, pinned=False)
            pin = candidate.removesuffix(" latest") + " " + RELEASE
            install_and_update(Path(tmp, "candidate-pin"), pin, update, pinned=True)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
