#!/bin/sh
# Run from the parent directory of a new SongMirror installation.
install_songmirror() (
    set -eu
    version=${1:-latest}
    if [ "$#" -gt 1 ]; then echo 'Usage: install.sh [latest|X.Y.Z]' >&2; exit 1; fi
    if [ "$version" = latest ]; then
        ref=main
    else
        version=${version#v}
        case $version in *[!0-9.]*) echo 'Invalid release number.' >&2; exit 1;; esac
        if ! printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; then
            echo 'Use latest or a release number such as 0.2.9.' >&2
            exit 1
        fi
        ref=v$version
    fi
    if [ -e songmirror ]; then echo 'Choose a folder without an existing songmirror directory.' >&2; exit 1; fi
    docker compose version >/dev/null
    containers=$(docker ps -a --format '{{.Names}}')
    if printf '%s\n' "$containers" | grep -qx songmirror; then
        echo 'A SongMirror container already exists. Manage it from its existing installation.' >&2
        exit 1
    fi
    registry=ghcr.io/ahnafnafee/songmirror
    if [ "$version" = latest ]; then
        SONGMIRROR_IMAGE=$registry:latest
        docker pull "$SONGMIRROR_IMAGE"
    else
        git_path=$(command -v git || true)
        # macOS ships a launcher even before the command line tools are installed.
        if [ "$git_path" = /usr/bin/git ] && [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
            git_path=
        fi
        if [ -n "$git_path" ] && tags=$("$git_path" ls-remote --exit-code --sort=refname https://github.com/ahnafnafee/songmirror.git "refs/tags/$ref" "refs/tags/$ref^{}"); then
            # The peeled ref sorts last for annotated tags.
            ref=$(printf '%s\n' "$tags" | awk 'END {print $1}')
        else
            ref=$(curl -fsSL -H 'Accept: application/vnd.github.sha' "https://api.github.com/repos/ahnafnafee/songmirror/commits/refs/tags/$ref")
        fi
        case $ref in *[!0-9a-f]*) echo 'Invalid release commit.' >&2; exit 1;; esac
        if [ "${#ref}" -ne 40 ]; then echo 'Could not resolve the release commit.' >&2; exit 1; fi
        SONGMIRROR_IMAGE=$registry:sha-$(printf '%.7s' "$ref")
        if ! docker pull "$SONGMIRROR_IMAGE" ||
           [ "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$SONGMIRROR_IMAGE")" != "$ref" ]; then
            SONGMIRROR_IMAGE=songmirror:git-$ref
            docker build --label "org.opencontainers.image.revision=$ref" -t "$SONGMIRROR_IMAGE" "https://github.com/ahnafnafee/songmirror.git#$ref"
        fi
    fi
    manifest=$(curl -fsSL "https://raw.githubusercontent.com/ahnafnafee/songmirror/$ref/docker-compose.yml")
    mkdir songmirror
    cd songmirror
    mkdir data downloads
    printf '%s\n' "$manifest" > compose.yaml
    export SONGMIRROR_IMAGE
    printf 'SONGMIRROR_IMAGE=%s\n' "$SONGMIRROR_IMAGE" > .env
    if [ "$(id -u)" -eq 0 ]; then
        chown 1000:1000 data downloads
    else
        printf 'SONGMIRROR_UID=%s\nSONGMIRROR_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
    fi
    docker compose -f compose.yaml up --pull never --no-build -d --wait --wait-timeout 180
    echo 'Open http://localhost:8888. Manage the installation from the songmirror directory.'
)
install_songmirror "$@"
