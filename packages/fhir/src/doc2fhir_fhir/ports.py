"""Port protocols for FHIR server interactions (Hexagonal boundary for doc2fhir-fhir)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from doc2fhir_contracts import ValidationMessage

if TYPE_CHECKING:
    from doc2fhir_fhir.client import ServerResponse


class FhirLoaderPort(Protocol):
    """Minimal server surface required by `convert_and_load`."""

    base_url: str

    def validate(self, resource: dict[str, Any]) -> list[ValidationMessage]: ...

    def transaction(self, bundle: dict[str, Any]) -> ServerResponse: ...

    def put(self, resource: dict[str, Any]) -> ServerResponse: ...


class FhirReaderPort(Protocol):
    """Read-only server surface for patient timeline queries."""

    base_url: str

    def read(self, resource_type: str, resource_id: str) -> dict[str, Any] | None: ...

    def search(
        self, resource_type: str, params: dict[str, str], *, max_resources: int = 1000
    ) -> tuple[list[dict[str, Any]], bool]: ...
