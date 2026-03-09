"""F1: Plugin Marketplace skeleton — parser/transform/diff plugins with signature + sandbox."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


PLUGIN_TYPES = ["parser", "transform", "diff", "fetch"]


def discover_plugins(plugin_dir: Path | None = None) -> list[dict[str, Any]]:
    """Discover plugins in directory. Returns list of {type, name, path, signed}."""
    if not plugin_dir or not plugin_dir.exists():
        return []
    plugins: list[dict[str, Any]] = []
    for p in plugin_dir.glob("**/plugin_*.py"):
        try:
            meta = _load_plugin_meta(p)
            if meta:
                plugins.append(meta)
        except Exception as e:
            logger.warning("Plugin discovery failed for %s: %s", p, e)
    return plugins


def _load_plugin_meta(path: Path) -> dict[str, Any] | None:
    """Load plugin metadata without executing full module."""
    spec = importlib.util.spec_from_file_location("_plugin", path)
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    if hasattr(mod, "TRACEAPI_PLUGIN"):
        meta = getattr(mod, "TRACEAPI_PLUGIN", {})
        if isinstance(meta, dict):
            return {
                "type": meta.get("type", "unknown"),
                "name": meta.get("name", path.stem),
                "path": str(path),
                "signed": meta.get("signed", False),
            }
    return None


def load_plugin(path: Path, plugin_type: str) -> Callable[..., Any] | None:
    """Load plugin entry point. Sandbox: run in restricted env (future)."""
    meta = _load_plugin_meta(path)
    if not meta or meta.get("type") != plugin_type:
        return None
    spec = importlib.util.spec_from_file_location("_plugin", path)
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, "execute", None)
