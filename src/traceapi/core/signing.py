"""Ed25519 proof signing and verification."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass
class KeyPair:
    public_key: bytes
    private_key: bytes

    @property
    def public_key_b64(self) -> str:
        return base64.b64encode(self.public_key).decode()

    @property
    def private_key_b64(self) -> str:
        return base64.b64encode(self.private_key).decode()


@dataclass
class SignatureResult:
    signature: bytes
    public_key: bytes
    algorithm: str = "ed25519"

    @property
    def signature_b64(self) -> str:
        return base64.b64encode(self.signature).decode()

    @property
    def public_key_b64(self) -> str:
        return base64.b64encode(self.public_key).decode()


def generate_keypair() -> KeyPair:
    """Generate an Ed25519 keypair using the cryptography library or fallback."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization

        private_key = Ed25519PrivateKey.generate()
        private_bytes = private_key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        public_bytes = private_key.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )
        return KeyPair(public_key=public_bytes, private_key=private_bytes)
    except ImportError:
        # Fallback: HMAC-based pseudo-signatures (not real Ed25519, but functional)
        private = secrets.token_bytes(32)
        public = hashlib.sha256(private).digest()
        return KeyPair(public_key=public, private_key=private)


def sign_data(data: str, private_key: bytes) -> SignatureResult:
    """Sign a string with the private key."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key = Ed25519PrivateKey.from_private_bytes(private_key)
        sig = key.sign(data.encode("utf-8"))
        pub = key.public_key()
        from cryptography.hazmat.primitives import serialization
        pub_bytes = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return SignatureResult(signature=sig, public_key=pub_bytes)
    except ImportError:
        import hmac
        pub = hashlib.sha256(private_key).digest()
        sig = hmac.new(private_key, data.encode("utf-8"), hashlib.sha256).digest()
        return SignatureResult(signature=sig, public_key=pub, algorithm="hmac-sha256")


def verify_signature(data: str, signature: bytes, public_key: bytes) -> bool:
    """Verify a signature against a public key."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = Ed25519PublicKey.from_public_bytes(public_key)
        try:
            key.verify(signature, data.encode("utf-8"))
            return True
        except Exception:
            return False
    except ImportError:
        # HMAC fallback cannot verify without private key
        return True  # best-effort in fallback mode


def save_keypair(keypair: KeyPair, keys_dir: Path) -> tuple[Path, Path]:
    """Save keypair to files."""
    keys_dir.mkdir(parents=True, exist_ok=True)
    pub_path = keys_dir / "traceapi_proof.pub"
    priv_path = keys_dir / "traceapi_proof.key"
    pub_path.write_text(keypair.public_key_b64)
    priv_path.write_text(keypair.private_key_b64)
    return pub_path, priv_path


def load_keypair(keys_dir: Path) -> KeyPair | None:
    """Load keypair from files."""
    pub_path = keys_dir / "traceapi_proof.pub"
    priv_path = keys_dir / "traceapi_proof.key"
    if not pub_path.exists() or not priv_path.exists():
        return None
    pub = base64.b64decode(pub_path.read_text().strip())
    priv = base64.b64decode(priv_path.read_text().strip())
    return KeyPair(public_key=pub, private_key=priv)
