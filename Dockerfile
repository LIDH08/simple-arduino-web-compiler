FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    PORT=8095

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# arduino-cli (oficial). Para fixar versão: docker compose build --build-arg ARDUINO_CLI_VERSION=1.3.1
ARG ARDUINO_CLI_VERSION=latest
RUN if [ "$ARDUINO_CLI_VERSION" = "latest" ]; then \
      curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR=/usr/local/bin sh ; \
    else \
      curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR=/usr/local/bin sh -s "$ARDUINO_CLI_VERSION" ; \
    fi \
 && arduino-cli version

RUN pip install --no-cache-dir flask==3.* gunicorn==23.* requests

COPY app /app
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

VOLUME /data
EXPOSE 8095
HEALTHCHECK --interval=60s --timeout=5s --start-period=30m CMD curl -fs http://127.0.0.1:${PORT}/healthz || exit 1
ENTRYPOINT ["/entrypoint.sh"]
