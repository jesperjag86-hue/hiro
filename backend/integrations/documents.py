"""The document store: where the documents' bytes live when not in the database (DOCUMENTS_URL).

    DOCUMENTS_URL=                         none: the bytes stay in the database (tests, local)
    DOCUMENTS_URL=file:///data/documents   a folder (Docker: a volume; one per app)
    DOCUMENTS_URL=azure://<account>/<container>[/<prefix>]
                                           Azure Blob Storage, logged in as the container's
                                           managed identity (no key); needs the azure extra:
                                           azure-storage-blob and azure-identity

Every document is kept under its SHA-256 (ab/abcdef...), so the same file is stored once and
what comes back can be checked (database/documents.py does, when moving documents out).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse


class DocumentStore(Protocol):
    def put(self, digest: str, data: bytes) -> str: ...  # returns the location
    def get(self, location: str) -> bytes: ...
    def delete(self, location: str) -> None: ...


def key(digest: str) -> str:
    return f"{digest[:2]}/{digest}"


class FolderDocuments:
    """A folder: written to a temporary name first, so a half-written file is never read."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, location: str) -> Path:
        path = (self.root / location).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError(f"{location!r} is outside the document folder")
        return path

    def put(self, digest: str, data: bytes) -> str:
        location = key(digest)
        path = self._path(location)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(f".{os.getpid()}.partial")
            partial.write_bytes(data)
            partial.replace(path)
        return location

    def get(self, location: str) -> bytes:
        return self._path(location).read_bytes()

    def delete(self, location: str) -> None:
        self._path(location).unlink(missing_ok=True)


class AzureBlobDocuments:
    """A container in Azure Blob Storage. `container` is a ContainerClient (tests: a fake)."""

    def __init__(self, container: Any, prefix: str = ""):
        self.container = container
        self.prefix = prefix.strip("/")

    @classmethod
    def from_url(cls, url: str) -> AzureBlobDocuments:
        parsed = urlparse(url)
        container, _, prefix = parsed.path.lstrip("/").partition("/")
        try:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import ContainerClient
        except ImportError as error:
            raise RuntimeError("DOCUMENTS_URL=azure://... needs azure-storage-blob and azure-identity") from error
        client = ContainerClient(f"https://{parsed.netloc}.blob.core.windows.net", container,
                                 credential=DefaultAzureCredential())
        return cls(client, prefix)

    def _name(self, location: str) -> str:
        return f"{self.prefix}/{location}" if self.prefix else location

    def put(self, digest: str, data: bytes) -> str:
        location = key(digest)
        self.container.upload_blob(self._name(location), data, overwrite=True)
        return location

    def get(self, location: str) -> bytes:
        return self.container.download_blob(self._name(location)).readall()

    def delete(self, location: str) -> None:
        try:
            self.container.delete_blob(self._name(location))
        except Exception as error:  # already gone: fine
            if type(error).__name__ != "ResourceNotFoundError":
                raise


def document_store(url: str) -> DocumentStore | None:
    """DOCUMENTS_URL as a store; empty: None (the bytes stay in the database)."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme == "file":
        return FolderDocuments(parsed.path)
    if parsed.scheme == "azure":
        return AzureBlobDocuments.from_url(url)
    raise ValueError(f"DOCUMENTS_URL must start with file:// or azure://, got {url!r}")
