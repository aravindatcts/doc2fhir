"""Path-jailed local filesystem artifact store implementing `ArtifactStore`."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from doc2fhir_api.application.errors import NotFoundError


class LocalArtifactStore:
    """Stores and reads run PDFs and JSON artifacts strictly inside `base_dir`."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._base_dir.mkdir(parents=True, exist_ok=True)

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def resolve_safe_path(self, path: Path) -> Path:
        """Resolve symlinks and verify target resides strictly inside `base_dir`."""
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self._base_dir):
            raise NotFoundError("Artifact path is outside the allowed sessions directory.")
        return resolved

    def write_pdf(self, run_id: str, filename: str, content: bytes) -> Path:
        session_dir = self.resolve_safe_path(self._base_dir / run_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = self.resolve_safe_path(session_dir / filename)
        pdf_path.write_bytes(content)
        return pdf_path

    def read_json(self, path: Path | None) -> dict[str, Any] | None:
        if path is None:
            return None
        safe = self.resolve_safe_path(path)
        if not safe.exists():
            return None
        data = json.loads(safe.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def summary_path(self, pdf_path: Path) -> Path:
        safe_pdf = self.resolve_safe_path(pdf_path)
        return self.resolve_safe_path(safe_pdf.parent / "clinical-summary.json")

    def read_text(self, path: Path) -> str:
        safe = self.resolve_safe_path(path)
        return safe.read_text(encoding="utf-8")

    def write_text(self, path: Path, text: str) -> None:
        safe = self.resolve_safe_path(path)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=safe.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(text)
            temporary.replace(safe)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
