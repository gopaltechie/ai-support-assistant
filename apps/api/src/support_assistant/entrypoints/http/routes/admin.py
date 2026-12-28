from __future__ import annotations

from pathlib import PurePath
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from support_assistant.domain.documents import Audience
from support_assistant.domain.errors import NotFound, ValidationFailed
from support_assistant.entrypoints.http.deps import ContainerDep
from support_assistant.entrypoints.http.security import AdminPrincipal
from support_assistant.observability.logging import get_logger

router = APIRouter(prefix="/v1/admin", tags=["admin"])
_log = get_logger(__name__)


class DocumentOut(BaseModel):
    id: UUID
    source_path: str
    title: str
    audience: str
    status: str
    version: int
    chunks: int
    error: str | None = None


class IngestOut(BaseModel):
    source_path: str
    status: str
    chunks: int
    warnings: list[str]
    error: str | None = None


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(container: ContainerDep, _: AdminPrincipal) -> list[DocumentOut]:
    return [
        DocumentOut(
            id=d.id,
            source_path=d.source_path,
            title=d.title,
            audience=d.audience.value,
            status=d.status.value,
            version=d.version,
            chunks=d.chunk_count,
            error=d.error,
        )
        for d in container.chunk_store.list_documents()
    ]


@router.post("/documents", response_model=IngestOut, status_code=201)
async def upload_document(
    container: ContainerDep,
    admin: AdminPrincipal,
    file: Annotated[UploadFile, File()],
    audience: Annotated[Audience, Form()] = Audience.PUBLIC,
) -> IngestOut:
    # Never trust a client filename as a path: keep the final component only.
    name = PurePath((file.filename or "").replace("\\", "/")).name
    if not name or name.startswith("."):
        raise ValidationFailed("A file name is required.")
    limit = container.settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ValidationFailed(f"File exceeds the {container.settings.max_upload_mb} MB limit.")
    result = container.ingest.execute(name, data, audience=audience)
    _log.info(
        "document_uploaded",
        by=str(admin.user_id),
        source=result.source_path,
        status=result.status,
        audience=audience.value,
    )
    return IngestOut(
        source_path=result.source_path,
        status=result.status,
        chunks=result.chunks,
        warnings=result.warnings,
        error=result.error,
    )


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: UUID, container: ContainerDep, admin: AdminPrincipal) -> None:
    if not container.chunk_store.delete_document(document_id):
        raise NotFound("Document not found.")
    _log.info("document_deleted", by=str(admin.user_id), document_id=str(document_id))
