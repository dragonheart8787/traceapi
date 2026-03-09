"""Content-Addressed Storage (CAS) — store objects by SHA-256 hash."""

from __future__ import annotations

import shutil
from pathlib import Path

from traceapi.core.hashing import sha256_bytes


class CAS:
    """Local content-addressed store backed by the filesystem.

    Layout: ``<root>/sha256/<h[0:2]>/<h[2:4]>/<full_hash>``

    With immutable=True (WORM): put() never overwrites, delete() raises.
    """

    def __init__(self, root: Path, immutable: bool = False) -> None:
        self.root = root
        self.immutable = immutable

    def _path_for(self, digest: str) -> Path:
        return self.root / digest[:2] / digest[2:4] / digest

    def put(self, data: bytes) -> str:
        """Store data and return its SHA-256 hex digest. In immutable mode, delete() is prohibited."""
        digest = sha256_bytes(data)
        dest = self._path_for(digest)
        if dest.exists():
            return digest
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.rename(dest)
        return digest

    def get(self, digest: str) -> bytes | None:
        p = self._path_for(digest)
        if p.exists():
            return p.read_bytes()
        return None

    def exists(self, digest: str) -> bool:
        return self._path_for(digest).exists()

    def path(self, digest: str) -> Path:
        return self._path_for(digest)

    def size(self, digest: str) -> int | None:
        p = self._path_for(digest)
        if p.exists():
            return p.stat().st_size
        return None

    def delete(self, digest: str) -> bool:
        if self.immutable:
            raise RuntimeError("CAS is in immutable (WORM) mode: deletion prohibited")
        p = self._path_for(digest)
        if p.exists():
            p.unlink()
            return True
        return False

    def copy_to(self, digest: str, dest: Path) -> bool:
        src = self._path_for(digest)
        if not src.exists():
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return True
