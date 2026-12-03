# syntax=docker/dockerfile:1
FROM node:22-slim

ENV NODE_ENV=test \
    HOME=/tmp/sandbox

RUN groupadd -r sandbox --gid 10001 \
    && useradd -r -g sandbox --uid 10001 --home-dir /tmp/sandbox --shell /usr/sbin/nologin sandbox \
    && corepack enable \
    && npm install -g vitest@2.1.8 typescript@5.7.2 \
    && rm -rf /var/lib/apt/lists/* /root/.npm

WORKDIR /workspace
USER 10001:10001
ENTRYPOINT ["node"]
