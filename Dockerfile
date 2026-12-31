# ---- Stage 1: install dependencies ----
FROM python:3.15-slim AS builder

# Keep the image small: no pip cache, no version check
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install all dependencies into a self-contained virtualenv
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copied before the source code so this layer is cached
# and only rebuilt when requirements.txt changes
COPY requirements.txt .
RUN pip install -r requirements.txt


# ---- Stage 2: runtime image ----
FROM python:3.15-slim AS runtime

# No .pyc files (read-only container), unbuffered logs, use the virtualenv
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# Unprivileged user: the app never runs as root
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /srv

# Only the installed dependencies and the source code; build leftovers stay in stage 1
COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
# Public list of common passwords; the app refuses to start without it
COPY config/popular-passwords.txt /run/config/popular-passwords.txt

USER app

EXPOSE 8000

# Marks the container unhealthy if /health stops responding
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

# --proxy-headers: take the real client IP from the reverse proxy / load balancer
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM runtime AS test

USER root
COPY requirements-test.txt /tmp/requirements-test.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements-test.txt
COPY tests ./tests

USER app