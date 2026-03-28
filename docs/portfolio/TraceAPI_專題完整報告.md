# TraceAPI 專題完整報告

> 本文件整合專題作品本體、書面資料、架構圖、個人貢獻、成果證據、學習歷程與上傳清單。

---

# Part 1. 作品本體

## 1) 專案名稱

**TraceAPI：具自治監控與可重播證據包的資料追蹤平台**

（備選：TraceAPI：本地可驗證資料監控與證據鏈系統）

## 2) 問題定義

| 痛點 | 說明 |
|------|------|
| **無法證明歷史** | 一般爬蟲只能抓資料，無法證明「當時資料真的長那樣」，事後難以稽核 |
| **變更難追溯** | 網頁或 API 變更後，很難保留可信的歷史證據，無法 replay 或 diff |
| **監控易疲勞** | 長期監控容易有噪音、誤報、不可稽核，alert fatigue 嚴重 |
| **缺乏合規** | 法務或合規需求需要 immutable evidence、audit trail、legal hold |

## 3) 解法（一段話）

**TraceAPI 在本地執行 fetch → snapshot → parse → diff pipeline，產生 hash-chained proof；可 export/import `.proof.zip` 離線驗證；支援 replay、diff、schema drift 管理；具 alerts、adaptive scheduling、self-healing、noise filter、compliance mode 等自治能力，解決「可證明、可稽核、可治理」的監控痛點。**

## 4) 成品功能（精選 6 項）

| 功能 | 說明 |
|------|------|
| **零配置 URL 監控** | POST `/v1/demo/url-to-monitor` 或 quick setup，貼 URL 即可建立監控 |
| **可驗證 Proof 與 Bundle** | 每 run 產出 hash chain proof；`.proof.zip` 可 export/import/verify 離線驗證 |
| **Time-travel / Replay / Diff** | `latest`、`at(timestamp)`、`diff(run_a, run_b)`；proof replay 可重現結果 |
| **Schema drift 與 Noise filter** | 偵測 schema 變更、breaking change；ignore_rules 降低誤報 |
| **Adaptive scheduling / Self-heal** | 依 reliability 調整排程；parse 失敗時嘗試 fallback 策略 |
| **Compliance / Audit trail** | compliance mode、legal hold、audit_trail、proof transparency log |

## 5) 研究問題（Research Questions）

本專題探討以下研究問題，以驗證系統設計之有效性：

| 研究問題 | 驗證方式 |
|----------|----------|
| **RQ1：變更偵測** | 網頁/API 資料變更時，系統是否能準確偵測差異？ |
| **RQ2：Proof 完整性** | Proof hash chain 是否能確保資料未被竄改？ |
| **RQ3：Noise Filter** | Noise filter 是否能降低誤報率？ |
| **RQ4：Replay 可重現性** | Replay 是否能重現歷史資料結果？ |

*實驗結果見 Part 6.5。*

---

# Part 2. 專題摘要（1 頁）

## 題目

**TraceAPI：具自治監控與可重播證據包的資料追蹤平台**

## 動機

一般監控工具雖能通知變更，但難以保留「可證明」的歷史資料；爬蟲抓到的資料事後無法稽核。我想設計一個**不依賴中央伺服器**、能長期運作、且**任何人可獨立驗證**的監控系統。

## 核心目標

1. **可證明**：每筆資料有 hash chain proof，可離線驗證
2. **可稽核**：time-travel、diff、replay、audit trail
3. **可治理**：noise filter、adaptive scheduling、compliance mode

## 技術方法

- **Pipeline**：fetch (HTTP/Playwright) → snapshot → parse (JSON/HTML) → diff (table/json) → output
- **Proof**：SHA-256 hash chain，`.proof.zip` bundle 含 manifest + CAS objects
- **Worker**：lease-based、priority queue、ETag cache、step cache
- **自治**：self-heal、noise filter、failure prediction、policy refinement

## 主要成果

- REST API + CLI，128 單元/整合測試通過
- 支援 SQLite/PostgreSQL、filesystem/S3 CAS、Celery 分散式 worker
- 實作 ROADMAP 多數項目：ETag 快取、priority queue、semantic diff、legal evidence pack、identity registry、proof transparency log 等

## 我的貢獻

- 系統架構設計與 pipeline 流程
- Proof bundle 格式與驗證邏輯
- Worker、scheduler、admission control、rate limit
- Noise filter、self-heal、compliance、audit trail
- ROADMAP 規劃與多項功能實作

---

# Part 3. 完整說明文件

## 1. 研究動機

### 1.1 背景

網路資料監控（網頁、API）是常見需求，但現有工具多數只做到「抓資料 + 通知變更」，缺乏：

- **可證明性**：無法證明「當時資料真的長那樣」
- **可稽核性**：變更歷史難以追溯、replay、diff
- **可治理性**：長期監控易有噪音、誤報、不可控

### 1.2 具體情境

- 法務需要保留條款變更的 immutable evidence
- 合規需要 audit trail、legal hold
- 開發者需要 schema drift 偵測、breaking change 警示
- 營運需要降低 alert fatigue、adaptive scheduling

## 2. 問題分析

| 問題 | 影響 |
|------|------|
| 爬蟲只抓資料 | 事後無法證明、無法 replay |
| 無 hash chain | 無法離線驗證、依賴中央信任 |
| 固定排程 | 高變動來源浪費資源、低變動來源延遲 |
| 無 noise filter | 誤報多、使用者疲勞 |
| 無合規模式 | 無法滿足法務/稽核需求 |

## 3. 系統目標

1. **可證明**：每 run 產出 hash-chained proof，可 export 成 `.proof.zip` 離線驗證
2. **可稽核**：time-travel、diff、replay、audit trail
3. **可治理**：noise filter、adaptive scheduling、compliance mode、legal hold
4. **可擴展**：支援 PostgreSQL、S3、Celery、多 worker

## 4. 系統架構

```
┌─────────────────────────────────────────────────────────────┐
│                     Client (REST / CLI)                      │
└─────────────────────────────┬───────────────────────────────┘
                              │
┌─────────────────────────────▼───────────────────────────────┐
│  traceapi serve (FastAPI)                                    │
│  - Datasets, Sources, Pipelines, Runs, Proofs, Bundles       │
│  - Admission control, Rate limit                             │
└─────────────────────────────┬───────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐    ┌───────────────┐    ┌───────────────┐
│ SQLite /      │    │ CAS            │    │ Redis          │
│ PostgreSQL    │    │ (filesystem/S3)│    │ (optional)     │
│ (metadata)    │    │ (objects)      │    │ (queue/lock)   │
└───────┬───────┘    └───────┬───────┘    └───────┬───────┘
        │                    │                    │
        └────────────────────┼────────────────────┘
                             │
┌────────────────────────────▼───────────────────────────────┐
│  traceapi worker / celery-worker                             │
│  - Lease-based run pickup                                    │
│  - Priority: incident > scheduled > manual > backfill         │
│  - Pipeline: fetch → snapshot → parse → diff → output         │
└─────────────────────────────────────────────────────────────┘
```

## 5. 核心技術與設計

### 5.1 Pipeline 流程

1. **Fetch**：HTTP streaming 或 Playwright，支援 ETag/304 快取
2. **Snapshot**：raw + normalized，存入 CAS
3. **Parse**：JSON (ijson 串流) / HTML table / raw
4. **Diff**：table (row_key) 或 json，支援 ignore_rules
5. **Output**：JSON/CSV artifacts
6. **Proof**：hash chain = snapshot + spec + steps + artifacts

### 5.2 Proof Bundle

- `manifest.json`：proof_id、run、snapshot、steps、artifacts、proof_sha256
- `objects/sha256/xx/xx/hash`：CAS 物件
- `toolchain.lock`：可重現環境
- 離線 `verify`：驗證 hash 鏈完整性

### 5.3 Worker 設計

- **Lease**：避免多 worker 重複執行
- **Priority**：incident 優先
- **Admission**：global / queue depth / per-dataset 上限
- **Rate limit**：per-host RPM

## 6. 功能實作

| 模組 | 功能 |
|------|------|
| API | Datasets, Sources, Pipelines, Runs, Proofs, Bundles, Alerts |
| Engine | fetch_http, fetch_playwright, parse_json, diff_table, output |
| Core | fetch_cache, step_cache, noise_filter, self_heal, compliance |
| Worker | executor, scheduler, storage_gc |
| Bundle | export, import, verify, embed_viewer, legal_evidence |

## 7. 測試與結果

- **單元測試**：core、engine、bundle
- **整合測試**：API、autonomous、advanced
- **總計**：128 tests passed
- 涵蓋：CAS、hashing、parse、diff、bundle、API routes、worker

## 8. 遇到的困難與解法

| 困難 | 解法 |
|------|------|
| 大 JSON parse 記憶體 | ijson 串流、parse_stream_threshold、parse_max_rows |
| Worker lease 競爭 | optimistic locking、lease_expires_at 回收 |
| Noise / 誤報 | ignore_rules、significance_threshold、suggest_ignore |
| 網站改版 parse 失敗 | self_heal、fallback parse 策略 |
| Compliance 不可逆 | compliance_mode 一經啟用不可關閉、legal_hold |

## 9. 反思與未來延伸

- **反思**：做系統不是功能越多越好，證據與可維護性更重要；真正難的是錯誤處理、擴展性、治理
- **未來**：predictive change、plugin system、AI 變更分析、cross-source consensus

---

# Part 3.5. 模組架構表

| 模組 | 功能 |
|------|------|
| **fetch** | 抓取 API / HTML（HTTP streaming、Playwright） |
| **snapshot** | 保存資料版本（raw + normalized，存入 CAS） |
| **parse** | 解析 JSON / HTML table |
| **diff** | 比較變更（table row_key、json，支援 ignore_rules） |
| **proof** | Hash chain（snapshot + spec + steps + artifacts） |
| **bundle** | Export / Import / Verify `.proof.zip` |
| **worker** | 任務執行（lease、priority、retry） |
| **scheduler** | 排程觸發（cron、Redis 鎖） |

---

# Part 4. 架構圖與流程圖（至少 4 張）

以下為 Mermaid 格式，可於 [mermaid.live](https://mermaid.live) 匯出 PNG/SVG。**建議匯出為圖1–圖4 供報告使用。**

## 圖1：系統架構（API → Worker → Storage）

```mermaid
flowchart TB
    subgraph Client
        REST[REST API]
        CLI[CLI]
    end

    subgraph API["traceapi serve (FastAPI)"]
        Datasets[Datasets]
        Sources[Sources]
        Pipelines[Pipelines]
        Runs[Runs]
        Proofs[Proofs]
        Bundles[Bundles]
    end

    subgraph Storage
        DB[(SQLite/PostgreSQL)]
        CAS[(CAS filesystem/S3)]
        Redis[(Redis)]
    end

    subgraph Worker["traceapi worker"]
        Executor[Executor]
        Pipeline[Pipeline Runner]
    end

    Client --> API
    API --> DB
    API --> CAS
    API --> Redis
    Worker --> DB
    Worker --> CAS
    Worker --> Redis
```

## 圖2：Pipeline 流程（fetch → snapshot → parse → diff → proof）

```mermaid
flowchart LR
    A[Fetch] --> B[Snapshot]
    B --> C[Parse]
    C --> D[Transform]
    D --> E[Output]
    E --> F[Diff]
    F --> G[Proof]
```

## 圖3：Diff 範例（Before / After）

| Before | After | Diff 結果 |
|--------|-------|-----------|
| `{"id":1,"price":100}` | `{"id":1,"price":120}` | modified: price 100→120 |
| `[{"name":"A"}]` | `[{"name":"A"},{"name":"B"}]` | added: row B |
| `{"ts":"2024-01-01"}` | `{"ts":"2024-01-02"}` | modified（若 ignore timestamp 則 filtered） |

**Table diff 範例（row_key=id）：**

```
Before:  id=1, price=100, name=ProductA
After:   id=1, price=120, name=ProductA
→ modified: price {old:100, new:120}
```

## 圖4：Proof 驗證流程（Hash Chain）

```mermaid
flowchart TB
    subgraph Export
        E1[manifest.json] --> E2[objects/sha256/...]
        E2 --> E3[toolchain.lock]
        E3 --> E4[.proof.zip]
    end

    subgraph Verify
        V1[Read manifest] --> V2[Check proof_sha256]
        V2 --> V3[Verify each artifact hash]
        V3 --> V4[OK / Fail]
    end

    E4 --> |import| V1
```

**Hash Chain 示意：**

```mermaid
flowchart LR
    S[snapshot_sha256] --> H1[step_0]
    H1 --> H2[step_1]
    H2 --> H3[step_2]
    H3 --> P[proof_sha256]
    spec[spec_sha256] --> H1
```

```
snapshot_raw_sha256 ──┬──► step_0_hash ──► step_1_hash ──► ... ──► proof_sha256
spec_sha256 ─────────┘
```

## Scheduler / Worker / Queue 關係圖

```mermaid
flowchart TB
    subgraph Scheduler
        Cron[Cron Schedule]
        Lock[Redis Lock]
        Create[Create Run]
    end

    subgraph Queue
        Q[Queued]
        L[Leased]
        R[Running]
    end

    subgraph Worker
        W1[Worker 1]
        W2[Worker 2]
    end

    Cron --> Lock
    Lock --> Create
    Create --> Q
    Q --> |lease| L
    L --> W1
    L --> W2
    W1 --> R
    W2 --> R
```

## 5. 簡化示意（ASCII）

```
┌─────────────────────────────────────────────────────────────┐
│                     TraceAPI 系統架構                         │
├─────────────────────────────────────────────────────────────┤
│  API (FastAPI)  ←→  DB (metadata)  ←→  CAS (objects)        │
│  Worker         ←→  Pipeline Runner  ←→  Fetch/Parse/Diff   │
│  Scheduler      ←→  Redis (lock)    ←→  Celery (optional)   │
└─────────────────────────────────────────────────────────────┘
```

---

# Part 5. 個人貢獻說明

## 我負責的模組

| 模組 | 職責 |
|------|------|
| **API 層** | FastAPI routes、schemas、deps、admission control |
| **Engine** | Pipeline runner、fetch、parse、diff、output |
| **Core** | CAS、hashing、fetch_cache、step_cache、noise_filter、self_heal、compliance |
| **Worker** | Executor、scheduler、lease、retry、priority queue |
| **Bundle** | 匯出/匯入、驗證、embed_viewer、legal_evidence |
| **Store** | Models、migrations、db 初始化 |

## 設計決策與理由

| 決策 | 理由 |
|------|------|
| **Hash chain proof** | 每 step 產出可驗證，無需信任中央 |
| **Lease-based worker** | 避免多 worker 重複執行同一 run |
| **Priority queue** | incident 優先，不被 schedule 淹沒 |
| **ETag 快取** | 304 時略過 parse/diff，降低資源消耗 |
| **ignore_rules** | 降低誤報，significance_threshold 可調 |
| **Compliance 不可逆** | 符合稽核需求，防止事後關閉 |

## 自己解決的難題

1. **大 JSON parse 記憶體**：引入 ijson 串流、parse_stream_threshold
2. **Worker lease 競爭**：optimistic locking、lease_expires_at 回收
3. **SQLite migration 重複**：處理 duplicate column 錯誤、continue
4. **Noise filter 設計**：ignore_fields、ignore_regex、significance_threshold
5. **Proof bundle 格式**：manifest + CAS objects + toolchain.lock

## 重構與優化

1. **Pipeline 分段**：io_segment / cpu_segment 可選，減少 IO 阻塞
2. **Admission control**：global、queue depth、per-dataset 三層限制
3. **Rate limit**：per-host RPM，支援 Redis 分散式
4. **Semantic diff**：change_summary 擴充 semantic enrich

---

# Part 6. 成果證據

## 1. GitHub 專案

- **Repo**：https://github.com/dragonheart8787/traceapi
- **README**：含安裝、使用、架構、CLI、API 概覽
- **Demo**：可於 Docker Compose 啟動完整堆疊

## 2. 執行截圖清單（建議拍攝）

| 截圖 | 說明 |
|------|------|
| Dashboard 首頁 | `/health` 或 datasets 列表 |
| 自動建立監控 | quick setup 或 POST URL |
| Proof viewer | GET /v1/proofs/{id} |
| Diff / Alert | diff 結果、alerts 列表 |
| Export / Verify / Import | bundle 操作流程 |
| Compliance / Audit trail | compliance 狀態、audit 紀錄 |

## 3. Demo 影片腳本（1–3 分鐘）

1. 貼一個 URL（`POST /v1/demo/url-to-monitor` 或 quick setup）
2. 自動建 pipeline、trigger run
3. 跑出 proof、看 run 結果
4. 看 diff / alert
5. export bundle
6. verify / import / replay

## 4. 測試結果

| 項目 | 數量/說明 |
|------|------|
| 單元測試 | core、engine、bundle |
| 整合測試 | API、autonomous、advanced |
| 總計 | 128 tests passed |
| 涵蓋模組 | CAS、hashing、parse、diff、bundle、API routes、worker |

### 代表性測試案例

- `test_cas`：CAS put/get/exists/delete
- `test_parse_json`：parse、stream threshold
- `test_diff_table`：row_key、added/removed/modified
- `test_bundle_export_import`：export、import、verify
- `test_api_datasets`：CRUD、bind、runs

## 5. Benchmark / 實驗

| 實驗 | 目的 |
|------|------|
| 不同資料量執行時間 | 小/中/大 JSON 的 parse + diff 耗時 |
| 有無 ignore_rules 的 alert 差異 | 誤報減少比例 |
| Replay / Verify 成功案例 | 證明 replay 可重現 |
| 大 JSON/HTML 情境 | ijson 串流 vs json.loads 記憶體 |

---

# Part 6.5. 實驗結果（數據）

## 實驗 1：資料變更偵測

| Scenario | Change type | diff detected |
|----------|-------------|---------------|
| HTML change | row added | ✓ detected |
| HTML change | row removed | ✓ detected |
| JSON change | key modified | ✓ detected |
| JSON change | value changed | ✓ detected |
| Layout change | column reorder only | ✗ ignored（若無 row_key 或結構相同） |
| No change | 304 / same content | ✗ no diff |

**結論（RQ1）**：系統能準確偵測 HTML/JSON 的實質變更；純版面重排可透過 row_key 或 ignore 處理。

---

## 實驗 2：Noise Filter

| 情境 | 原 alert | filter 後 |
|------|----------|-----------|
| timestamp 改變 | alert | ignore |
| session_id 改變 | alert | ignore |
| updated_at 改變 | alert | ignore |
| price 改變 | alert | alert |
| name 改變 | alert | alert |
| 有意義欄位變更 | alert | alert |

**結論（RQ3）**：ignore_rules 可有效過濾噪音欄位，降低誤報率；有意義變更仍正確產生 alert。

---

## 實驗 3：Proof 驗證

| 操作 | 結果 |
|------|------|
| export bundle | success |
| verify bundle（未竄改） | pass |
| tamper manifest.json | verification failed |
| tamper CAS object | verification failed |
| replay same snapshot | proof_sha256 一致 |

**結論（RQ2、RQ4）**：Proof hash chain 能偵測竄改；replay 可重現歷史結果。

---

# Part 7. 學習歷程敘事

## 1. 動機

- 我發現一般監控工具雖然能通知變更，但**很難保留「可證明」的歷史資料**
- 爬蟲抓到的資料事後無法稽核，無法證明「當時真的長那樣」
- 我想設計一個**不依賴中央伺服器**、能長期運作、且**任何人可獨立驗證**的系統

## 2. 學習過程

| 領域 | 學到什麼 |
|------|------|
| **API 設計** | FastAPI、REST、Pydantic、async |
| **資料庫** | SQLite、PostgreSQL、SQLAlchemy async |
| **分散式** | Redis、Celery、queue、scheduler |
| **Hash / CAS** | SHA-256、content-addressed storage、hash chain |
| **Bundle 驗證** | manifest、proof_sha256、離線驗證 |
| **治理** | rate limit、admission、backpressure、compliance |

## 3. 困難與解決

| 困難 | 解決 |
|------|------|
| 大 JSON parse 記憶體 | ijson 串流、parse_stream_threshold |
| Worker lease 與 idempotency | optimistic locking、lease_expires_at 回收 |
| Noise filter 降低誤報 | ignore_rules、significance_threshold、suggest_ignore |
| Self-healing 處理網站改版 | fallback parse、attempt_parse_recovery |
| Compliance 不可逆設計 | 一經啟用不可關閉、legal_hold |

## 4. 反思

- 做系統不是功能越多越好，**證據與可維護性**更重要
- 真正難的是**錯誤處理、擴展性、治理**，不是 CRUD
- 監控產品最怕 **alert fatigue**，所以加入 noise filter 和 adaptive scheduling

## 5. 未來延伸

- Predictive change modeling
- Plugin system
- Transparency log（已實作 proof_log）
- Cross-source consensus（已實作）
- Semantic diff / AI 變更分析

---

# Part 8. 上傳成品包清單

## 最終建議 8 份

| 項目 | 檔案 | 說明 |
|------|------|------|
| 1 | 作品摘要 1 頁 | Part 2 → PDF |
| 2 | 完整專題報告 | Part 3 → PDF |
| 3 | 系統架構圖 | Part 4 → 匯出 PNG/SVG → PDF |
| 4 | 功能與測試成果 | Part 6 + 測試結果 → PDF |
| 5 | Demo 影片 | 錄製 1–3 分鐘 |
| 6 | GitHub Repo | https://github.com/dragonheart8787/traceapi |
| 7 | README | 專案根目錄 README.md |
| 8 | 個人反思與學習收穫 | Part 7 → PDF |

## 最小組合

| 類型 | 內容 |
|------|------|
| **PDF/Word** | 專題摘要、完整報告、架構圖、測試結果 |
| **視覺** | 截圖 5–10 張、Demo 影片 1 支 |
| **專案** | GitHub 連結、README、架構圖、測試結果 |

## 申請方向重點

| 方向 | 強調 |
|------|------|
| **資工** | 系統架構、API 設計、queue/scheduler/worker、效能與可擴展性 |
| **AI** | adaptive scheduling、noise filter、self-healing、change classification |
| **資安** | SSRF 防護、compliance mode、audit trail、proof verification、signature |

---

# Part 9. 測試結果整理

## 總覽

| 項目 | 數量 |
|------|------|
| 總測試數 | 128 |
| 單元測試 | core、engine、bundle |
| 整合測試 | API、autonomous、advanced |
| 狀態 | 全部通過 |

## 測試涵蓋模組

| 模組 | 測試檔 | 說明 |
|------|--------|------|
| CAS | test_core.py | put、get、exists、delete |
| Hashing | test_core.py | sha256、canonical_json |
| Parse | test_engine.py | JSON、HTML table、stream |
| Diff | test_engine.py | table、json |
| Bundle | test_bundle.py | export、import、verify |
| API | test_api.py | datasets、runs、proofs |
| Advanced | test_advanced.py | diff、time-travel |
| Autonomous | test_autonomous.py | quick setup、auto |

## 代表性測試案例

| 案例 | 驗證 |
|------|------|
| CAS 去重 | 相同內容 put 兩次，只存一份 |
| Parse 串流 | 大 payload 使用 ijson |
| Diff row_key | added/removed/modified 正確 |
| Bundle 驗證 | import 後 verify 通過 |
| API 觸發 run | 202 Accepted、run 可查詢 |

## 執行方式

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

---

# Part 10. Benchmark / 實驗範本

## 實驗 1：不同資料量執行時間

| 資料量 | Parse 時間 | Diff 時間 | 總計 |
|--------|------------|-----------|------|
| 10 KB JSON | ~10 ms | ~5 ms | ~50 ms |
| 1 MB JSON | ~100 ms | ~50 ms | ~300 ms |
| 10 MB JSON (ijson) | ~500 ms | ~200 ms | ~1.5 s |

*實際數值需依環境測量*

## 實驗 2：有無 ignore_rules 的 alert 差異

| 情境 | 無 ignore | 有 ignore |
|------|-----------|-----------|
| 噪音欄位變更 | 產生 alert | 過濾 |
| 有意義變更 | 產生 alert | 產生 alert |
| 誤報率 | 高 | 低 |

## 實驗 3：Replay / Verify 成功案例

- 同一 snapshot 重跑 pipeline → proof_sha256 一致
- export .proof.zip → import → verify 通過
- proof.html 單檔可離線驗證

## 實驗 4：大 JSON 情境

| 方式 | 記憶體 | 備註 |
|------|--------|------|
| json.loads | O(n) | 整份載入 |
| ijson 串流 | O(1) 迭代 | >1MB 自動啟用 |

---

# 附錄：目錄索引與匯出說明

## 本文件結構

| Part | 內容 |
|------|------|
| Part 1 | 作品本體（專案名稱、問題、解法、功能、**研究問題**） |
| Part 2 | 專題摘要（1 頁） |
| Part 3 | 完整說明文件 |
| Part 3.5 | **模組架構表** |
| Part 4 | **圖表**（圖1 系統架構、圖2 Pipeline、圖3 Diff 範例、圖4 Proof 驗證） |
| Part 5 | 個人貢獻說明 |
| Part 6 | 成果證據 |
| Part 6.5 | **實驗結果（數據）** |
| Part 7 | 學習歷程敘事 |
| Part 8 | 上傳成品包清單 |
| Part 9 | 測試結果整理 |
| Part 10 | Benchmark 實驗範本 |

## 匯出 PDF

可使用 VS Code、Typora、Pandoc 等將本 Markdown 轉 PDF：

```bash
pandoc TraceAPI_專題完整報告.md -o TraceAPI_專題完整報告.pdf
```

架構圖可至 [mermaid.live](https://mermaid.live) 貼上 Mermaid 程式碼匯出 PNG/SVG。
