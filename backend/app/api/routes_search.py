"""Context search endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.serializers import document_to_summary
from app.database import get_db
from app.enums import DocumentStatus, DocumentType
from app.schemas import SearchFieldValue, SearchResponse, SearchResult
from app.search import search_documents

router = APIRouter()

#: Fields shown on a search result card, in display order.
KEY_FIELDS = (
    "vendor_name",
    "customer_name",
    "invoice_number",
    "id_number",
    "date",
    "total_amount",
)


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Find documents by meaning, keyword, amount or date",
    tags=["search"],
)
def search(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    document_type: DocumentType | None = Query(default=None),
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> SearchResponse:
    hits, mode = search_documents(
        db,
        q,
        limit=limit,
        document_type=document_type.value if document_type else None,
        status=status_filter.value if status_filter else None,
    )
    items = []
    for hit in hits:
        values = {field.field_name: field.value for field in hit.document.fields}
        items.append(
            SearchResult(
                document=document_to_summary(hit.document),
                score=hit.score,
                snippet=hit.snippet,
                matched_field=hit.matched_field,
                match_type=hit.match_type,
                key_fields=[
                    SearchFieldValue(field_name=name, value=values[name])
                    for name in KEY_FIELDS
                    if values.get(name)
                ],
            )
        )
    return SearchResponse(query=q, mode=mode, total=len(items), items=items)
