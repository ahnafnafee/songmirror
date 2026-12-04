"""Generate a mainline release version and its opening notes from Git history."""

import argparse
from pathlib import Path
import re
import subprocess
import tomllib


SCRIPT = ".github/release_notes.py"
NOTES = ".github/release-notes"
REPOSITORY = "https://github.com/ahnafnafee/songmirror"
SUBJECT = re.compile(r"^(\w+)(?:\([^)]+\))?(!)?:\s+(.+)$")
MERGE = re.compile(r"^Merge pull request #\d+\b")
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
RELEASE_PATHS = (
    ".dockerignore", ".env.example", ".python-version", "Dockerfile", "LICENSE",
    "deploy/", "docker-compose.yml", "frontend/", "main.py", "pyproject.toml",
    "render.yaml", "scripts/install.ps1", "scripts/install.sh", "songmirror/",
    "uv.lock", ":(exclude)frontend/.gitignore", ":(exclude)frontend/.oxlintrc.json",
    ":(exclude)frontend/README.md", ":(exclude)frontend/design-source/",
    ":(exclude)frontend/e2e/", ":(exclude)frontend/scripts/",
)


def git(*arguments):
    return subprocess.check_output(
        ["git", *arguments], encoding="utf-8", errors="replace",
    ).strip()


def commits(revision_range):
    return git("log", "--format=%B", "-z", revision_range).split("\0")


def subject_of(message):
    subject, _, body = message.partition("\n")
    if MERGE.match(subject):
        return next((item.strip() for item in body.splitlines() if item.strip()), "")
    return "" if subject.startswith("Merge ") else subject


def bump(version, messages, *, major_requested):
    subjects = [SUBJECT.fullmatch(subject_of(message)) for message in messages]
    major, minor, patch = version
    if major_requested:
        return major + 1, 0, 0
    if any(match and match[1] == "feat" for match in subjects):
        return major, minor + 1, 0
    return major, minor, patch + 1


def tag_of(version):
    return "v" + ".".join(map(str, version))


def major_requested(revision):
    return git("show", "-s", "--format=%(trailers:key=Release-As,valueonly)", revision).casefold() == "major"


def release_required(base, revision):
    if not base.strip("0") or major_requested(revision):
        return True
    return bool(git("diff", "--name-only", base, revision, "--", *RELEASE_PATHS))


def release_history(revision):
    additions = git(
        "log", "--first-parent", "--diff-merges=first-parent", "--reverse",
        "--diff-filter=A", "--format=%H", revision, "--", SCRIPT,
    ).splitlines()
    if not additions:
        raise SystemExit("The release generator must be committed in mainline history.")
    first = additions[0]
    initial = tomllib.loads(git("show", f"{first}:pyproject.toml"))["project"]["version"]
    match = VERSION.fullmatch(initial)
    if not match:
        raise SystemExit(f"Expected major.minor.patch in the initial pyproject.toml, got {initial}")
    version = tuple(map(int, match.groups()))
    history = [(first, tag_of(version))]
    parent = first
    for commit in git("rev-list", "--first-parent", "--reverse", f"{first}..{revision}").splitlines():
        version = bump(version, commits(f"{parent}..{commit}"), major_requested=major_requested(commit))
        history.append((commit, tag_of(version)))
        parent = commit
    return history


def previous_release(history):
    # An out-of-order build may see a tag for a newer commit. Only use the
    # expected tags of earlier mainline commits as changelog start points.
    tags = {}
    refs = git("for-each-ref", "--format=%(refname:short) %(objectname) %(*objectname)", "refs/tags")
    for ref in refs.splitlines():
        name, direct, *peeled = ref.split()
        tags[name] = peeled[0] if peeled else direct
    for commit, tag in reversed(history[:-1]):
        if tags.get(tag) == commit:
            return commit, tag
    return git("rev-parse", f"{history[0][0]}^1"), ""


def note_fragments(base, revision):
    changed = git("diff", "--diff-filter=A", "--name-only", "-z", base, revision, "--", NOTES)
    fragments = []
    for path in changed.split("\0"):
        if not path.endswith(".md"):
            continue
        text = git("show", f"{revision}:{path}")
        headline, _, body = text.partition("\n")
        if not headline.startswith("# ") or not body.strip():
            raise SystemExit(f"{path} needs a level-one heading and a release note.")
        fragments.append((headline[2:].strip(), body.strip()))
    return fragments


def default_notes(tag, messages):
    priorities = {"feat": 0, "fix": 1, "perf": 2}
    changes = {}
    for message in messages:
        subject = subject_of(message)
        if subject:
            match = SUBJECT.fullmatch(subject)
            name = match[3] if match else subject
            name = re.sub(r"\s+\(#\d+\)$", "", name).strip()
            if name:
                name = name[0].upper() + name[1:]
                changes.setdefault(name, priorities.get(match[1], 3) if match else 3)
    ordered = sorted(changes, key=changes.get)
    if not ordered:
        return "Project maintenance", f"SongMirror {tag} rolls up the latest maintenance changes."
    highlights = "\n".join(f"- {name}" for name in ordered[:5])
    return ordered[0], f"SongMirror {tag} includes these updates.\n\n{highlights}"


def installation_notes(tag, revision):
    archive = f"songmirror-{tag}.tar.gz"
    download = f"{REPOSITORY}/releases/download/{tag}/{archive}"
    docs = f"{REPOSITORY}/blob/{revision}/docs"
    installer_root = "https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts"
    version = tag.removeprefix("v")
    return f"""## Download and verify

- [Source archive for {tag}]({download})
- [Sigstore provenance bundle]({download}.sigstore.json)

[Verify the archive]({docs}/releases.md#verify-a-release) before building it.

## Install with Docker

Start Docker and make sure Docker Compose is available. Run the command for your shell from the folder where you want the installer to create the `songmirror` directory.

**Linux or macOS**

```bash
script=$(curl -fsSL {installer_root}/install.sh) && sh -c "$script" sh {version}
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm {installer_root}/install.ps1))) {version}
```

Open http://localhost:8888 and connect your music services. Run subsequent Docker Compose commands from the new `songmirror` directory. See the [container image guide]({docs}/docker-image.md) for other ways to deploy.

## Update an existing installation

Keep your Compose project name, `.env`, any local Compose overrides, and your existing data and download mounts. If you use the current published image, run this from your existing Compose directory:

```sh
docker compose up -d --pull always
```

If you pinned `SONGMIRROR_IMAGE`, set it to the desired image tag or digest before pulling. If you build from source, fetch and check out `{tag}` or extract this release's archive and reuse the same persistent mounts. Use a taggable image name in `SONGMIRROR_IMAGE` or remove the setting before running `docker compose up -d --build`."""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--check-since", metavar="BASE", help="Report whether changes since BASE require a release.")
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.check_since:
        print("true" if release_required(args.check_since, args.revision) else "false")
        return
    if args.notes is None or args.output is None:
        parser.error("generating release metadata requires --notes and --output")

    history = release_history(args.revision)
    revision, tag = history[-1]
    base, previous_tag = previous_release(history)
    fragments = note_fragments(base, revision)
    if fragments:
        headline, lead = fragments[0]
        notes = "\n\n".join([lead, *(f"## {title}\n\n{body}" for title, body in fragments[1:])])
    else:
        headline, notes = default_notes(tag, commits(f"{base}..{revision}"))
    headline = " ".join(headline.replace("`", "").split())
    title = f"SongMirror {tag} — {headline}"
    args.notes.write_text(f"{notes}\n\n{installation_notes(tag, revision)}\n", encoding="utf-8")
    with args.output.open("a", encoding="utf-8") as output:
        print(f"tag={tag}\ntitle={title}\nprevious_tag={previous_tag}", file=output)
    print(tag)


if __name__ == "__main__":
    main()
