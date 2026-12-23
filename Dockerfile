# Pinned to the Python 3.13 line (security-supported; checked Dec 2026).
# Digest pinning is deliberately not faked here: resolve the current digest
# for your architecture and pin it in your deployment pipeline, e.g.
#   docker buildx imagetools inspect python:3.13-slim
# then build FROM python:3.13-slim@sha256:<digest-you-verified>.
# Review this pin monthly and on every Python security release; rebuild and
# redeploy rather than letting the tag float silently in production.
FROM python:3.13-slim

ARG VCS_REF=""
ARG VERSION="dev"
ARG SOURCE_URL=""

LABEL org.opencontainers.image.title="provider-neutral-agent" \
      org.opencontainers.image.description="Provider-neutral agent example service" \
      org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.version="${VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    HOME=/home/app

WORKDIR /app

# Non-root runtime user. The app needs no writable path in the image;
# compose mounts a tmpfs at /tmp and runs the root filesystem read-only.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /home/app --no-create-home app

COPY examples/render-agent/requirements.txt /app/requirements.txt
# Dependency ranges live in requirements.txt. For reproducible production
# builds, generate a hashed lockfile (pip-compile --generate-hashes) in CI
# and install with --require-hashes; do not hand-write hashes here.
RUN pip install --no-cache-dir -r /app/requirements.txt

# Copy the whole application package, not just app.py, so new modules,
# prompts, or templates cannot be silently left out of the image.
COPY --chown=app:app examples/render-agent/ /app/

USER app

# EXPOSE is documentation/metadata only. The process listens on $PORT
# (8000 by default; Cloud Run and similar platforms inject their own),
# and the platform/compose mapping must route to that same port.
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/health', timeout=3); sys.exit(0 if r.status==200 else 1)"

# Exec-form startup: the launcher replaces itself with uvicorn via execvp,
# so uvicorn is PID 1 and receives SIGTERM directly for graceful shutdown.
CMD ["python", "-c", "import os; os.execvp('uvicorn', ['uvicorn', 'app:app', '--host', '0.0.0.0', '--port', os.environ.get('PORT', '8000'), '--timeout-graceful-shutdown', '10'])"]
