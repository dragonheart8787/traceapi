# TraceAPI

> **具自治監控與可重播證據包的資料追蹤平台**
>
> A local-first, proof-based web monitoring platform — every fetch produces a verifiable, tamper-evident evidence chain that anyone can verify offline.

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-128%20passed-brightgreen)](#testing)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

---

## 解決什麼問題？

| 痛點 | TraceAPI 的解法 |
|------|----------------|
| 爬蟲抓資料，但**無法證明當時長這樣** | 每 run 產出 SHA-256 hash chain proof |
| 變更難追溯，**無法 replay 或 diff** | time-travel、diff、proof replay |
| 長期監控**誤報多、alert fatigue** | noise filter、adaptive scheduling |
| 法務合規需要 **immutable evidence** | compliance mode、legal hold、audit trail |

---

## 核心功能

| 功能 | 說明 |
|------|------|
| 🔗 **Proof Hash Chain** | 每次 run 產出不可竄改的 hash chain proof |
| 📦 **Bundle Export/Import/Verify** | `.proof.zip` 可離線驗證，無需信任中央 |
| ⏪ **Time-Travel & Replay** | `latest`、`at(timestamp)`、`diff(run_a, run_b)` |
| 🧹 **Noise Filter** | ignore_rules 降低噪音欄位誤報 |
| 🔄 **Adaptive Scheduling** | 依 reliability 自動調整排程 |
| 🛡️ **Compliance Mode** | audit trail、legal hold、immutable storage |
| 🤖 **Self-Healing** | parse 失敗時自動嘗試 fallback 策略 |
| 🚀 **Scalable** | SQLite/PostgreSQL、filesystem/S3、Celery 分散式 worker |

---

## 快速開始

### 安裝

```bash
git clone https://github.com/dragonheart8787/traceapi.git
cd traceapi
pip install -e ".[dev]"
```

### 啟動

```bash
# 初始化資料目錄與資料庫
traceapi init

# 啟動 API server（另一個終端執行 worker）
traceapi serve
traceapi worker
```

API 在 `http://localhost:8787`，Swagger UI：`http://localhost:8787/docs`

### Docker Compose（含完整堆疊）

```bash
docker compose up -d --build
# 包含 API、2 個 worker、scheduler、PostgreSQL、Redis
```

---

## 系統架構

```
Client (REST / CLI)
        │
┌───────▼────────────────────────────────────────┐
│  traceapi serve (FastAPI)                       │
│  Datasets · Sources · Pipelines · Runs · Proofs │
│  Admission control · Rate limit                 │
└───────┬──────────────────────────┬─────────────┘
        │                          │
   ┌────▼─────┐             ┌──────▼──────┐
   │ SQLite / │             │ CAS objects │
   │ Postgres │             │ (fs / S3)   │
   └──────────┘             └─────────────┘
        │
┌───────▼────────────────────────────────────────┐
│  traceapi worker                                │
│  fetch → snapshot → parse → diff → proof       │
│  Priority: incident > scheduled > manual        │
└────────────────────────────────────────────────┘
```

---

## Pipeline 流程

```
URL
 │
 ▼
Fetch (HTTP streaming / Playwright)  ← ETag cache (304 = skip)
 │
 ▼
Snapshot (raw + normalized → CAS)
 │
 ▼
Parse (JSON with ijson stream / HTML table)
 │
 ▼
Diff (table row_key / json) ← ignore_rules filter
 │
 ▼
Proof (SHA-256 hash chain: snapshot + spec + steps + artifacts)
 │
 ▼
.proof.zip Bundle (manifest + CAS objects + toolchain.lock)
```

---

## Proof 驗證

每個 `.proof.zip` 包含：

- `manifest.json`：proof_id、run、snapshot、steps、artifacts、proof_sha256
- `objects/sha256/xx/xx/<hash>`：CAS 內容物件
- `toolchain.lock`：可重現環境

```bash
# 離線驗證
traceapi verify path/to/bundle.proof.zip

# 驗證失敗 → 資料被竄改
# 驗證通過 → hash chain 完整
```

---

## CLI 指令

| 指令 | 說明 |
|------|------|
| `traceapi init` | 初始化 `traceapi_home` 目錄與資料庫 |
| `traceapi serve` | 啟動 FastAPI server（`--workers N` 多程序） |
| `traceapi worker` | 啟動 background task worker |
| `traceapi celery-worker` | 啟動 Celery worker（需 Redis） |
| `traceapi scheduler` | 啟動 cron scheduler（Redis 鎖單一領導者） |
| `traceapi export <proof_id>` | 匯出 `.proof.zip` |
| `traceapi import <path>` | 匯入 bundle |
| `traceapi verify <path>` | 離線驗證 bundle |
| `traceapi export-html <proof_id>` | 匯出單檔 `proof.html`（可離線瀏覽） |

---

## API 端點

所有端點前綴 `/v1`，需 `Authorization: Bearer <API_KEY>`。

| 群組 | 端點 |
|------|------|
| **Datasets** | `POST/GET/PATCH/DELETE /v1/datasets` |
| **Sources** | `POST /v1/sources` |
| **Pipelines** | `POST /v1/pipelines` |
| **Runs** | `POST /v1/datasets/{id}/runs`（202 Accepted）|
| **Time-Travel** | `GET /v1/datasets/{id}/data?latest=true` |
| **Diff** | `GET /v1/datasets/{id}/diff?from=<id>&to=<id>` |
| **Proofs** | `GET /v1/proofs/{id}` · `POST .../replay` |
| **Bundles** | `POST .../export` · `POST /v1/bundles/import` · `GET .../verify` |
| **Alerts** | `GET /v1/alerts` |
| **Demo** | `POST /v1/demo/url-to-monitor` |

---

## 模組架構

```
src/traceapi/
├── api/          # FastAPI routes, schemas, deps, admission control
├── bundle/       # Export, import, verify, embed_viewer, legal_evidence
├── core/         # CAS, hashing, fetch_cache, step_cache,
│                 # noise_filter, self_heal, compliance, identity_registry
├── engine/       # Pipeline runner, fetch, parse, diff, output
│   └── steps/    # fetch_http, fetch_playwright, parse_json,
│                 # diff_table, diff_json, output_json_csv
├── store/        # Models, migrations (012 versions), db
├── ui/           # Proof viewer
└── worker/       # Executor, scheduler, storage_gc, celery
```

---

## 測試

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

| 測試 | 涵蓋範圍 |
|------|----------|
| `test_core.py` | CAS、hashing、parse、diff、noise_filter |
| `test_engine.py` | fetch、parse、diff、pipeline |
| `test_bundle.py` | export、import、verify |
| `test_api.py` | datasets、runs、proofs、bundles |
| `test_advanced.py` | time-travel、diff、schema drift |
| `test_autonomous.py` | quick setup、auto monitor |
| **總計** | **128 tests passed** ✅ |

---

## 可擴展部署

詳見 [docs/SCALING.md](docs/SCALING.md)。

| 元件 | 單機 | 多節點 |
|------|------|--------|
| 資料庫 | SQLite | PostgreSQL |
| CAS | 本機檔案系統 | S3 / MinIO |
| Worker | in-process | Celery + Redis |
| Scheduler | in-process | Redis 分散式鎖 |

---

## 環境變數（常用）

```bash
# 改用 PostgreSQL
TRACEAPI_DB_URL_OVERRIDE=postgresql+asyncpg://user:pass@host:5432/traceapi

# 改用 S3 CAS
TRACEAPI_STORAGE_BACKEND=s3
TRACEAPI_S3_BUCKET=traceapi-cas
TRACEAPI_S3_ENDPOINT_URL=http://minio:9000

# Redis（Celery / rate limit / scheduler lock）
TRACEAPI_REDIS_URL=redis://localhost:6379/0
TRACEAPI_USE_CELERY_WORKER=true
```

---

## 專題報告

完整書面資料、架構圖、實驗結果、學習歷程見 [docs/portfolio/TraceAPI_專題完整報告.md](docs/portfolio/TraceAPI_專題完整報告.md)。

---

## License

MIT
