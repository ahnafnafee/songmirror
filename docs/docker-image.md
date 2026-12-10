# SongMirror container image

The official image is published to `ghcr.io/ahnafnafee/songmirror` for
`linux/amd64` and `linux/arm64`. The package is public, so normal pulls do not
require a GitHub login.

## Recommended: Docker Compose

Install Docker with Compose v2.24 or newer. From the parent folder where you want a new `songmirror` directory, run the command for your shell.

**Linux / macOS**

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.sh) && sh -c "$script" sh latest
```

**Windows PowerShell**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/ahnafnafee/songmirror/main/scripts/install.ps1))) latest
```

Replace the final `latest` with a release number such as `0.2.9` to pin the installation. The installer downloads the release's Compose file and records its image in `songmirror/.env`. For a numbered release, it checks the published commit image against the full release commit and builds from that commit if the matching image is unavailable. The first build may take several minutes.

Run `cd songmirror` before using `docker compose ps`, `docker compose logs`, or `docker compose down`. For an existing installation, use its original directory. To update an installation that tracks `latest`, run `docker compose up -d --pull always`.

To move a numbered installation onto `latest`, change only the `SONGMIRROR_IMAGE` entry in its `.env` to `ghcr.io/ahnafnafee/songmirror:latest`, then run the update command in that directory. A shell-level `SONGMIRROR_IMAGE` overrides the file. Clear that variable first with `unset SONGMIRROR_IMAGE` in sh or `$env:SONGMIRROR_IMAGE = $null` in PowerShell. To keep the current release pin, leave the file entry as it is.

If startup fails after creating the installation directory, enter it with `cd songmirror`. When both `compose.yaml` and `.env` are present, use `docker compose logs` to diagnose the failure, correct it, and retry with `docker compose up -d --no-build --pull never --wait`. To start over, run `docker compose down` if this install created a container, return to the parent directory, and rename the incomplete directory to keep its files before rerunning the installer.

Open `http://localhost:8888`. Configuration entered in the browser is stored in
`./data`; downloaded music is stored in `./downloads` unless `DOWNLOAD_DIR` is
set in `.env`. Back up those directories before upgrades. Compose publishes
port 8888 on loopback by default. For remote access, keep the backend port
private, enable [owner sign-in](profile-auth.md), and use an HTTPS reverse proxy.

### Non-root storage and upgrades

The image runs as UID/GID 1000 and keeps its application and downloader under
root-owned, read-only locations. Compose drops capabilities, prevents privilege
escalation, makes the root filesystem read-only and provides a temporary cache.
Create the two bind directories as your ordinary host user before the first
start. On Linux, set `SONGMIRROR_UID` and `SONGMIRROR_GID` to that user's numeric
IDs if they differ from 1000. Additional music mounts must be writable by the
selected identity. The image does not change ownership of music files.

Older images may have created root-owned, private files under `./data`. Back up
that directory, stop the old service, then repair only the application-data
mount before starting the new image:

```bash
docker compose stop web
docker compose run --rm --no-deps --user 0:0 \
  --cap-add CHOWN --cap-add FOWNER --cap-add DAC_OVERRIDE --entrypoint sh web -c \
  'chown -R "$SONGMIRROR_UID:$SONGMIRROR_GID" /data'
docker compose up -d
```

This is a one-time owner migration. It does not repair permissions on a music
mount; choose its owner/group or ACL deliberately on the host. On Windows,
application credential storage receives a protected ACL for the running user,
SYSTEM and Administrators, including existing children. POSIX storage remains
owner-only. These permissions protect other local users; they do not encrypt
credentials or protect them from the running service account.

### Sync reports that it cannot open the database

The default container database is `/data/song_cache.db`. SQLite needs to read
and write the database and create journal files in the same directory. A
directory needs execute (traverse) permission as well as read and write
permission. On TrueNAS, a dataset ACL can also affect access.

SongMirror looks for `song_cache.db` in `SONGMIRROR_DATA_DIR`, even if the
container starts in a different directory. You can set `SONG_CACHE_FILE` to
an absolute path to use a different database.

Sync also stores provider mappings and Spotify playlist snapshots under
`SONGMIRROR_DATA_DIR` by default. If a previous installation kept manual
mappings in its working directory, SongMirror copies that cache into the data
directory the first time it needs it. The original file stays in place. An
existing cache in the data directory takes precedence. An explicit cache path
such as `TIDAL_CACHE_FILE` continues to select that exact file.

1. In Portainer, open **Stacks**, select your SongMirror stack, and check its
   Compose configuration. Under the service's `volumes:`, find the mount
   ending in `:/data`. If it ends in `:/data:ro`, remove `:ro`. For long-form
   mount syntax, remove `read_only: true` from the `/data` mount.
2. For a bind mount, the path before `:/data` is the host folder. In TrueNAS,
   check that folder's dataset permissions for the UID and GID shown in the
   dashboard error. Give the running user access to traverse and write the folder
   and read and write the database files. If you change existing ownership or
   permissions, stop SongMirror and back up its data first.
3. If you changed the stack configuration, redeploy it. Start SongMirror and
   retry the sync from the dashboard.

The service's Compose `user:` field sets the running identity. The standard
Compose file reads `SONGMIRROR_UID` and `SONGMIRROR_GID` in that field. Setting
those variables only in the container environment has no effect on the identity.

Run these checks on the Docker host, replacing `songmirror` with the actual
container name and using the reported database path if you set `SONG_CACHE_FILE`:

```bash
docker exec songmirror id
docker exec songmirror ls -ldn /data
docker exec songmirror sh -c 'ls -ln /data/song_cache.db*'
docker exec songmirror sh -c 'test -x /data && test -w /data'
```

The last command succeeds silently when the identity can traverse and write
to `/data`. The file listing can be empty before the first sync. If the mount
or existing files are inaccessible, stop SongMirror, back up its data, and
correct the ownership or dataset ACL for the running UID/GID. Then restart and
retry the sync. Keep any existing SQLite journal and sidecar files with the
database.

### Allowed folders and settings

Folder browsing, directory creation, downloads and backup destinations share one
startup-controlled policy. In Compose the defaults are `/data` and `/music`.
To use another bind mount, declare it in Compose and include its container path
in `SONGMIRROR_FOLDER_ROOTS`, a JSON array such as `["/data","/music","/backups"]`.
Use forward slashes for native Windows roots, for example
`["D:/Music","F:/Playlist Backups"]`. Native defaults include app data, the
adjacent downloads directory, the user's Music directory and paths explicitly
provided by the startup environment. A saved web setting does not expand the
allowed roots. Symlinks are resolved before admission, and parent navigation
stays inside a permitted root.

After upgrading, declare any previously selected download or backup directory
that falls outside these roots. A denied stored download directory fails its
job before execution; a denied backup folder stays visible and can be changed
in Settings. Empty download paths still disable downloads.

The settings API accepts only supported editable fields. Provider connection
routes accept only their declared fields and supported authentication choices.
Executable overrides such as `SPOTDL_CMD`, storage-file paths, local-library
paths and host/origin policy belong in the trusted startup environment or local
`.env`, rather than `settings.json`. Unsupported legacy JSON values remain
available for operator review but are not returned or projected into the
managed environment. The managed `app.env` is regenerated before use and loads
values literally, without variable interpolation. Restart the server after
upgrading; do not reuse an already modified process environment from the old
version.

Builds pin base-image digests, Python 3.13.16, pnpm 11.5.1 and spotDL 4.6.0.
Update those pins deliberately when applying future security updates. Local
`.env` files and runtime credentials are excluded from the build context.

### Browser and network protections

SongMirror accepts loopback hosts, literal private LAN addresses and the server's
hostname by default. For another DNS name, set `SONGMIRROR_ALLOWED_HOSTS` to a
comma-separated list of exact hostnames, or set `SONGMIRROR_PUBLIC_URL` to the
browser-visible HTTP(S) URL. Wildcard hosts are not supported. Reverse proxies
must preserve the intended Host and Origin; the configured public URL also
supports TLS termination and a path prefix. These checks also apply when owner
sign-in is enabled.

An `Unrecognized request host '<host>'` response names the Host header that
SongMirror received. If it shows an upstream name such as `songmirror:8080`, the
proxy rewrote the Host header. Forward the original one, including its port
(nginx `proxy_set_header Host $http_host;`, Apache `ProxyPreserveHost On`). If
the proxy cannot do that, add the upstream hostname to
`SONGMIRROR_ALLOWED_HOSTS` and also set `SONGMIRROR_PUBLIC_URL` to the
browser-visible URL. Without the public URL, browser changes fail the origin
check with 403. `SONGMIRROR_PUBLIC_URL` must include its scheme, for example
`https://music.example.com`. The same message appears in the container log.

Browser mutations reject foreign or null origins and cross-site request metadata.
Command-line API clients without browser-origin headers remain supported. Import
requests are limited before multipart parsing, with a 10 MiB file limit, a small
multipart envelope allowance and a 10,000-track parsing limit.

Redirect authorization first visits a short-lived start page on the callback
origin. This binds its cookie to the correct browser even when the UI uses
`localhost` and the provider callback uses `127.0.0.1`. Allow cookies for that
origin and complete authorization in the same browser within ten minutes.
Restarting the server, changing account configuration or disconnecting invalidates
pending attempts; start again from Accounts when an attempt expires.

Artwork downloads accept public destinations and explicitly configured private
media origins, validate every redirect, pin connections to checked addresses and
limit response size and time. The selected Subsonic/Jellyfin server origin is
trusted for its own artwork. If artwork comes from another private origin, add
its exact HTTP(S) origin to `SONGMIRROR_MEDIA_ORIGINS`; no provider credentials are
attached to artwork requests. A rejected cover does not stop music copying.

To follow the newest default-branch image:

```bash
docker compose up -d --pull always
docker compose logs -f
```

To build from source, start in a fresh parent directory and leave
`SONGMIRROR_IMAGE` unset in your shell.
For an existing SongMirror service, stop it from its original directory first
and configure the new checkout to use the same data and music mounts before starting it.

```bash
git clone https://github.com/ahnafnafee/songmirror.git
cd songmirror
docker compose up -d --build
```

## Tags and immutable digests

The publisher creates these references:

| Reference | Meaning |
| --- | --- |
| `latest` | Current default-branch build; also refreshed by the weekly rebuild. |
| `sha-<short-commit>` | Build associated with a Git commit. A scheduled rebuild can update this tag when upstream base images change. |
| `1.2.3` | Image built from Git tag `v1.2.3`. |
| `1.2` and `1` | Moving aliases for the newest matching release. |
| `@sha256:<digest>` | Exact image bytes; this is the immutable form. |

Inspect a tag to obtain the multi-platform digest:

```bash
docker buildx imagetools inspect ghcr.io/ahnafnafee/songmirror:latest
```

For repeatable deployments, put the digest from that output in `.env`:

```dotenv
SONGMIRROR_IMAGE=ghcr.io/ahnafnafee/songmirror@sha256:REPLACE_WITH_DIGEST
```

Then recreate the service:

```bash
docker compose up -d --pull always --force-recreate
```

`SONGMIRROR_IMAGE` is consumed by Compose. Do not set it to a digest when using
`docker compose ... --build`, because a local build needs a taggable image name.

## Pull or inspect the image directly

You can pull the image without Compose:

```bash
docker pull ghcr.io/ahnafnafee/songmirror:latest
docker image inspect ghcr.io/ahnafnafee/songmirror:latest
```

A disposable smoke test is also possible:

```bash
docker run --rm -p 8888:8080 ghcr.io/ahnafnafee/songmirror:latest
```

That command intentionally has no persistent volumes. Use the Compose setup for
a real installation so account tokens, provider caches, the song database, and
downloads survive container replacement.

## Verify provenance

Published images receive a GitHub artifact attestation bound to the exact pushed
digest. With GitHub CLI installed and authenticated to GHCR, verify it with:

```bash
gh attestation verify \
  oci://ghcr.io/ahnafnafee/songmirror:latest \
  --repo ahnafnafee/songmirror \
  --signer-workflow ahnafnafee/songmirror/.github/workflows/docker-publish.yml
```

Verification proves which repository workflow attested the image. For a stable
deployment reference, still use the verified digest rather than a moving tag.

## Roll back

Replace `SONGMIRROR_IMAGE` in `.env` with a previously working digest, then run:

```bash
docker compose up -d --pull always --force-recreate
docker compose logs -f
```

Rolling back the container does not roll back `./data`. Make a data backup before
upgrading when application-level storage compatibility matters.

## Cache-isolation policy

Release builds intentionally disable all persistent caches exposed by the Docker
publishing toolchain:

- the QEMU setup action does not cache its binfmt image;
- the Buildx setup action does not cache its binary or retain builder state; and
- BuildKit runs with `no-cache` and has no cache import or export destination.

This prevents cross-run cache state from becoming an input to a published image.
It deliberately makes releases slower. It does not make moving tags immutable or
remove external registry and dependency trust, which is why digest pinning and
attestation verification remain useful.
