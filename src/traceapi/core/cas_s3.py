"""S3/MinIO CAS backend — content-addressed storage on S3-compatible object store."""

from __future__ import annotations

import boto3
from botocore.exceptions import ClientError

from traceapi.core.hashing import sha256_bytes


def _key_for(digest: str) -> str:
    return f"sha256/{digest[:2]}/{digest[2:4]}/{digest}"


class S3CAS:
    """CAS backed by S3 or MinIO. Requires boto3 (via aioboto3 or boto3)."""

    def __init__(
        self,
        bucket: str,
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        immutable: bool = False,
    ) -> None:
        self.bucket = bucket
        self.region = region
        self.endpoint_url = endpoint_url
        self.immutable = immutable
        kw = {"region_name": region, "service_name": "s3"}
        if endpoint_url:
            kw["endpoint_url"] = endpoint_url
        if access_key and secret_key:
            kw["aws_access_key_id"] = access_key
            kw["aws_secret_access_key"] = secret_key
        self._client = boto3.client(**kw)

    def put(self, data: bytes) -> str:
        digest = sha256_bytes(data)
        key = _key_for(digest)
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return digest
        except ClientError:
            pass
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return digest

    def get(self, digest: str) -> bytes | None:
        key = _key_for(digest)
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except ClientError:
            return None

    def exists(self, digest: str) -> bool:
        key = _key_for(digest)
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def delete(self, digest: str) -> bool:
        if self.immutable:
            raise RuntimeError("CAS is in immutable (WORM) mode: deletion prohibited")
        key = _key_for(digest)
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def path(self, digest: str):
        raise NotImplementedError("S3 CAS has no local path")

    def size(self, digest: str) -> int | None:
        key = _key_for(digest)
        try:
            resp = self._client.head_object(Bucket=self.bucket, Key=key)
            return resp.get("ContentLength")
        except ClientError:
            return None

    def list_object_digests(self, prefix: str = "sha256/") -> list[tuple[str, int]]:
        """List all CAS objects. Returns [(digest, size_bytes), ...]."""
        seen: dict[str, int] = {}
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents") or []:
                key = obj["Key"]
                # key format: sha256/xx/xx/digest
                parts = key.split("/")
                if len(parts) >= 4:
                    digest = parts[-1]
                    size = obj.get("Size", 0) or 0
                    if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                        seen[digest] = size
        return list(seen.items())

    def delete_objects_batch(self, digests: list[str]) -> int:
        """Delete multiple objects. Returns count deleted. Immutable mode raises."""
        if self.immutable:
            raise RuntimeError("CAS is in immutable (WORM) mode: deletion prohibited")
        if not digests:
            return 0
        keys = [{"Key": _key_for(d)} for d in digests]
        deleted = 0
        for i in range(0, len(keys), 1000):
            batch = keys[i : i + 1000]
            resp = self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch})
            deleted += len(resp.get("Deleted") or [])
        return deleted
