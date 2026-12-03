"""Durable evidence artifact writer/reader with SHA-256 hashing and secret redaction."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Settings
from app.domain.errors import PathConfinementError
from app.observability.redaction import SecretRedactor


@dataclass(slots=True)
class StoredArtifactInfo:
    """Metadata returned when saving an execution/review artifact on disk."""

    name: str
    kind: str
    storage_path: Path
    content_sha256: str
    size_bytes: int


class ArtifactStore:
    """Stores scrubbed logs, test outputs, diffs, and PR drafts in isolated per-run directories."""

    def __init__(self, settings: Settings, redactor: SecretRedactor | None = None) -> None:
        self.root = settings.artifact_root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor or SecretRedactor(settings.collect_secret_values())

    def write_text_artifact(
        self,
        *,
        run_id: str,
        kind: str,
        filename: str,
        content: str,
    ) -> StoredArtifactInfo:
        safe_name = Path(filename).name
        if not safe_name or ".." in safe_name:
            raise PathConfinementError(f"Invalid artifact filename: {filename!r}")
        run_dir = (self.root / run_id).resolve()
        run_dir.relative_to(self.root)
        run_dir.mkdir(parents=True, exist_ok=True)

        scrubbed = self.redactor.redact_text(content)
        encoded = scrubbed.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        dest = run_dir / f"{digest[:8]}_{safe_name}"
        dest.write_bytes(encoded)
        return StoredArtifactInfo(
            name=safe_name,
            kind=kind,
            storage_path=dest,
            content_sha256=digest,
            size_bytes=len(encoded),
        )

    def read_artifact_text(self, storage_path: str | Path, *, max_chars: int = 12_000) -> dict[str, Any]:
        target = Path(storage_path).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise PathConfinementError("Artifact path outside configured ARTIFACT_ROOT") from exc

        if not target.is_file():
            raise FileNotFoundError(f"Artifact file not found: {target.name}")

        raw = target.read_text(encoding="utf-8", errors="replace")
        truncated = len(raw) > max_chars
        snippet = raw[:max_chars]
        return {
            "content": self.redactor.redact_text(snippet),
            "truncated": truncated,
            "total_chars": len(raw),
        }
