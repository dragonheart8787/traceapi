# TraceAPI

**Local-first Proof-based Time-Travel API with Shareable Proof Bundles**

TraceAPI is a local runtime that lets you fetch, snapshot, parse, and diff web data — producing immutable, verifiable **Proof Bundles** that anyone can independently verify without trusting a central server.

## Features

- **REST API** on localhost for programmatic access
- **Time-travel queries**: `latest`, `at(timestamp)`, `diff(run_a, run_b)`
- **Immutable Proof Chain**: every run produces a hash-chained proof
- **`.proof.zip` Export/Import**: offline-verifiable evidence bundles
- **Pipeline versioning**: every spec change creates a new immutable version
- **SSRF protection**: private IP / DNS rebinding guards built-in
- **Content-Addressed Storage**: deduplication by SHA-256

## Quick Start

```bash
pip install -e ".[dev]"

# Initialize data directory and start the API server
traceapi init
traceapi serve

# In another terminal, start the worker
traceapi worker
```

The API is available at `http://localhost:8787`. Use the `/docs` endpoint for interactive Swagger UI.

## CLI Commands

| Command | Description |
|---------|-------------|
| `traceapi init` | Initialize `traceapi_home` directory and database |
| `traceapi serve` | Start the FastAPI server (`--workers N` for scaling) |
| `traceapi worker` | Start the background task worker (in-process) |
| `traceapi celery-worker` | Start Celery worker (distributed, requires Redis) |
| `traceapi scheduler` | Start cron scheduler (Redis lock for single leader) |
| `traceapi export <proof_id>` | Export a proof bundle to `.proof.zip` |
| `traceapi import <path>` | Import a `.proof.zip` bundle |
| `traceapi verify <path>` | Verify a `.proof.zip` bundle offline |

## API Overview

All endpoints are prefixed with `/v1`.

### Auth
- `Authorization: Bearer <API_KEY>`

### Datasets
- `POST /v1/datasets` — create dataset
- `GET /v1/datasets` — list datasets
- `GET /v1/datasets/{id}` — get dataset
- `PATCH /v1/datasets/{id}` — update dataset
- `DELETE /v1/datasets/{id}` — delete dataset

### Sources & Pipelines
- `POST /v1/sources` — create source
- `POST /v1/pipelines` — create pipeline version
- `POST /v1/datasets/{id}/bind` — bind source + pipeline to dataset

### Runs
- `POST /v1/datasets/{id}/runs` — trigger a run (202 Accepted)
- `GET /v1/runs/{run_id}` — get run status and results

### Data (Time-Travel)
- `GET /v1/datasets/{id}/data?latest=true`
- `GET /v1/datasets/{id}/data?at=<ISO_TIME>`
- `GET /v1/datasets/{id}/diff?from=<run_id>&to=<run_id>&type=table`

### Proofs
- `GET /v1/proofs/{proof_id}` — get proof metadata
- `POST /v1/proofs/{proof_id}/replay` — replay with same snapshot

### Bundles
- `POST /v1/proofs/{proof_id}/export` — export `.proof.zip`
- `POST /v1/bundles/import` — import bundle
- `GET /v1/bundles/{bundle_id}/verify` — verify bundle integrity

## Scaling

For production or multi-worker deployment, see [docs/SCALING.md](docs/SCALING.md).

```bash
# Docker Compose 完整可擴展堆疊
docker compose up -d --build
```

## Architecture

```
traceapi serve (FastAPI)  <-->  SQLite (metadata)
        |                        |
   REST API               Content-Addressed Store (objects/)
        |
traceapi worker  <-->  Pipeline Runner
        |                 |
    fetch (http/playwright)
    snapshot + normalize
    parse (html_table/json)
    transform (optional)
    output (json/csv)
    diff (json/table)
    proof (hash chain)
```

## License

MIT
