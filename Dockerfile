# One image for every service of blacklodge: the API, the worker, the sign-in and the setup of the database.

# The pages are the same for every processor, so they are built once, on the one that builds.
FROM --platform=$BUILDPLATFORM node:22-alpine AS web
WORKDIR /src/nextstack/web
COPY nextstack/web/package.json nextstack/web/package-lock.json ./
# Node gives a connection 0.25 s by default, which is too little behind a VPN or a slow network.
RUN NODE_OPTIONS=--network-family-autoselection-attempt-timeout=5000 npm ci --no-audit --no-fund
COPY app/static /src/app/static
COPY app/fonts /src/app/fonts
COPY nextstack/web ./
# The number in the footer. Whom the people of the site write to is a setting of the API.
ARG BLACKLODGE_VERSION=""
RUN BLACKLODGE_VERSION="$BLACKLODGE_VERSION" BLACKLODGE_CONTACT="" npm run build
# The licence of what the built page contains: it goes with the image.
RUN install -d /licences && for part in react react-dom scheduler; do cp node_modules/$part/LICENSE /licences/$part.txt; done

FROM python:3.12-slim
LABEL org.opencontainers.image.source=https://github.com/fluloeo/blacklodge \
      org.opencontainers.image.description="A workspace for a small research team" \
      org.opencontainers.image.licenses=PolyForm-Noncommercial-1.0.0
# uv puts the packages of uv.lock here, exactly those versions. It is not a part of the image itself.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PATH=/opt/venv/bin:$PATH
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 \
    BLACKLODGE_INDEX_MODEL_DIR=/opt/model BLACKLODGE_FILE_ROOT=/data/files
WORKDIR /srv/blacklodge
COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.11.8,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-cache
# The search model (all-MiniLM-L6-v2, 23 MB). It runs here, texts are not sent anywhere.
# The folder is made first: ADD would give it the rights of a file.
RUN install -d -m 755 /opt/model
ADD --checksum=sha256:da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0 --chmod=644 \
    https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/tokenizer.json /opt/model/
ADD --checksum=sha256:afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1 --chmod=644 \
    https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/onnx/model_quantized.onnx /opt/model/
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY --from=web /licences licences
COPY app app
COPY nextstack nextstack
COPY docker docker
COPY --from=web /src/nextstack/web/dist nextstack/web/dist
# The sign-in is another user: what reads papers from the internet cannot reach accounts and passkeys.
RUN useradd --system --uid 10001 --home-dir /data blacklodge \
    && useradd --system --uid 10002 --home-dir /data signin \
    && install -d -m 755 /data \
    && install -d -m 700 -o blacklodge -g blacklodge /data/files \
    && install -d -m 700 -o signin -g signin /data/auth
USER blacklodge
VOLUME /data
EXPOSE 8090
# One process: the queue of Notion edits is kept in its memory.
CMD ["python", "-m", "uvicorn", "nextstack.api:app", "--host", "0.0.0.0", "--port", "8090", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]
