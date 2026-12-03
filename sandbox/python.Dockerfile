# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp/sandbox

RUN groupadd -r sandbox --gid 10001 \
    && useradd -r -g sandbox --uid 10001 --home-dir /tmp/sandbox --shell /usr/sbin/nologin sandbox \
    && pip install --no-cache-dir \
        pytest==8.3.4 \
        pytest-asyncio==0.24.0 \
        httpx==0.28.1 \
        fastapi==0.115.6 \
        sqlalchemy==2.0.36 \
        pydantic==2.10.4 \
        ruff==0.8.4 \
        mypy==1.13.0 \
    && apt-get purge -y --auto-remove curl wget openssh-client 2>/dev/null || true \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
USER 10001:10001
ENTRYPOINT ["python3"]
