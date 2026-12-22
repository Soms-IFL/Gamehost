# IFL Gamehost's web panel, with Node.js for Gamecast. See "Running in Docker" in README.md.
FROM node:24-bookworm-slim

# git downloads and updates Gamecast; tini passes Docker's stop signal on and cleans up after child processes
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git python3 tini tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY gamehost_core.py gamehost_web.py gamehost_shim.js LICENSE ./
COPY assets ./assets
COPY web ./web

# Settings, leagues, logs and Gamecast itself live here; everything else in the container is disposable
RUN mkdir /data && chown node:node /data
VOLUME /data

# How the panel hands container settings to docker-helper.sh (see compose.yaml)
RUN mkdir -p /control/request /control/status && chown node:node /control/request && chmod 700 /control/request

ENV GAMEHOST_DATA=/data \
    GAMEHOST_HOST=0.0.0.0 \
    GAMEHOST_PORT=8080 \
    GAMEHOST_PORTS=3000-3009 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER node
EXPOSE 8080 3000-3009
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s \
  CMD ["python3", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['GAMEHOST_PORT'] + '/healthz', timeout=8)"]

ENTRYPOINT ["tini", "--"]
CMD ["python3", "gamehost_web.py"]
