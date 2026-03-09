FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir -e ".[postgres,redis,celery,s3,metrics]"

ENV TRACEAPI_HOME=/data
VOLUME /data

EXPOSE 8787

CMD ["traceapi", "serve", "--host", "0.0.0.0"]
