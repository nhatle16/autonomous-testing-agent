# Base image
FROM python:3.14-slim

RUN pip install --no-cache-dir pytest pytest-asyncio

# Create non-root user named 'sandbox' with UID 1000
RUN useradd -m -u 1000 sandbox

# Disable Python bytecode and buffering
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /work
USER sandbox
