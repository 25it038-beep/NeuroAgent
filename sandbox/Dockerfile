FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm git && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 10001 sandbox
USER sandbox
WORKDIR /workspace
