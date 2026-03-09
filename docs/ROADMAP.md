# TraceAPI 世界級自治平台路線圖

基於既有架構，按 ROI 與落地難度分組的演進路線。本文件作為策略地圖，供排程與決策使用。

---

## A. 效能／穩定性核心升級（硬收益）🚀

### A1) True Streaming Pipeline（端到端串流）

| 項目 | 現狀 | 目標 |
|------|------|------|
| Fetch | 已 streaming | 維持 |
| Parse | ijson 串流後仍塞入 list | **改成 `Iterator[dict]`，early stop 即停止** |
| Diff | 需完整 list | **改為 consume iterator 並逐批 diff** |
| Output | 需完整 list | 改為 streaming write |

**落點**：`runner.py`、`runner_segments.py`、`parse_json.py`、`diff_json.py`、`output_json_csv.py`

**難度**：L  
**依賴**：無  
**優先**：⭐⭐⭐  
**效益**：大 JSON/大表 peak memory 從 O(n) 降到 O(1)，可處理 10x+ 規模資料

---

### A2) Multi-stage Queue + Priority

| 項目 | 現狀 | 目標 |
|------|------|------|
| Queue | 單一 Run.status=queued | **io_queue、cpu_queue、playwright_queue** |
| 順序 | `ORDER BY started_at` | **priority: incident > scheduled > manual > backfill** |
| 觸發來源 | 無標記 | Run 新增 `trigger_source` |

**落點**：`Run` model 新增 `priority`、`trigger_source`；`executor.py`、`scheduler.py`、`runs.py` 改為 priority-aware 選取

**難度**：M  
**依賴**：無  
**優先**：⭐⭐⭐  
**效益**：incident 不會被 schedule 淹沒，可用現有 `incident_mode` 標記

---

### A3) Adaptive Concurrency Controller

| 項目 | 現狀 | 目標 |
|------|------|------|
| 並行 | 固定 config | **依 CPU/RAM、queue_age、timeout 率動態調整** |
| 監控 | Prometheus | 新增 `queue_age`、`timeout_rate`、`cpu_usage` |

**落點**：`config.py`、`executor.py`、新模組 `core/adaptive_concurrency.py`

**難度**：M  
**依賴**：Metrics (已有)  
**優先**：⭐⭐  
**效益**：減少人工調參，高負載時自動降併發

---

### A4) Intelligent Cache (ETag/Last-Modified)

| 項目 | 現狀 | 目標 |
|------|------|------|
| Fetch | 每次完整下載 | **If-None-Match / If-Modified-Since** |
| 304 回應 | 無 | **產生 no-change proof 或跳過 run** |

**落點**：`fetch_http.py`、`Source` 或 `Run` 存 last_etag/last_modified；`runner.py` 短路邏輯

**難度**：S  
**依賴**：無  
**優先**：⭐⭐⭐  
**效益**：靜態或低變動來源可大幅降低成本

---

### A5) Partial Replay / Resume

| 項目 | 現狀 | 目標 |
|------|------|------|
| Replay | 全量重跑 | **step-level cache: snapshot_hash + pipeline_hash → 跳過 parse/diff** |
| Crash | 重跑整條 | **可從中斷 step 續跑** |

**落點**：新表 `step_cache`；`runner.py`、`runner_segments.py` 檢查 cache 並略過已計算 step

**難度**：L  
**依賴**：無  
**優先**：⭐⭐  
**效益**：Crash 恢復、重試成本降低

---

## B. 變更理解升級（把 diff 變成洞察）🧠

### B1) Semantic Diff

| 項目 | 現狀 | 目標 |
|------|------|------|
| Diff | raw op/path | **條款嚴/寬、數值趨勢、異常標記** |
| 輸出 | JSON diff | **人能讀的結論摘要** |

**落點**：`change_summary.py` 擴充；新增 `core/semantic_diff.py`

**難度**：L  
**依賴**：`change_summary` 已有  
**優先**：⭐⭐  

---

### B2) Change Clustering

| 項目 | 現狀 | 目標 |
|------|------|------|
| Alerts | 一 run 一 alert | **同站點、時間相近 alerts 聚類成 1 incident** |

**落點**：`alerting.py`、`incident.py`；依 dataset/source/時間做 clustering

**難度**：M  
**依賴**：Alerts 已 structured  
**優先**：⭐⭐  

---

### B3) Cross-source Consensus

| 項目 | 現狀 | 目標 |
|------|------|------|
| Dataset | 各自獨立 | **同一實體多 dataset 交叉驗證** |
| 偏離 | 無 | **單一來源偏離 → 標記低可信或疑似被封** |

**落點**：`cross_dataset.py` 擴充；`Dataset` 支援 `entity_id` 關聯

**難度**：M  
**依賴**：`cross_dataset` 已有骨架  
**優先**：⭐  

---

## C. 自治進化（reactive → proactive）🤖

### C1) Failure Prediction + Pre-emptive Heal

| 項目 | 現狀 | 目標 |
|------|------|------|
| Failure | 事後 retry | **依 reliability 預測下次失敗機率** |
| 行動 | 無 | **提前 self_heal_test、調頻率、fallback** |

**落點**：`failure_prediction.py`、`source_reliability.py` 擴充；scheduler 參考預測結果

**難度**：M  
**依賴**：已有 reliability、self_heal  
**優先**：⭐⭐  

---

### C2) Auto Ignore Refinement

| 項目 | 現狀 | 目標 |
|------|------|------|
| Ignore | 手動設定 | **依 ack/ignore 行為學習噪音欄位** |
| 建議 | 無 | **自動建議 + 審批流程** |

**落點**：`ignore_suggest.py`、`alert_feedback`；新增 ignore 行為收集與訓練邏輯

**難度**：M  
**依賴**：`ignore_rules`、`alert_feedback`  
**優先**：⭐⭐  

---

### C3) Adaptive Policy Engine

| 項目 | 現狀 | 目標 |
|------|------|------|
| Policy | 固定 | **依 critical 事件頻率建議 compliance/legal-hold** |
| Retention | 固定 | **incident 期間自動延長** |

**落點**：`policy_refinement.py`、`compliance.py`、`storage_gc.py`

**難度**：S  
**依賴**：`policy_refinement` 已有建議骨架  
**優先**：⭐  

---

## D. 信任網路升級 🔐

### D1) Identity Registry

| 項目 | 現狀 | 目標 |
|------|------|------|
| Endorsement | key 背書 | **key 綁 org/name/role metadata** |
| Rotation | 無 | **key rotation、revocation** |
| Viewer | proof 展示 | **Signed by whom + trust weight** |

**落點**：`signing.py`、`endorsements`；新表 `identities`

**難度**：M  
**依賴**：Endorsements 已有  
**優先**：⭐⭐  

---

### D2) Proof Transparency Log

| 項目 | 現狀 | 目標 |
|------|------|------|
| Proofs | DB 存 | **append-only 索引（本地或同步）** |
| 刪除 | 可刪 | **防偷偷刪除不利證據** |

**落點**：新表或 WAL；`audit_trail` 或專用 proof_log

**難度**：M  
**依賴**：`audit_trail` 已有 WAL  
**優先**：⭐⭐  

---

### D3) Multi-signature Proof

| 項目 | 現狀 | 目標 |
|------|------|------|
| Proof | 單簽 | **N-of-M 背書才能升 L3+** |

**落點**：`Proof` model、`evidence_level` 邏輯、`endorsements`

**難度**：M  
**依賴**：D1  
**優先**：⭐  

---

## E. 資料治理／儲存升級 💽

### E1) Tiered Storage

| 項目 | 現狀 | 目標 |
|------|------|------|
| CAS | filesystem 或 S3 | **熱→SSD、冷→S3，policy 驅動搬移** |

**落點**：`cas_backend.py`、新 `tiered_cas.py`；`StoragePolicy` 擴充

**難度**：L  
**依賴**：S3 CAS 已有  
**優先**：⭐  

---

### E2) CAS Compaction + Chunking

| 項目 | 現狀 | 目標 |
|------|------|------|
| 儲存 | 整檔 | **大 object chunk 化、定期 compaction** |

**難度**：L  
**優先**：⭐  

---

### E3) WORM / Immutable Mode

| 項目 | 現狀 | 目標 |
|------|------|------|
| CAS | `storage_immutable` 可設 | **取證級：只增不覆寫** |

**落點**：已支援，補強 compliance 整合

**難度**：S  
**優先**：⭐  

---

## F. 開發者／生態 🧩

### F1) Plugin Marketplace

| 項目 | 現狀 | 目標 |
|------|------|------|
| Steps | 內建 | **parser/transform/diff plugins** |
| Transport | HTTP/Playwright | **github、ipfs 等 plugins** |
| 安全 | 無 | **簽章 + sandbox** |

**難度**：L  
**優先**：⭐⭐  

---

### F2) SDK + Recipe Library

| 項目 | 現狀 | 目標 |
|------|------|------|
| API | REST | **Python SDK（強型別、重試、idempotency）** |
| 模板 | 有 | **更高階 recipe：含 ignore、severity、schedule** |

**難度**：M  
**優先**：⭐⭐  

---

### F3) Embed Viewer（單檔 export）

| 項目 | 現狀 | 目標 |
|------|------|------|
| Export | .proof.zip | **proof.html 單檔可嵌入** |
| 驗證 | 需 TraceAPI | **離線可驗證摘要** |

**難度**：S  
**優先**：⭐⭐  

---

## G. 產品級必殺 📈

### G1) "URL → Monitor" 公共 Demo

| 項目 | 現狀 | 目標 |
|------|------|------|
| 安全 | allowlist | **沙箱 + 僅 public sources** |
| 分享 | 無 | **share link 促進傳播** |

**難度**：M  
**優先**：⭐⭐  

---

### G2) SLA / Contract Monitor 套件

| 項目 | 現狀 | 目標 |
|------|------|------|
| 監控 | 通用 | **API contract：schema + response regression** |

**難度**：M  
**優先**：⭐⭐  

---

### G3) Legal Evidence Pack

| 項目 | 現狀 | 目標 |
|------|------|------|
| Export | proof bundle | **PDF 摘要 + proof + signatures + audit trail** |

**難度**：S  
**優先**：⭐⭐  

---

## 實施狀態（2025）

| 項目 | 狀態 |
|------|------|
| A1 True Streaming | ✅ parse_json_iter, execute_output_streaming |
| A2 Multi-stage + Priority | ✅ 已實作 |
| A3 Adaptive Concurrency | ✅ 已實作 |
| A4 ETag/Last-Modified | ✅ 已實作 |
| A5 Partial Replay | ✅ step_cache 表、core/step_cache.py |
| B1 Semantic Diff | ✅ 已實作 |
| B2 Change Clustering | ✅ change_clustering.py |
| B3 Cross-source Consensus | ✅ cross_dataset 擴充 outlier_trust |
| C1 Failure Prediction | ✅ failure_prediction.py |
| C2 Auto Ignore Refinement | ✅ ignore_suggest.py |
| C3 Adaptive Policy Engine | ✅ policy_refinement, storage_gc |
| D1 Identity Registry | ✅ identities 表、identity_registry.py |
| D2 Proof Transparency Log | ✅ proof_log 表、proof_transparency.py |
| E1 Tiered Storage | ✅ tiered_cas.py |
| F1 Plugin Marketplace | ✅ plugin_registry.py 骨架 |
| F3 Embed Viewer | ✅ export-html API、CLI |
| G1 URL→Monitor Demo | ✅ POST /v1/demo/url-to-monitor |
| G3 Legal Evidence Pack | ✅ legal_evidence.py |

## 建議實施順序（依 ROI × 可行性）

| 階段 | 項目 | 理由 |
|------|------|------|
| **P0** | A4 ETag/Last-Modified | 實現簡單、效益明確 |
| **P0** | A2 Multi-stage + Priority | 利用既有 incident，架構影響可控 |
| **P1** | F3 Embed Viewer | 單檔、易傳播 |
| **P1** | B1 Semantic Diff | 擴充 change_summary |
| **P1** | G3 Legal Evidence Pack | 直接對應法務需求 |
| **P2** | A1 True Streaming | 大規模資料必備 |
| **P2** | A5 Partial Replay | 穩定性與 crash recovery |
| **P2** | C1 Failure Prediction | 利用 reliability 做預測 |

---

## 既有架構對照

```
現有 Run 模型：無 priority、trigger_source
現有 Queue：單一 queued，ORDER BY started_at
現有 incident_mode：Dataset.description (metadata)
現有 parse：ijson 串流但回傳 list
現有 fetch：無 ETag/Last-Modified
現有 CAS：filesystem | S3，無 tiered
現有 Proof：單簽，evidence_level 0-2
現有 change_summary：已有 headline，可擴充 semantic
```
