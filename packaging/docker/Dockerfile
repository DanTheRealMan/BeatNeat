# Official Python 3.12.16 slim-trixie Linux x86-64 manifest, verified on 2026-11-25.
FROM python:3.12-slim@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217 AS dependencies

ARG BEATNEAT_ADDONS=""
COPY --chmod=0755 uv /usr/local/bin/uv
COPY requirements.txt addon-selection.txt /inputs/
COPY application/ /inputs/application/
COPY wheelhouse/ /inputs/wheelhouse/
ENV UV_NO_CONFIG=1 UV_NO_ENV_FILE=1 UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
RUN --network=none set -eu; \
    test "${BEATNEAT_ADDONS}" = "$(cat /inputs/addon-selection.txt)"; \
    uv venv --offline --python /usr/local/bin/python /opt/beatneat; \
    uv pip sync --offline --no-index --no-build --require-hashes \
      --python /opt/beatneat/bin/python --find-links /inputs/wheelhouse \
      /inputs/requirements.txt; \
    set -- /inputs/application/*.whl; \
    test "$#" -eq 1; \
    uv pip install --offline --no-index --no-build --no-deps \
      --python /opt/beatneat/bin/python "$1"; \
    uv pip check --python /opt/beatneat/bin/python

FROM python:3.12-slim@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217

COPY --from=dependencies /opt/beatneat /opt/beatneat
ENV PATH="/opt/beatneat/bin:${PATH}" \
    HOME=/var/lib/mp3-cleaner \
    XDG_DATA_HOME=/var/lib/mp3-cleaner/data \
    XDG_CACHE_HOME=/var/lib/mp3-cleaner/cache \
    XDG_STATE_HOME=/var/lib/mp3-cleaner/state \
    XDG_CONFIG_HOME=/var/lib/mp3-cleaner/config \
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring \
    PYTHONDONTWRITEBYTECODE=1 \
    BEATNEAT_CONTAINER_PROFILE=headless
# Use whole-second source times that survive OCI layer export.
RUN --network=none set -eu; \
    package_root=/opt/beatneat/lib/python3.12/site-packages/beatneat; \
    TZ=UTC0 find "$package_root" -type f -name '*.py' \
      -exec touch -m -t 200001010000.00 -- {} +; \
    /opt/beatneat/bin/python -I -m beatneat.installation_stamp; \
    chmod 0644 "$package_root/_installation_stamp.json"; \
    groupadd --gid 10001 beatneat \
    && useradd --uid 10001 --gid 10001 --home-dir /var/lib/mp3-cleaner \
      --no-create-home --shell /usr/sbin/nologin beatneat \
    && install -d -m 0750 -o 10001 -g 10001 \
      /var/lib/mp3-cleaner /var/lib/mp3-cleaner/data /var/lib/mp3-cleaner/cache \
      /var/lib/mp3-cleaner/state /var/lib/mp3-cleaner/config /recovery /recovery/files \
    && mkdir /library
USER 10001:10001
WORKDIR /var/lib/mp3-cleaner
ENTRYPOINT ["beatneat", "automation"]
CMD ["--help"]
