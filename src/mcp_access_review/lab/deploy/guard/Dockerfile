# syntax=docker/dockerfile:1
# guard, the approval pages and the assistant probe share this image.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
COPY lab/deploy/guard/requirements.lock.txt /tmp/requirements.txt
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
    useradd --create-home --uid 10001 guard; \
    mkdir -p /snapshots && chown 10001:10001 /snapshots
COPY . /app/mcp_access_review
ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
USER guard
WORKDIR /home/guard
