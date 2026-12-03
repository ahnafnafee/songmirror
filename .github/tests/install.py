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
SITE = "https://songmirror.ahnafnafee.dev"
# A released image older than latest, available for both CPU architectures.
RELEASE = "0.2.5"
REVISION = "bfe0bed567f690b5293aa90154f4b475a469660b"
WINDOWS = os.name == "nt"


def run(args, directory):
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run(args, cwd=directory, check=True)


def docker_output(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def healthy():
    with urlopen("http://127.0.0.1:8888/health", timeout=10) as response:
        assert response.status == 200


def main():
    # Get command text from the same README and HTML used for the public site.
    quick_start = (REPO / "README.md").read_text(encoding="utf-8").split('<a id="quick-start"></a>', 1)[1]
    language = "powershell" if WINDOWS else "bash"
    install = re.search(rf"^```{language}\n([^\n]+)\n```", quick_start, re.M)[1]
    page = (REPO / "site/src/index.html").read_text(encoding="utf-8")
    update = re.search(r'<code id="update-command">([^<]+)</code>', page)[1]
    shell = ["pwsh", "-NoProfile", "-Command"] if WINDOWS else ["bash", "-e", "-o", "pipefail", "-c"]
    handler = partial(SimpleHTTPRequestHandler, directory=str(REPO / "scripts"))
    # PowerShell's irm uses the response MIME type to decode script text.
    SimpleHTTPRequestHandler.extensions_map.update({".ps1": "text/plain", ".sh": "text/plain"})
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, tempfile.TemporaryDirectory(dir=Path.home(), ignore_cleanup_errors=True) as tmp:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        candidate = f"http://127.0.0.1:{server.server_port}"
        try:
            for name, command in [
                ("public-latest", install),
                ("candidate-pin", install.replace(SITE, candidate).removesuffix(" latest") + " " + RELEASE),
            ]:
                parent = Path(tmp, name)
                parent.mkdir()
                run([*shell, command], parent)
                directory = parent / "songmirror"
                try:
                    healthy()
                    if name == "candidate-pin":
                        old_image = docker_output("inspect", "-f", "{{.Image}}", "songmirror")
                        revision = docker_output("image", "inspect", "-f", '{{index .Config.Labels "org.opencontainers.image.revision"}}', old_image)
                        assert revision == REVISION, revision
                        # Opt this older installation into latest, as an existing user can.
                        env = directory / ".env"
                        lines = env.read_text().splitlines()
                        env.write_text("\n".join("SONGMIRROR_IMAGE=ghcr.io/ahnafnafee/songmirror:latest" if line.startswith("SONGMIRROR_IMAGE=") else line for line in lines) + "\n")
                    run(["docker", "exec", "songmirror", "sh", "-c", "echo retained > /data/update-test"], directory)
                    run([*shell, update], directory)
                    healthy()
                    assert docker_output("exec", "songmirror", "cat", "/data/update-test") == "retained"
                    current = docker_output("inspect", "-f", "{{.Image}}", "songmirror")
                    assert current == docker_output("image", "inspect", "-f", "{{.Id}}", "ghcr.io/ahnafnafee/songmirror:latest")
                    if name == "candidate-pin":
                        assert old_image != current, "Expected the update to replace the old release image"
                    print(f"{name}: install and update healthy, persistent data retained", flush=True)
                finally:
                    run(["docker", "compose", "down"], directory)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
