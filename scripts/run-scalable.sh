#!/bin/bash
# TraceAPI 可擴展模式啟動腳本
# 需事先啟動 Redis、PostgreSQL，並設定環境變數

set -e
: "${TRACEAPI_DB_URL_OVERRIDE:?Set TRACEAPI_DB_URL_OVERRIDE (e.g. postgresql+asyncpg://user:pass@host:5432/db)}"
: "${TRACEAPI_REDIS_URL:?Set TRACEAPI_REDIS_URL (e.g. redis://localhost:6379/0)}"

export TRACEAPI_USE_CELERY_WORKER=true
export TRACEAPI_STORAGE_BACKEND="${TRACEAPI_STORAGE_BACKEND:-filesystem}"

echo "TraceAPI Scalable Mode"
echo "  DB: ${TRACEAPI_DB_URL_OVERRIDE}"
echo "  Redis: ${TRACEAPI_REDIS_URL}"
echo "  Storage: ${TRACEAPI_STORAGE_BACKEND}"

# Init
traceapi init

# 背景啟動
traceapi serve --workers 2 &
API_PID=$!
traceapi celery-worker &
CELERY_PID=$!
traceapi scheduler &
SCHED_PID=$!

echo "API PID: $API_PID | Celery: $CELERY_PID | Scheduler: $SCHED_PID"
echo "API: http://localhost:8787"
trap "kill $API_PID $CELERY_PID $SCHED_PID 2>/dev/null" EXIT
wait
