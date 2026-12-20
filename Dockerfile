FROM python:3.12-slim

ARG UID=1000
ARG GID=1000

# git for versions and auto-commits; Claude Code needs ripgrep and bash; tini passes signals on properly.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl ca-certificates bash ripgrep openssh-client tini tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g "${GID}" nightshift \
    && useradd -m -u "${UID}" -g "${GID}" -s /bin/bash nightshift \
    && mkdir -p /data /projects && chown nightshift:nightshift /data /projects

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static

USER nightshift
# The official Claude Code installer: a native binary in ~/.local/bin that updates itself.
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && git config --global --add safe.directory '*'

ENV PATH="/home/nightshift/.local/bin:${PATH}" \
    NIGHTSHIFT_HOST=0.0.0.0 \
    NIGHTSHIFT_PORT=8787 \
    NIGHTSHIFT_DATA_DIR=/data \
    NIGHTSHIFT_PROJECTS_ROOT=/projects \
    PYTHONUNBUFFERED=1

EXPOSE 8787
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "app"]
