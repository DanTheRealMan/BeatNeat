# Headless Docker

**[Documentation](../README.md)** · [Automation server](automation-server.md) ·
[Platform support and limits](../automation.md#platform-support-and-limits)

You can use the library tools on a computer without a desktop window. Docker runs them
in a separate environment called a container. The example below gives the container
read-only access to your music.

Use the recipe in this repository to build a Linux x86-64 image on your computer.
The examples call it `beatneat-headless:local`. You can run commands in a terminal
(the automation CLI), send requests from another program (the HTTP API) or connect
an assistant through standard input and output (stdio MCP).

The image runs as UID and GID 10001. Use a dedicated Compose project and a local Docker volume
for SQLite. The application uses its normal writer lease, transaction journal and recovery.
The Compose example mounts the root filesystem and music read-only.

| Mount | Use |
| --- | --- |
| `/var/lib/mp3-cleaner` | Persistent application state, settings, caches and logs in a local volume. |
| `/library` | An existing library folder mounted read-only. Add this container path as a Library root. |
| `/recovery` | A separate managed recovery volume. Use `/recovery/files` as the recovery path when configuring supported write workflows. |

A read-only library supports inventory and other file reads. A confirmed write also needs a
deliberately configured writable media mount and a filesystem that can perform the transaction's
exact safety checks. Host Trash, a desktop window and playback are unavailable in this image.
Chromaprint and FFmpeg operations need working Linux tools configured separately. The default
image uses a null keyring backend. The API falls back to its per-run credential and its existing
user-only access files. Provider features need their own supported credential setup.
[Automation access](automation-server.md#automation-access-tokens-and-the-playback-bridge)

## Choose a mode

**Updating an existing container?** Keep your previous Compose project name after `-p`
(for example, `mp3-cleaner-headless`) so Compose reuses the same state and recovery volumes.
The image now installs under `/opt/beatneat`. The data mount, user ID and group ID stay the
same. Use `BEATNEAT_ADDONS` to select add-ons for the image build.

Set `BEATNEAT_LIBRARY_DIR` in your shell to the absolute path of the folder to mount.
Run these examples from the checkout. For a one-off CLI call or stdio MCP, stop any API server
using that Compose project's state first. A client that uses stdio must keep the process's stdin
and stdout connected.

```bash
docker compose -p beatneat-headless -f packaging/docker/compose.yaml \
  run --rm -T cleaner capabilities --json
docker compose -p beatneat-headless -f packaging/docker/compose.yaml \
  run --rm -T cleaner mcp --transport stdio
```

For a long-running HTTP server, start the API service. The address is `127.0.0.1:18765` within
the container. Enter that same network namespace with `docker compose exec` to run an
authenticated client. The built-in client can read the access files in the same state volume.

```bash
docker compose -p beatneat-headless -f packaging/docker/compose.yaml \
  --profile api up -d cleaner
docker compose -p beatneat-headless -f packaging/docker/compose.yaml \
  exec -T cleaner beatneat automation runs list
```

On Linux Docker Engine, explicitly choose the host-loopback override if you need an HTTP client
on the same host. This shares the host network namespace. The application's existing address
guard and the fixed local bind limit access to `127.0.0.1:18765` on the host. Compose's bridge
port publishing targets the container network address, which cannot reach this listener.
Host networking ignores Docker port mappings. [Docker host networking](https://docs.docker.com/engine/network/drivers/host/)

```bash
docker compose -p beatneat-headless -f packaging/docker/compose.yaml \
  -f packaging/docker/compose.host-loopback.yaml --profile api up -d cleaner
```

## Build from staged inputs

Use Docker with BuildKit and OCI-layout build contexts, uv 0.12.1 and Python 3.12 on the
preparing host. Supply the following verified inputs before starting the build.

- A local OCI layout for the official Python slim Linux x86-64 base. Use the manifest digest
  in the Dockerfile to identify the exact image. Stage and verify the layout before building,
  for example by saving the pinned image from an engine with the containerd image store and
  extracting its OCI archive to a dedicated directory.
  [Official Python image metadata](https://hub.docker.com/v2/namespaces/library/repositories/python/tags/3.12-slim)
- A verified uv 0.12.1 Linux x86-64 binary and its approved SHA-256.
- A verified BeatNeat wheel built from the same checkout and its approved SHA-256.
  [Artifact verification](../testing-ci-release.md#build-and-artifact-verification)
- A wheelhouse holding the locked runtime dependencies for Linux x86-64 and Python 3.12. The
  stage command exports the current checkout's uv lock without changing it. Runtime dependency
  wheels must match the exported hashes. [uv lock export](https://docs.astral.sh/uv/concepts/projects/sync/)

Set `BASE_OCI` to the absolute path of the verified OCI layout. Set `STAGED_UV` and `APP_WHEEL`
to those files and `WHEELHOUSE` to the wheel directory. Set `STAGED_UV_SHA256` and
`APP_WHEEL_SHA256` to the independently verified hashes. Use a new context directory within
a disposable build folder.

```bash
working="$(mktemp -d)"
uv run --no-project --offline --no-config --no-env-file python scripts/stage_headless_docker.py \
  --context "$working/context" --uv-binary "$STAGED_UV" --uv-sha256 "$STAGED_UV_SHA256" \
  --app-wheel "$APP_WHEEL" --app-sha256 "$APP_WHEEL_SHA256" --wheelhouse "$WHEELHOUSE"
base="$(awk '$1 == "FROM" {print $2; exit}' "$working/context/Dockerfile")"
manifest="${base##*@}"
test -f "$BASE_OCI/oci-layout"
printf '%s  %s\n' "${manifest#sha256:}" "$BASE_OCI/blobs/sha256/${manifest#sha256:}" |
  sha256sum --check --status &&
  docker build --platform linux/amd64 --pull=false --network=none \
    --build-context "$base=oci-layout://$BASE_OCI@$manifest" \
    --tag beatneat-headless:local "$working/context"
```

The build loads the base from that local OCI layout and installs from the locked wheelhouse.
The temporary context holds the Dockerfile, requirements and supplied wheel inputs. The final
stage copies the installed environment.
[BuildKit OCI contexts](https://docs.docker.com/reference/cli/docker/buildx/build/#use-an-oci-layout-directory-as-build-context)

### Include optional add-ons

The default build uses the base runtime. To include extras, put their locked Linux x86-64
Python 3.12 wheels in the verified wheelhouse, pass `--with audio-analysis,mood` to
`stage_headless_docker.py`, and pass the same list as
`--build-arg BEATNEAT_ADDONS=audio-analysis,mood` to `docker build`. The build checks
that its argument matches the staged requirements and installs offline. Add-on model files
and external tools such as FFmpeg have their own setup. The base image includes neither.

## Run the CI smoke

The [manual smoke workflow](../../.github/workflows/docker-headless-smoke.yml) requires a
private repository with a [configured runner pool](../testing-ci-release.md#linux-ci-runners).
It skips public repositories and forks. It runs for up to 20 minutes on a dedicated
Linux x86-64 runner with the `docker-headless-smoke` label. Provision
Python 3.12.10 and a disposable Docker daemon listening on
`/run/mp3-cleaner-headless-smoke/docker.sock`.

Point the `HEADLESS_DOCKER_STAGED_INPUTS` repository variable to the approved staging directory
with `base-oci/`, `application/`, `wheelhouse/` and the executable `uv`. Set
`HEADLESS_DOCKER_SOURCE_SHA` to the wheel's verified source revision. Set
`HEADLESS_DOCKER_APP_WHEEL_NAME`, `HEADLESS_DOCKER_APP_WHEEL_SHA256` and
`HEADLESS_DOCKER_UV_SHA256` for the staged files.

The job builds the local image, checks the CLI, loopback HTTP and stdio MCP with synthetic
data and removes its container and image tag. It gives the container temporary SQLite state,
a read-only fixture library and a loopback-only network namespace.
