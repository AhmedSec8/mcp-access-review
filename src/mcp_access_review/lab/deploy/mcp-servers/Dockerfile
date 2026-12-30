# syntax=docker/dockerfile:1
# One image per MCP server, each in its own virtualenv, installed at build
# time from a hash-locked requirements file (never at run time).
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ARG LOCKFILE
COPY ${LOCKFILE} /tmp/requirements.txt
# The optional "extra_ca" build secret is only for builds behind a proxy that
# re-signs TLS (see deploy/compose.proxy.yaml). Nothing of it stays in the image.
RUN --mount=type=secret,id=extra_ca \
    set -e; \
    if [ -s /run/secrets/extra_ca ]; then \
      cat /etc/ssl/certs/ca-certificates.crt /run/secrets/extra_ca > /tmp/ca.pem; \
      export SSL_CERT_FILE=/tmp/ca.pem PIP_CERT=/tmp/ca.pem; \
    fi; \
    pip install --no-cache-dir uv==0.14.0; \
    uv venv /opt/venv; \
    uv pip install --no-cache --python /opt/venv/bin/python --require-hashes -r /tmp/requirements.txt; \
    pip uninstall --yes --quiet --root-user-action ignore uv pip; \
    rm -f /tmp/ca.pem; \
    useradd --create-home --uid 10001 mcp; \
    mkdir -p /snapshots && chown 10001:10001 /snapshots
ENV PATH=/opt/venv/bin:$PATH
USER mcp
WORKDIR /home/mcp
