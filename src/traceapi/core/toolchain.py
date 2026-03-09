"""Toolchain lock — pip freeze + playwright revision + OS/arch for reproducible evidence."""

from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path


def get_pip_freeze() -> str:
    """Return pip freeze output (or empty if not in venv)."""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pip", "freeze"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return out.stdout or ""
    except Exception:
        return ""


def get_playwright_revision() -> str:
    """Return Playwright browser revision if available."""
    try:
        import playwright
        from pathlib import Path as P
        # Playwright stores revision in node; we use package version as proxy
        return getattr(playwright, "__version__", "unknown")
    except ImportError:
        return "not_installed"


def get_os_arch() -> dict[str, str]:
    return {
        "os": platform.system(),
        "arch": platform.machine(),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    }


def build_toolchain_lock_content() -> str:
    """Build canonical toolchain.lock text for hashing."""
    lines = [
        "# TraceAPI toolchain.lock",
        f"os={platform.system()}",
        f"arch={platform.machine()}",
        f"python={sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "",
        "# pip freeze",
        get_pip_freeze().strip(),
        "",
        "# playwright",
        f"playwright={get_playwright_revision()}",
    ]
    return "\n".join(lines)


def build_toolchain_lock_dict() -> dict:
    """Build toolchain info as dict for manifest.toolchain."""
    from traceapi import __version__
    return {
        "traceapi_version": __version__,
        "os": platform.system(),
        "arch": platform.machine(),
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "playwright": get_playwright_revision(),
        "pip_freeze_lines": len(get_pip_freeze().strip().splitlines()),
    }


def current_lock_sha256() -> str:
    """Current machine's toolchain lock content SHA256."""
    from traceapi.core.hashing import sha256_bytes
    return sha256_bytes(build_toolchain_lock_content().encode("utf-8"))


def replay_status(stored_lock_sha256: str | None) -> str:
    """
    Compare stored proof toolchain lock with current machine.
    Returns: exact | compatible | not_reproducible | unknown
    """
    if not stored_lock_sha256:
        return "unknown"
    current = current_lock_sha256()
    if current == stored_lock_sha256:
        return "exact"
    # Could add compatible check (e.g. same traceapi major, same os/arch)
    return "not_reproducible"
