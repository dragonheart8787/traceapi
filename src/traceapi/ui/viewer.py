"""Proof Viewer — serves proof pages with verification, drag-drop import, and share summary."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from traceapi.api.deps import CasDep, DbDep
from traceapi.core.toolchain import replay_status
from traceapi.store.models import Artifact, Pipeline, Proof, Run, RunStep, Snapshot

router = APIRouter(tags=["viewer"])

EVIDENCE_LEVELS = {
    0: ("Level 0", "User-supplied data (no external fetch)", "#94a3b8"),
    1: ("Level 1", "Fetched, no raw snapshot retained", "#eab308"),
    2: ("Level 2", "Full snapshot + replayable", "#22c55e"),
    3: ("Level 3", "Signed + toolchain-locked + deterministic", "#60a5fa"),
}


def _e(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    """Product dashboard — stats cards, quick monitor, alerts, search, recent proofs."""
    html = _DASHBOARD_HTML
    return HTMLResponse(content=html)


_DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="zh-Hant"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TraceAPI Dashboard</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{--bg:#020617;--bg2:#0f172a;--bg3:#1e293b;--border:#1e293b;--text:#e2e8f0;--muted:#94a3b8;--accent:#60a5fa;--green:#4ade80;--yellow:#facc15;--red:#f87171;--radius:8px}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,monospace;background:var(--bg);color:var(--text);padding:0;margin:0}
.container{max-width:1200px;margin:0 auto;padding:1.5rem 2rem}
header{background:var(--bg2);border-bottom:1px solid var(--border);padding:.75rem 2rem;display:flex;align-items:center;justify-content:space-between}
header h1{font-size:1.2rem;color:var(--accent);font-weight:700}
header nav a{color:var(--muted);font-size:.8rem;margin-left:1.2rem;text-decoration:none}
header nav a:hover{color:var(--accent)}
.alert-bell{position:relative;cursor:pointer;font-size:1rem}
.alert-bell .dot{position:absolute;top:-4px;right:-6px;width:8px;height:8px;border-radius:50%;background:var(--red)}
/* Stat cards */
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:.75rem;margin:1.25rem 0}
.card{background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius);padding:1rem 1.2rem}
.card .label{font-size:.7rem;text-transform:uppercase;color:var(--muted);letter-spacing:.5px}
.card .value{font-size:1.6rem;font-weight:700;margin-top:.2rem}
.card .sub{font-size:.7rem;color:var(--muted);margin-top:.15rem}
/* Quick monitor */
.quick-bar{display:flex;gap:.5rem;margin:1rem 0}
.quick-bar input{flex:1;font-size:.85rem;border-radius:var(--radius);border:1px solid var(--border);padding:.5rem .75rem;background:var(--bg);color:var(--text)}
.quick-bar input:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 2px rgba(96,165,250,.15)}
.quick-bar button{background:#1d4ed8;color:#fff;border:none;border-radius:var(--radius);padding:.5rem 1.2rem;cursor:pointer;font-size:.85rem;font-weight:500;white-space:nowrap}
.quick-bar button:hover{background:#2563eb}
.quick-bar button:disabled{opacity:.5;cursor:not-allowed}
#autoResult{margin:.5rem 0;padding:.75rem 1rem;border-radius:var(--radius);font-size:.82rem;display:none}
/* Sections */
.section-title{font-size:.95rem;color:var(--text);font-weight:600;margin:1.5rem 0 .5rem;display:flex;align-items:center;gap:.5rem}
.section-title .count{background:var(--bg3);color:var(--muted);font-size:.7rem;padding:1px 8px;border-radius:999px}
/* Search */
.search-row{display:flex;gap:.5rem;margin:.5rem 0}
.search-row input,.search-row select{font-size:.8rem;border-radius:6px;border:1px solid var(--border);padding:.4rem .6rem;background:var(--bg);color:var(--text)}
.search-row input:focus,.search-row select:focus{outline:none;border-color:var(--accent)}
.search-row input{flex:1}
.search-row button{background:var(--bg3);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:.4rem 1rem;cursor:pointer;font-size:.8rem}
.search-row button:hover{background:var(--bg2);border-color:var(--accent)}
/* Table */
table{width:100%;border-collapse:collapse;margin-top:.5rem}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--border);font-size:.8rem}
th{color:var(--muted);font-weight:600;font-size:.72rem;text-transform:uppercase;letter-spacing:.3px}
tbody tr{transition:background .15s}
tbody tr:hover{background:var(--bg2)}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
/* Badges */
.b{display:inline-block;padding:1px 8px;border-radius:999px;font-size:.68rem;font-weight:600}
.b-ok{background:#064e3b;color:#6ee7b7}
.b-fail{background:#7f1d1d;color:#fecaca}
.b-q{background:#1e293b;color:#94a3b8}
.b-ev{background:#1e293b;color:#e2e8f0;border:1px solid #334155}
.b-rp-exact{background:#022c22;color:#6ee7b7}
.b-rp-nr{background:#3f1d2e;color:#fecaca}
.b-rp-unk{background:var(--bg);color:var(--muted);border:1px solid var(--border)}
/* Alerts panel */
.alert-item{display:flex;gap:.75rem;align-items:flex-start;padding:.6rem .75rem;border-radius:6px;margin:.3rem 0;background:var(--bg2);border:1px solid var(--border);font-size:.8rem}
.alert-item .sev{width:6px;min-height:28px;border-radius:3px;flex-shrink:0}
.sev-info{background:var(--accent)}
.sev-warning{background:var(--yellow)}
.sev-critical{background:var(--red)}
.alert-item .body{flex:1}
.alert-item .title{font-weight:600;font-size:.8rem}
.alert-item .meta{font-size:.68rem;color:var(--muted);margin-top:2px}
.alert-item button{background:none;border:1px solid var(--border);color:var(--muted);border-radius:4px;padding:2px 8px;font-size:.68rem;cursor:pointer}
.alert-item button:hover{border-color:var(--accent);color:var(--accent)}
.no-data{color:var(--muted);font-size:.82rem;padding:.5rem 0}
.footer{margin-top:2rem;padding-top:1rem;border-top:1px solid var(--border);font-size:.72rem;color:#475569;text-align:center}
@media(max-width:900px){.cards{grid-template-columns:1fr 1fr}.quick-bar{flex-direction:column}.search-row{flex-wrap:wrap}}
@media(max-width:600px){.cards{grid-template-columns:1fr}}
</style>
</head><body>

<header>
  <h1>TraceAPI</h1>
  <nav>
    <a href="/docs">API Docs</a>
    <a href="/health">Health</a>
    <span class="alert-bell" onclick="document.getElementById('alertSection').scrollIntoView({behavior:'smooth'})">
      &#x1F514;<span class="dot" id="alertDot" style="display:none"></span>
    </span>
  </nav>
</header>

<div class="container">

<!-- Stat cards -->
<div class="cards">
  <div class="card"><div class="label">Total Proofs</div><div class="value" id="cProofs">-</div><div class="sub" id="cProofsSub"></div></div>
  <div class="card"><div class="label">Datasets</div><div class="value" id="cDatasets">-</div><div class="sub">monitored</div></div>
  <div class="card"><div class="label">Alerts</div><div class="value" id="cAlerts">-</div><div class="sub" id="cAlertsSub"></div></div>
  <div class="card"><div class="label">Webhooks</div><div class="value" id="cWebhooks">-</div><div class="sub">active</div></div>
</div>

<!-- Quick monitor -->
<div class="section-title">Quick Monitor &mdash; paste any URL</div>
<div class="quick-bar">
  <input id="autoUrl" placeholder="https://api.example.com/data.json" autocomplete="off">
  <button id="autoBtn" onclick="autoMonitor()">Start Monitoring</button>
</div>
<div id="autoResult"></div>

<!-- Alerts -->
<div class="section-title" id="alertSection">Alerts <span class="count" id="alertCount">0</span></div>
<div id="alertsList"></div>

<!-- Search + Proofs -->
<div class="section-title">Proof Explorer <span class="count" id="proofCount">0</span></div>
<div class="search-row">
  <input id="q" placeholder="Search: proof_id / run_id / dataset slug / name" autocomplete="off">
  <select id="fStatus"><option value="">All status</option><option value="success">success</option><option value="failed">failed</option></select>
  <select id="fEv"><option value="">All evidence</option><option value="1">&ge; 1</option><option value="2">&ge; 2</option></select>
  <button onclick="loadProofs()">Search</button>
</div>
<table>
  <thead><tr><th>Proof</th><th>Dataset</th><th>Status</th><th>Evidence</th><th>Replay</th><th>Created</th></tr></thead>
  <tbody id="proofBody"></tbody>
</table>
<div id="noProofs" class="no-data" style="display:none">No proofs yet. Use <b>Quick Monitor</b> above or POST to <code>/v1/auto</code> to create your first proof.</div>

<div class="footer">TraceAPI &mdash; Verifiable Data Infrastructure</div>
</div>

<script>
// ---- Stats ----
async function loadStats() {
  try {
    const [sr, dr, ar, wr] = await Promise.all([
      fetch('/v1/search?limit=1'), fetch('/v1/datasets'), fetch('/v1/alerts/summary'), fetch('/v1/webhooks'),
    ]);
    if (sr.ok) { const d = await sr.json(); document.getElementById('cProofs').textContent = d.total; }
    if (dr.ok) { const d = await dr.json(); document.getElementById('cDatasets').textContent = d.total ?? d.length ?? 0; }
    if (ar.ok) {
      const d = await ar.json();
      document.getElementById('cAlerts').textContent = d.unacknowledged;
      document.getElementById('cAlertsSub').textContent = `${d.total} total`;
      if (d.unacknowledged > 0) document.getElementById('alertDot').style.display = 'block';
    }
    if (wr.ok) { const d = await wr.json(); document.getElementById('cWebhooks').textContent = d.total ?? d.length ?? 0; }
  } catch(e) { console.error('Stats load error', e); }
}

// ---- Alerts ----
async function loadAlerts() {
  try {
    const r = await fetch('/v1/alerts?limit=20');
    if (!r.ok) return;
    const data = await r.json();
    const items = Array.isArray(data) ? data : (data.items || []);
    document.getElementById('alertCount').textContent = data.total ?? items.length;
    const el = document.getElementById('alertsList');
    if (!items.length) { el.innerHTML = '<div class="no-data">No alerts yet.</div>'; return; }
    el.innerHTML = items.map(a => {
      const sevClass = a.severity === 'critical' ? 'sev-critical' : a.severity === 'warning' ? 'sev-warning' : 'sev-info';
      const ts = a.created_at ? a.created_at.replace('T',' ').slice(0,19) : '';
      const ackBtn = a.acknowledged ? '' : `<button onclick="ackAlert('${a.id}',this)">Ack</button>`;
      return `<div class="alert-item${a.acknowledged?' acknowledged':''}">
        <div class="sev ${sevClass}"></div>
        <div class="body"><div class="title">${a.title}</div><div class="meta">${a.alert_type} &middot; ${ts}${a.detail ? ' &middot; '+a.detail : ''}</div></div>
        ${ackBtn}
      </div>`;
    }).join('');
  } catch(e) { console.error(e); }
}
async function ackAlert(id, btn) {
  await fetch(`/v1/alerts/${id}/ack`, {method:'POST'});
  btn.remove();
  loadStats();
}

// ---- Auto Monitor ----
async function autoMonitor() {
  const url = document.getElementById('autoUrl').value.trim();
  if (!url) return;
  const btn = document.getElementById('autoBtn');
  const res = document.getElementById('autoResult');
  btn.disabled = true; btn.textContent = 'Detecting...';
  res.style.display = 'none';
  try {
    const r = await fetch('/v1/auto', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({url}),
    });
    const d = await r.json();
    if (r.ok) {
      res.style.display = 'block'; res.style.background = '#064e3b'; res.style.color = '#6ee7b7'; res.style.border = '1px solid #166534';
      res.innerHTML = `<b>Monitoring started!</b><br>
        Type: <b>${d.detected_type}</b> &middot; Dataset: <b>${d.dataset_slug}</b> &middot;
        Fields: ${(d.sample_fields||[]).slice(0,8).join(', ') || '-'}<br>
        <a href="${d.proof_url}" style="color:#6ee7b7">View Proof &rarr;</a>`;
      loadStats(); loadProofs(); loadAlerts();
    } else {
      res.style.display = 'block'; res.style.background = '#7f1d1d'; res.style.color = '#fecaca'; res.style.border = '1px solid #991b1b';
      res.innerHTML = `<b>Failed:</b> ${d.detail?.error_detail || d.detail || JSON.stringify(d)}`;
    }
  } catch(e) {
    res.style.display = 'block'; res.style.background = '#7f1d1d'; res.style.color = '#fecaca'; res.style.border = '1px solid #991b1b';
    res.textContent = 'Error: ' + e;
  }
  btn.disabled = false; btn.textContent = 'Start Monitoring';
}

// ---- Proof Search ----
async function loadProofs() {
  const params = new URLSearchParams();
  const q = document.getElementById('q').value.trim();
  const st = document.getElementById('fStatus').value;
  const ev = document.getElementById('fEv').value;
  if (q) params.set('q', q);
  if (st) params.set('status', st);
  if (ev) params.set('min_evidence', ev);
  params.set('limit', '30');
  try {
    const r = await fetch('/v1/search?' + params);
    if (!r.ok) return;
    const data = await r.json();
    document.getElementById('proofCount').textContent = data.total;
    const tbody = document.getElementById('proofBody');
    const noP = document.getElementById('noProofs');
    if (!data.items.length) { tbody.innerHTML = ''; noP.style.display = 'block'; return; }
    noP.style.display = 'none';
    tbody.innerHTML = data.items.map(i => {
      const sid = i.proof_id.length > 14 ? i.proof_id.slice(0,14)+'...' : i.proof_id;
      const stB = i.status === 'success' ? '<span class="b b-ok">success</span>' :
                  i.status === 'failed'  ? '<span class="b b-fail">failed</span>' :
                                           `<span class="b b-q">${i.status}</span>`;
      const evB = `<span class="b b-ev">L${i.evidence_level}</span>`;
      const rpC = i.replay_status==='exact'?'b-rp-exact':i.replay_status==='not_reproducible'?'b-rp-nr':'b-rp-unk';
      const rpB = `<span class="b ${rpC}">${i.replay_status}</span>`;
      const ts = i.created_at ? i.created_at.replace('T',' ').slice(0,19) : '';
      return `<tr><td><a href="/p/${i.proof_id}">${sid}</a></td><td>${i.dataset_slug}</td><td>${stB}</td><td>${evB}</td><td>${rpB}</td><td>${ts}</td></tr>`;
    }).join('');
  } catch(e) { console.error(e); }
}

// ---- Init ----
document.getElementById('q').addEventListener('keydown', e => { if(e.key==='Enter') loadProofs(); });
document.getElementById('autoUrl').addEventListener('keydown', e => { if(e.key==='Enter') autoMonitor(); });
loadStats(); loadAlerts(); loadProofs();
</script>
</body></html>"""


@router.get("/p/{proof_id}", response_class=HTMLResponse)
async def proof_viewer(proof_id: str, db: DbDep, cas: CasDep):
    """Public proof page — human-readable, verifiable, with share summary."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(404, "Proof not found")

    run = await db.get(Run, proof.run_id)
    snapshot = await db.get(Snapshot, proof.snapshot_id)

    pl_result = await db.execute(
        select(Pipeline).where(Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version)
    )
    pl = pl_result.scalar_one_or_none()

    steps_result = await db.execute(select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.idx))
    steps = steps_result.scalars().all()

    arts_result = await db.execute(select(Artifact).where(Artifact.run_id == run.id))
    artifacts = arts_result.scalars().all()

    ev_level = getattr(proof, "evidence_level", 2)
    ev_name, ev_desc, ev_color = EVIDENCE_LEVELS.get(ev_level, EVIDENCE_LEVELS[2])

    replay = replay_status(getattr(proof, "toolchain_lock_sha256", None))
    replay_label = {"exact": "Exact", "compatible": "Compatible", "not_reproducible": "Not reproducible", "unknown": "Unknown"}.get(replay, "Unknown")

    source_url = ""
    if snapshot:
        meta = json.loads(snapshot.fetch_meta_json)
        source_url = meta.get("url", "")

    steps_html = ""
    for s in steps:
        sc = "#22c55e" if s.status == "ok" else ("#eab308" if s.status == "skipped" else "#ef4444")
        dur = f" ({s.duration_ms}ms)" if s.duration_ms else ""
        steps_html += f"""<tr>
            <td>{s.idx}</td><td>{_e(s.step_name)}</td>
            <td><span style="color:{sc};font-weight:bold">{s.status}</span>{dur}</td>
            <td><code>{s.output_sha256[:16] + '...' if s.output_sha256 else '-'}</code></td></tr>"""

    artifacts_html = ""
    for a in artifacts:
        artifacts_html += f"""<tr>
            <td>{_e(a.type)}</td><td><code>{a.sha256[:16]}...</code></td>
            <td>{a.size_bytes:,} B</td></tr>"""

    # Share summary for clipboard
    share_text = f"""TraceAPI Proof
proof_id: {proof_id}
proof_sha256: {proof.proof_sha256}
source: {source_url}
created: {proof.created_at}
evidence: {ev_name}
pipeline: {run.pipeline_id} v{run.pipeline_version}
"""

    html = f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Proof: {_e(proof_id)}</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,monospace;background:#0a0a0a;color:#e0e0e0;padding:2rem;max-width:960px;margin:auto}}
h1{{font-size:1.5rem;color:#60a5fa;margin-bottom:.5rem}}
h2{{font-size:1.1rem;color:#93c5fd;margin:1.5rem 0 .5rem;border-bottom:1px solid #333;padding-bottom:.3rem}}
.badge{{display:inline-block;padding:2px 8px;border-radius:4px;font-size:.75rem;font-weight:bold;margin-right:6px}}
.badge-ok{{background:#166534;color:#4ade80}}.badge-fail{{background:#7f1d1d;color:#fca5a5}}
table{{width:100%;border-collapse:collapse;margin:.5rem 0}}
th,td{{text-align:left;padding:6px 10px;border-bottom:1px solid #222;font-size:.85rem}}
th{{color:#94a3b8;font-weight:600}}
code{{background:#1e1e2e;padding:2px 6px;border-radius:3px;font-size:.8rem;color:#c9d1d9}}
.meta-grid{{display:grid;grid-template-columns:140px 1fr;gap:4px 12px;margin:.5rem 0}}
.meta-label{{color:#94a3b8;font-size:.8rem}}.meta-value{{font-size:.85rem;word-break:break-all}}
.hash{{font-family:monospace;color:#22d3ee}}
a{{color:#60a5fa;text-decoration:none}}a:hover{{text-decoration:underline}}
.footer{{margin-top:2rem;padding-top:1rem;border-top:1px solid #333;font-size:.75rem;color:#666}}
.btn{{display:inline-block;padding:6px 14px;border-radius:6px;font-size:.8rem;cursor:pointer;border:1px solid #444;color:#e0e0e0;background:#1a1a2e;margin:4px 4px 4px 0}}
.btn:hover{{background:#2a2a4e}}
.drop-zone{{border:2px dashed #444;border-radius:8px;padding:2rem;text-align:center;color:#666;margin:1rem 0;transition:all .2s}}
.drop-zone.active{{border-color:#60a5fa;color:#60a5fa;background:#0f172a}}
#verify-result{{margin-top:1rem;padding:1rem;border-radius:6px;display:none}}
</style></head><body>
<h1>Proof: {_e(proof_id)}</h1>
<span class="badge {'badge-ok' if run.status=='success' else 'badge-fail'}">{run.status.upper()}</span>
<span class="badge" style="background:{ev_color}22;color:{ev_color}">{ev_name}</span>
<small style="color:#666">{ev_desc}</small>

<h2>Metadata</h2>
<div class="meta-grid">
<span class="meta-label">Proof SHA256</span><span class="meta-value hash">{proof.proof_sha256}</span>
<span class="meta-label">Run SHA256</span><span class="meta-value hash">{run.run_sha256 or '-'}</span>
<span class="meta-label">Created</span><span class="meta-value">{proof.created_at}</span>
<span class="meta-label">Source</span><span class="meta-value">{_e(source_url)}</span>
<span class="meta-label">Pipeline</span><span class="meta-value">{run.pipeline_id} v{run.pipeline_version}</span>
<span class="meta-label">Spec SHA256</span><span class="meta-value hash">{pl.spec_sha256 if pl else '-'}</span>
<span class="meta-label">Snapshot SHA256</span><span class="meta-value hash">{snapshot.raw_sha256 if snapshot else '-'}</span>
<span class="meta-label">Retries</span><span class="meta-value">{run.retry_count}</span>
<span class="meta-label">Replay</span><span class="meta-value">{replay_label}</span>
</div>

<h2>Pipeline Steps</h2>
<table><tr><th>#</th><th>Step</th><th>Status</th><th>Output Hash</th></tr>{steps_html}</table>

<h2>Artifacts</h2>
<table><tr><th>Type</th><th>SHA256</th><th>Size</th></tr>{artifacts_html}</table>

<h2>Actions</h2>
<button class="btn" onclick="copyShare()">Copy Share Summary</button>
<a class="btn" href="/v1/proofs/{proof_id}/export" style="text-decoration:none">Export .proof.zip</a>
<button class="btn" onclick="doReplay()">Replay</button>
<a class="btn" href="/v1/proofs/{proof_id}" style="text-decoration:none">View API JSON</a>

<h2>Import & Verify Bundle</h2>
<div class="drop-zone" id="dropZone"
     ondragover="event.preventDefault();this.classList.add('active')"
     ondragleave="this.classList.remove('active')"
     ondrop="handleDrop(event)">
    Drop a .proof.zip here to verify
</div>
<div id="verify-result"></div>

<div class="footer">TraceAPI v{__version__} — Proof is immutable and independently verifiable</div>

<script>
const shareText = {json.dumps(share_text)};
function copyShare() {{
    navigator.clipboard.writeText(shareText).then(()=>alert('Share summary copied!'));
}}
function doReplay() {{
    fetch('/v1/proofs/{proof_id}/replay',{{method:'POST'}})
    .then(r=>r.json()).then(d=>{{
        let msg = 'Replay complete!\\n';
        msg += 'New Proof: '+d.new_proof_id+'\\n';
        msg += 'Match original: '+(d.match_original?'YES':'NO');
        alert(msg);
    }}).catch(e=>alert('Replay failed: '+e));
}}
function handleDrop(e) {{
    e.preventDefault();
    document.getElementById('dropZone').classList.remove('active');
    const file = e.dataTransfer.files[0];
    if(!file||!file.name.endsWith('.proof.zip')){{alert('Please drop a .proof.zip file');return;}}
    const fd = new FormData();
    fd.append('file',file);
    fetch('/v1/bundles/import',{{method:'POST',body:fd}})
    .then(r=>r.json()).then(d=>{{
        const el=document.getElementById('verify-result');
        el.style.display='block';
        if(d.verified){{
            el.style.background='#166534';el.style.color='#4ade80';
            el.innerHTML='<b>✓ VERIFIED</b><br>Proof: '+d.proof_id+'<br>SHA256: '+d.proof_sha256;
        }}else{{
            el.style.background='#7f1d1d';el.style.color='#fca5a5';
            el.innerHTML='<b>✗ VERIFICATION FAILED</b><br>'+d.message;
        }}
    }}).catch(e=>{{
        const el=document.getElementById('verify-result');
        el.style.display='block';el.style.background='#7f1d1d';el.style.color='#fca5a5';
        el.innerHTML='<b>Error:</b> '+e;
    }});
}}
</script></body></html>"""
    return HTMLResponse(content=html)
