# Sandbox image for untrusted repository code (tests, lint, type-check).
# Runs as uid 1000, no secrets, launched by DockerRunner with --network none --read-only --cap-drop ALL.
# Pin base images by digest in production and rebuild/scan regularly (spec 24.5).
FROM python:3.12-slim-bookworm

ARG NODE_MAJOR=22
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg git make \
 && mkdir -p /etc/apt/keyrings \
 && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
 && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" \
      > /etc/apt/sources.list.d/nodesource.list \
 && apt-get update && apt-get install -y --no-install-recommends nodejs \
 && apt-get purge -y curl gnupg && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

# Common Python tooling; repository dependencies are installed per task through an allowlisted proxy.
RUN pip install --no-cache-dir pytest ruff mypy

RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin sandbox \
 && mkdir /workspace && chown sandbox:sandbox /workspace
USER 1000:1000
WORKDIR /workspace
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_INPUT=1 CI=true
