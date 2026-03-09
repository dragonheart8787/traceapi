"""Import a .proof.zip bundle into local storage."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from traceapi.bundle.manifest import Manifest
from traceapi.bundle.verify import verify_bundle_from_zip
from traceapi.core.cas import CAS


def import_proof_bundle(
    zip_path: Path,
    cas: CAS,
) -> tuple[Manifest, bool]:
    """Import a proof bundle: extract objects into CAS and return manifest + verification result.

    Returns (manifest, verified).
    """
    verification = verify_bundle_from_zip(zip_path)

    with zipfile.ZipFile(zip_path, "r") as zf:
        manifest_data = json.loads(zf.read("manifest.json"))
        manifest = Manifest.model_validate(manifest_data)

        for name in zf.namelist():
            if name.startswith("objects/sha256/"):
                data = zf.read(name)
                cas.put(data)

    return manifest, verification["verified"]
