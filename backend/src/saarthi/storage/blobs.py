"""Raw page snapshots: local folder in dev, S3 (versioned bucket) in AWS. Kept for audit and re-processing."""

from __future__ import annotations

import gzip
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class BlobStore(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes | None: ...
    def written(self, folder: str) -> dict[str, datetime]: ...  # key -> when it was last written


def key_for(url: str, content_hash: str) -> str:
    return f"pages/{hashlib.sha1(url.encode()).hexdigest()[:2]}/{hashlib.sha1(url.encode()).hexdigest()}/{content_hash}.html.gz"


class LocalBlobStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, data: bytes) -> str:
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(gzip.compress(data))
        tmp.replace(p)  # atomic overwrite: captures and block caches change when a page changes
        return key

    def get(self, key: str) -> bytes | None:
        p = self.root / key
        return gzip.decompress(p.read_bytes()) if p.exists() else None

    def written(self, folder: str) -> dict[str, datetime]:
        d = self.root / folder
        if not d.is_dir():
            return {}
        return {f"{folder}/{e.name}": datetime.fromtimestamp(e.stat().st_mtime, UTC) for e in os.scandir(d) if e.is_file() and not e.name.endswith(".tmp")}


class S3BlobStore:
    def __init__(self, bucket: str) -> None:
        import boto3  # type: ignore[import-not-found]

        self.bucket = bucket
        self._s3 = boto3.client("s3")

    def put(self, key: str, data: bytes) -> str:
        self._s3.put_object(Bucket=self.bucket, Key=key, Body=gzip.compress(data), ServerSideEncryption="aws:kms")
        return key

    def get(self, key: str) -> bytes | None:
        try:
            obj = self._s3.get_object(Bucket=self.bucket, Key=key)
        except self._s3.exceptions.NoSuchKey:
            return None
        return gzip.decompress(obj["Body"].read())

    def written(self, folder: str) -> dict[str, datetime]:
        pages = self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=folder + "/")
        return {o["Key"]: o["LastModified"] for page in pages for o in page.get("Contents", [])}
