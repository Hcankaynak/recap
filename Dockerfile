# Recap app image. Build it on a machine with internet (or an internal mirror),
# then move it into the air-gapped network with `docker save` / `docker load`
# (see scripts/make-bundle.sh). The running container makes no internet calls.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}

# Optional internal mirrors for building inside a closed network, e.g.
#   --build-arg PIP_INDEX_URL=https://nexus.local/repository/pypi/simple
#   --build-arg APT_MIRROR=http://apt.local/debian
ARG PIP_INDEX_URL=
ARG PIP_TRUSTED_HOST=
ARG APT_MIRROR=

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RECAP_CONFIG=/app/config/config.yaml

RUN set -eux; \
    if [ -n "$APT_MIRROR" ]; then \
      sed -i "s|http://deb.debian.org/debian|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg ca-certificates tini; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN set -eux; \
    pip install ${PIP_INDEX_URL:+--index-url "$PIP_INDEX_URL"} \
        ${PIP_TRUSTED_HOST:+--trusted-host "$PIP_TRUSTED_HOST"} -r requirements.txt

COPY app ./app
COPY prompts ./prompts
COPY config ./config

# Group 0 + g+rwX lets the container run under any UID (e.g. your host UID via
# compose `user:`) and still write /data, so bind-mounted export folders work.
RUN useradd --system --uid 10001 --gid 0 --home /app recap \
    && mkdir -p /data/exports && chown -R 10001:0 /data && chmod -R g+rwX /data
USER 10001:0

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "app.main"]
