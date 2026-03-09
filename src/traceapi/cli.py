"""TraceAPI CLI — serve, worker, scheduler, export, import, verify, init, doctor, gc, keygen."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from traceapi import __version__
from traceapi.config import settings

console = Console()


@click.group()
@click.version_option(__version__)
def cli():
    """TraceAPI — Local-first Proof-based Time-Travel API."""
    pass


@cli.command()
def init():
    """Initialize the traceapi_home directory and database."""
    settings.ensure_dirs()
    console.print(f"[green]✓[/green] Created directory: {settings.home}")

    async def _init():
        from traceapi.store.db import init_db
        await init_db()

    asyncio.run(_init())
    console.print(f"[green]✓[/green] Database initialized: {settings.db_path}")
    console.print(f"\n[bold]TraceAPI home:[/bold] {settings.home}")


@cli.command()
@click.option("--host", default=None, help="Bind host")
@click.option("--port", default=None, type=int, help="Bind port")
@click.option("--workers", "-w", default=1, type=int, help="Number of uvicorn workers (use with PostgreSQL)")
@click.option("--reload", is_flag=True, help="Enable auto-reload (incompatible with --workers)")
def serve(host: str | None, port: int | None, workers: int, reload: bool):
    """Start the TraceAPI server. Use --workers for horizontal scaling with PostgreSQL."""
    import uvicorn

    h = host or settings.host
    p = port or settings.port
    if workers > 1 and reload:
        console.print("[yellow]--reload is ignored when --workers > 1[/yellow]")
        reload = False
    if workers > 1 and not settings.is_postgres:
        console.print(
            "[yellow]Multiple workers with SQLite may cause lock contention. "
            "Set TRACEAPI_DB_URL_OVERRIDE=postgresql+asyncpg://... for production scaling.[/yellow]"
        )
    console.print(f"[bold green]TraceAPI v{__version__}[/bold green]")
    console.print(f"Starting server at http://{h}:{p} (workers={workers})")
    console.print(f"API docs at http://{h}:{p}/docs")

    uvicorn.run(
        "traceapi.api.main:app",
        host=h,
        port=p,
        workers=workers if not reload else 1,
        reload=reload,
        log_level="info",
    )


@cli.command()
@click.option("--concurrency", "-c", default=None, type=int, help="Override worker concurrency (default: from config)")
def worker(concurrency: int | None):
    """Start the background task worker."""
    if concurrency is not None:
        settings.worker_concurrency = concurrency
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    console.print(f"[bold green]TraceAPI Worker v{__version__}[/bold green]")
    console.print(f"Concurrency: {settings.worker_concurrency}, Lease: {settings.worker_lease_duration_s}s")

    from traceapi.core.http_client import close_httpx_client
    from traceapi.worker.executor import worker_loop

    try:
        asyncio.run(worker_loop())
    finally:
        try:
            asyncio.run(close_httpx_client())
        except Exception:
            pass


@cli.command("celery-worker")
@click.option("--concurrency", "-c", default=None, type=int, help="Celery worker concurrency (default: CPU count)")
def celery_worker(concurrency: int | None):
    """Start a Celery worker for distributed run processing. Requires TRACEAPI_REDIS_URL."""
    if not settings.redis_url:
        console.print(
            "[red]TRACEAPI_REDIS_URL is required for Celery. "
            "Set it to your Redis connection string (e.g. redis://localhost:6379/0).[/red]"
        )
        sys.exit(1)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    console.print(f"[bold green]TraceAPI Celery Worker v{__version__}[/bold green]")
    console.print(f"Redis: {settings.redis_url[:50]}...")
    from traceapi.worker.celery_app import app
    argv = ["worker", "--loglevel=INFO"]
    if concurrency is not None:
        argv.extend(["--concurrency", str(concurrency)])
    app.worker_main(argv=argv)


@cli.command()
def scheduler():
    """Start the cron scheduler for automated runs."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    console.print(f"[bold green]TraceAPI Scheduler v{__version__}[/bold green]")

    from traceapi.worker.scheduler import scheduler_loop
    asyncio.run(scheduler_loop())


@cli.command()
@click.argument("proof_id")
@click.option("--output", "-o", default=None, help="Output path for .proof.zip")
def export(proof_id: str, output: str | None):
    """Export a proof as a .proof.zip bundle."""

    async def _export():
        from sqlalchemy import select

        from traceapi.bundle.export import build_manifest_from_db, export_proof_bundle
        from traceapi.core.cas_backend import create_cas
        from traceapi.store.db import get_session, init_db
        from traceapi.store.models import Artifact, Pipeline, Proof, Run, RunStep, Snapshot, Source

        await init_db()
        cas = create_cas(immutable=settings.storage_immutable)

        async with get_session() as db:
            proof = await db.get(Proof, proof_id)
            if not proof:
                console.print(f"[red]Proof {proof_id} not found[/red]")
                sys.exit(1)

            run = await db.get(Run, proof.run_id)
            snapshot = await db.get(Snapshot, proof.snapshot_id)
            pl_result = await db.execute(
                select(Pipeline).where(
                    Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
                )
            )
            pl = pl_result.scalar_one_or_none()

            steps_result = await db.execute(
                select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.idx)
            )
            steps = [
                {"idx": s.idx, "step_name": s.step_name,
                 "input_sha256": s.input_sha256, "output_sha256": s.output_sha256,
                 "logs_sha256": s.logs_sha256}
                for s in steps_result.scalars().all()
            ]

            arts_result = await db.execute(select(Artifact).where(Artifact.run_id == run.id))
            artifacts = [
                {"type": a.type, "sha256": a.sha256, "size_bytes": a.size_bytes}
                for a in arts_result.scalars().all()
            ]

            source_url = ""
            src = await db.get(Source, snapshot.source_id)
            if src:
                config = json.loads(src.config_json)
                source_url = config.get("url", "")

            manifest = build_manifest_from_db(
                proof_id=proof.id, proof_sha256=proof.proof_sha256,
                created_at=proof.created_at, run_id=run.id,
                run_sha256=run.run_sha256 or "", run_status=run.status,
                run_started_at=run.started_at, run_finished_at=run.finished_at,
                snapshot_raw_sha256=snapshot.raw_sha256,
                snapshot_normalized_sha256=snapshot.normalized_sha256,
                snapshot_captured_at=snapshot.captured_at,
                snapshot_fetch_meta=json.loads(snapshot.fetch_meta_json),
                pipeline_id=pl.id, pipeline_version=pl.version,
                pipeline_spec_sha256=pl.spec_sha256,
                steps=steps, artifacts=artifacts, source_url=source_url,
            )

            out = Path(output) if output else settings.bundles_dir / "exported" / f"{proof_id}.proof.zip"
            export_proof_bundle(manifest, cas, out)
            console.print(f"[green]✓[/green] Exported to: {out}")
            console.print(f"  Proof SHA256: {proof.proof_sha256}")
            console.print(f"  Size: {out.stat().st_size:,} bytes")

    asyncio.run(_export())


@cli.command("export-html")
@click.argument("proof_id")
@click.option("--output", "-o", default=None, help="Output path for proof.html")
def export_html(proof_id: str, output: str | None):
    """Export a proof as a single proof.html file (viewable offline, F3)."""

    async def _export_html():
        from sqlalchemy import select

        from traceapi.bundle.embed_viewer import export_proof_html
        from traceapi.bundle.export import build_manifest_from_db
        from traceapi.core.cas_backend import create_cas
        from traceapi.store.db import get_session, init_db
        from traceapi.store.models import Artifact, Pipeline, Proof, Run, RunStep, Snapshot, Source

        await init_db()
        cas = create_cas(immutable=settings.storage_immutable)

        async with get_session() as db:
            proof = await db.get(Proof, proof_id)
            if not proof:
                console.print(f"[red]Proof {proof_id} not found[/red]")
                sys.exit(1)

            run = await db.get(Run, proof.run_id)
            snapshot = await db.get(Snapshot, proof.snapshot_id)
            pl_result = await db.execute(
                select(Pipeline).where(
                    Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
                )
            )
            pl = pl_result.scalar_one_or_none()

            steps_result = await db.execute(
                select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.idx)
            )
            steps = [
                {"idx": s.idx, "step_name": s.step_name,
                 "input_sha256": s.input_sha256, "output_sha256": s.output_sha256,
                 "logs_sha256": s.logs_sha256}
                for s in steps_result.scalars().all()
            ]

            arts_result = await db.execute(select(Artifact).where(Artifact.run_id == run.id))
            artifacts = [
                {"type": a.type, "sha256": a.sha256, "size_bytes": a.size_bytes}
                for a in arts_result.scalars().all()
            ]

            source_url = ""
            src = await db.get(Source, snapshot.source_id)
            if src:
                config = json.loads(src.config_json)
                source_url = config.get("url", "")

            manifest = build_manifest_from_db(
                proof_id=proof.id, proof_sha256=proof.proof_sha256,
                created_at=proof.created_at, run_id=run.id,
                run_sha256=run.run_sha256 or "", run_status=run.status,
                run_started_at=run.started_at, run_finished_at=run.finished_at,
                snapshot_raw_sha256=snapshot.raw_sha256,
                snapshot_normalized_sha256=snapshot.normalized_sha256,
                snapshot_captured_at=snapshot.captured_at,
                snapshot_fetch_meta=json.loads(snapshot.fetch_meta_json),
                pipeline_id=pl.id, pipeline_version=pl.version,
                pipeline_spec_sha256=pl.spec_sha256,
                steps=steps, artifacts=artifacts, source_url=source_url,
            )

            out = Path(output) if output else settings.bundles_dir / "exported" / f"{proof_id}.proof.html"
            export_proof_html(manifest, cas, out)
            console.print(f"[green]✓[/green] Exported proof.html to: {out}")

    asyncio.run(_export_html())


@cli.command("import")
@click.argument("path", type=click.Path(exists=True))
def import_bundle(path: str):
    """Import a .proof.zip bundle."""

    async def _import():
        from traceapi.bundle.import_ import import_proof_bundle
        from traceapi.core.cas_backend import create_cas
        from traceapi.store.db import init_db

        await init_db()
        cas = create_cas(immutable=settings.storage_immutable)

        manifest, verified = import_proof_bundle(Path(path), cas)

        status_icon = "[green]✓[/green]" if verified else "[red]✗[/red]"
        console.print(f"{status_icon} Imported proof: {manifest.proof_id}")
        console.print(f"  Proof SHA256: {manifest.proof_sha256}")
        console.print(f"  Verified: {'Yes' if verified else 'No'}")

    asyncio.run(_import())


@cli.command()
@click.argument("path", type=click.Path(exists=True))
@click.option("--strict", "mode", flag_value="strict", help="Validate manifest against JSON Schema")
@click.option("--lenient", "mode", flag_value="lenient", default=True, help="Only check hashes and required fields")
@click.option("--schema", "schema_version", default="1.0", type=click.Choice(["1.0", "1.1"]), help="Schema version for strict mode")
def verify(path: str, mode: str, schema_version: str):
    """Verify a .proof.zip bundle offline (--strict for full schema validation)."""
    from traceapi.bundle.verify import verify_bundle_from_zip

    result = verify_bundle_from_zip(Path(path), mode=mode, schema_version=schema_version)

    if result["verified"]:
        console.print("[bold green]✓ VERIFIED[/bold green]")
    else:
        console.print("[bold red]✗ TAMPERED / INVALID[/bold red]")

    details = result.get("details", {})
    if details:
        table = Table(title="Verification Details")
        table.add_column("Field", style="cyan")
        table.add_column("Value")
        for k, v in details.items():
            table.add_row(str(k), str(v))
        console.print(table)

    errors = result.get("errors", [])
    if errors:
        console.print("\n[red]Errors:[/red]")
        for e in errors:
            console.print(f"  - {e}")


@cli.command()
def apikey():
    """Generate a new API key."""

    async def _gen():
        from traceapi.core.hashing import sha256_str
        from traceapi.core.ids import apikey_id, generate_api_key
        from traceapi.store.db import get_session, init_db
        from traceapi.store.models import ApiKey

        await init_db()

        raw_key = generate_api_key()
        key_hash = sha256_str(raw_key)
        now = datetime.now(timezone.utc).isoformat()

        async with get_session() as db:
            ak = ApiKey(
                id=apikey_id(),
                name="default",
                key_hash=key_hash,
                scopes='["datasets:read","datasets:write","runs:read","runs:write","proofs:read","proofs:write","bundles:read","bundles:write"]',
                created_at=now,
            )
            db.add(ak)

        console.print(f"[green]✓[/green] API key created")
        console.print(f"\n[bold yellow]Save this key — it won't be shown again:[/bold yellow]")
        console.print(f"  {raw_key}")

    asyncio.run(_gen())


@cli.command()
def doctor():
    """Diagnose the TraceAPI environment — check all subsystems."""
    console.print(f"[bold]TraceAPI Doctor v{__version__}[/bold]\n")

    checks = []

    # Home directory
    if settings.home.exists():
        checks.append(("Home directory", "ok", str(settings.home)))
    else:
        checks.append(("Home directory", "missing", str(settings.home)))

    # Database (SQLite or PostgreSQL)
    if settings.is_postgres:
        checks.append(("Database", "PostgreSQL", settings.db_url_override[:50] + "..." if len(settings.db_url_override) > 50 else settings.db_url_override))
    elif settings.db_path.exists():
        checks.append(("Database", "ok", str(settings.db_path)))
    else:
        checks.append(("Database", "missing", "Run 'traceapi init' first"))

    # Objects directory / S3
    if settings.storage_backend == "s3":
        checks.append(("Storage backend", "S3/MinIO", settings.s3_bucket))
    elif settings.objects_dir.exists():
        checks.append(("Objects store", "ok", str(settings.objects_dir)))
    else:
        checks.append(("Objects store", "missing", ""))

    # Redis (for Celery / distributed rate limit / scheduler lock)
    if settings.redis_url:
        try:
            from redis import Redis
            r = Redis.from_url(settings.redis_url, decode_responses=True)
            r.ping()
            checks.append(("Redis", "ok", "rate limit, scheduler lock, Celery"))
        except ImportError:
            checks.append(("Redis", "no redis pkg", "pip install traceapi[redis]"))
        except Exception as e:
            checks.append(("Redis", "error", str(e)))
    else:
        checks.append(("Redis", "not configured", "Optional: TRACEAPI_REDIS_URL for scaling"))

    # Playwright
    try:
        import playwright
        checks.append(("Playwright", "available", f"v{playwright.__version__}"))
    except ImportError:
        checks.append(("Playwright", "not installed", "pip install 'traceapi[playwright]'"))

    # Cryptography (for Ed25519 signatures)
    try:
        import cryptography
        checks.append(("Cryptography", "available", f"v{cryptography.__version__}"))
    except ImportError:
        checks.append(("Cryptography", "not installed", "pip install cryptography"))

    # Signing keys
    from traceapi.core.signing import load_keypair
    kp = load_keypair(settings.keys_dir)
    if kp:
        checks.append(("Signing keys", "found", str(settings.keys_dir)))
    else:
        checks.append(("Signing keys", "not generated", "Run 'traceapi keygen'"))

    # DNS check
    import socket
    try:
        socket.getaddrinfo("example.com", 443, proto=socket.IPPROTO_TCP)
        checks.append(("DNS resolution", "ok", ""))
    except Exception as e:
        checks.append(("DNS resolution", "error", str(e)))

    # Storage usage
    from traceapi.core.cas_backend import create_cas
    cas = create_cas(immutable=settings.storage_immutable)
    from traceapi.worker.storage_gc import get_storage_usage
    usage = get_storage_usage(cas)
    checks.append(("Storage usage", f"{usage['usage_pct']}%",
                    f"{usage['total_mb']}MB / {usage['max_gb']}GB"))

    # Display results
    table = Table(title="System Health")
    table.add_column("Check", style="cyan", width=20)
    table.add_column("Status", width=15)
    table.add_column("Details")
    for name, status_val, detail in checks:
        color = "green" if status_val == "ok" or status_val == "available" or status_val == "found" else (
            "yellow" if "not" in status_val.lower() or "missing" in status_val.lower() else "white"
        )
        table.add_row(name, f"[{color}]{status_val}[/{color}]", detail)

    console.print(table)


@cli.command()
def keygen():
    """Generate an Ed25519 keypair for proof signing."""
    from traceapi.core.signing import generate_keypair, save_keypair

    settings.ensure_dirs()
    kp = generate_keypair()
    pub_path, priv_path = save_keypair(kp, settings.keys_dir)
    console.print(f"[green]✓[/green] Keypair generated")
    console.print(f"  Public key:  {pub_path}")
    console.print(f"  Private key: {priv_path}")
    console.print(f"\n  Public key (base64): {kp.public_key_b64}")
    console.print(f"\n[yellow]Keep the private key secure![/yellow]")


@cli.command()
@click.option("--dry-run", is_flag=True, help="Show what would be deleted without deleting")
def gc(dry_run: bool):
    """Run garbage collection on unreferenced CAS objects."""

    async def _gc():
        from traceapi.core.cas_backend import create_cas
        from traceapi.store.db import init_db
        from traceapi.worker.storage_gc import enforce_retention_policies, gc_unreferenced_objects

        await init_db()
        cas = create_cas(immutable=settings.storage_immutable)

        console.print("[bold]Running retention policies...[/bold]")
        retention = await enforce_retention_policies()
        console.print(f"  Runs deleted: {retention['runs_deleted']}")

        console.print("[bold]Scanning for unreferenced objects...[/bold]")
        result = gc_unreferenced_objects(cas, dry_run=dry_run)

        mode = "[yellow]DRY RUN[/yellow]" if dry_run else "[green]COMPLETED[/green]"
        console.print(f"\n{mode}")
        console.print(f"  Objects checked: {result['checked']}")
        console.print(f"  Unreferenced: {result['unreferenced']}")
        console.print(f"  Space {'reclaimable' if dry_run else 'freed'}: {result['freed_bytes']:,} bytes")

    asyncio.run(_gc())


@cli.command()
@click.option("--q", default=None, help="Search in proof id, run id, dataset slug/name")
@click.option("--dataset", "dataset_slug", default=None, help="Filter by dataset slug (or ID)")
@click.option("--status", default=None, help="Filter by run status (e.g. success, failed)")
@click.option("--min-evidence", type=int, default=None, help="Minimum evidence_level (0-2)")
@click.option("--limit", type=int, default=20, help="Max results (default 20)")
def search_cmd(q: str | None, dataset_slug: str | None, status: str | None, min_evidence: int | None, limit: int):
    """Search proofs with optional filters. Output: proof_id, dataset_slug, status, evidence_level, created_at, replay_status."""

    async def _search():
        from traceapi.api.routes.search import do_search
        from traceapi.store.db import get_session, init_db

        await init_db()
        async with get_session() as db:
            items, total = await do_search(
                db, q=q, dataset_slug=dataset_slug, status=status,
                min_evidence=min_evidence, limit=limit, offset=0,
            )
        return items, total

    items, total = asyncio.run(_search())

    if not items:
        console.print(f"[dim]No proofs found (total: {total})[/dim]")
        return

    table = Table(title="Search results", show_header=True)
    table.add_column("proof_id", style="cyan", no_wrap=False)
    table.add_column("dataset_slug", style="green")
    table.add_column("status")
    table.add_column("evidence", justify="right")
    table.add_column("created_at")
    table.add_column("replay", style="dim")
    for r in items:
        table.add_row(
            r.proof_id,
            r.dataset_slug,
            r.status,
            str(r.evidence_level),
            r.created_at[:19] if len(r.created_at) >= 19 else r.created_at,
            r.replay_status,
        )
    console.print(table)
    console.print(f"[dim]Showing {len(items)} of {total}[/dim]")


@cli.command()
@click.argument("uri", type=click.STRING)
def open_uri(uri: str):
    """Open a Proof URI (traceapi://proof/<sha256>?id=<proof_id>) in the local viewer."""
    from traceapi.core.proof_uri import parse_proof_uri

    proof_sha256, proof_id = parse_proof_uri(uri)
    if not proof_sha256 and not proof_id:
        console.print("[red]Invalid Proof URI. Use: traceapi://proof/<proof_sha256>?id=<proof_id>[/red]")
        sys.exit(1)

    async def _open():
        from traceapi.store.db import get_session, init_db
        from sqlalchemy import select
        from traceapi.store.models import Proof

        await init_db()
        async with get_session() as db:
            if proof_id:
                proof = await db.get(Proof, proof_id)
            else:
                result = await db.execute(select(Proof).where(Proof.proof_sha256 == proof_sha256).limit(1))
                proof = result.scalar_one_or_none()
            if not proof:
                console.print("[red]Proof not found locally.[/red]")
                sys.exit(1)
            pid = proof.id

        url = f"http://{settings.host}:{settings.port}/p/{pid}"
        console.print(f"Opening: {url}")
        import webbrowser
        webbrowser.open(url)

    asyncio.run(_open())


if __name__ == "__main__":
    cli()
