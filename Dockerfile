# Stage 1: Build lightweight Vue 3 SPA into static assets (no Node.js in final image)
FROM alpine:latest AS frontend-builder
RUN apk add --no-cache nodejs npm
WORKDIR /frontend
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Minimal Python 3.13 runtime with FastAPI dual-port server + google-colab-cli + openssh-client
FROM python:3.13-slim-bookworm AS runtime

RUN apt-get update -qq \
    && apt-get install -y --no-install-recommends openssh-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/man/*

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir --no-compile \
      -r backend/requirements.txt \
      google-colab-cli \
      "jupyter-kernel-client<1.0" \
      keyrings.alt \
    && find /usr/local/lib/python3.13/site-packages -type d -name "__pycache__" -exec rm -rf {} + \
    && find /usr/local/lib/python3.13/site-packages -type f -name "*.pyc" -delete

COPY backend/ ./backend/
COPY remote/ ./remote/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Persist all Colab OAuth2 credentials, sessions.json, SSH ed25519 keys, and panel_state.json under /data
ENV HOME=/data/home \
    XDG_CONFIG_HOME=/data/home/.config \
    XDG_DATA_HOME=/data/home/.local/share \
    PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring \
    DATA_DIR=/data \
    ADMIN_HOST=0.0.0.0 \
    ADMIN_PORT=8091 \
    API_HOST=0.0.0.0 \
    API_PORT=8092 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN mkdir -p /data/home/.ssh /data/home/.config /data/home/.local/share \
    && chmod 700 /data/home/.ssh

EXPOSE 8091 8092

CMD ["python", "-m", "backend.main"]
