#!/bin/sh
# SongMirror entrypoint: make the data directory writable by the runtime
# user, then drop privileges and start the app (#171).
#
# Deploys that run the container as a custom uid/gid (SONGMIRROR_UID /
# SONGMIRROR_GID, e.g. a NAS where files are owned by another user) used to
# start as that user directly: if the bind-mounted /data was not writable
# by them, every SQLite open failed with the opaque
# "OperationalError: unable to open database file" during sync.
#
# Started as root (the image default and the compose default), this script
# chowns /data (and /music when present) to the configured uid:gid and
# re-executes the command as that user. Started as a non-root user it
# cannot chown, so it verifies writability up front and fails with a clear
# instruction instead of a stack of sqlite errors later.
set -eu

DATA_DIR="${SONGMIRROR_DATA_DIR:-/data}"
APP_UID="${SONGMIRROR_UID:-1000}"
APP_GID="${SONGMIRROR_GID:-1000}"

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA_DIR"
  chown "$APP_UID:$APP_GID" "$DATA_DIR"
  if [ -d /music ]; then
    # Best effort: /music may be a read-only or foreign-owned mount.
    chown "$APP_UID:$APP_GID" /music 2>/dev/null || true
  fi
  exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups "$@"
fi

# Non-root start: fail loud and clear rather than dying inside sqlite3.
if ! python3 -c "import os,sys; d=sys.argv[1]; sys.exit(0 if os.access(d, os.W_OK) else 1)" "$DATA_DIR" 2>/dev/null; then
  echo "songmirror: data directory $DATA_DIR is not writable by uid $(id -u):gid $(id -g)." >&2
  echo "SQLite databases live there, so syncs would fail with 'unable to open database file'." >&2
  echo "Fix: make the host directory writable by that uid/gid, or start the container" >&2
  echo "as root (drop any compose 'user:' override) and let this entrypoint fix ownership" >&2
  echo "to SONGMIRROR_UID:SONGMIRROR_GID automatically." >&2
  exit 1
fi

exec "$@"
