"""FastAPI endpoints for supply/demand items and duplicate review."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.orm import Session

from app import schemas
from app.config import SIMILARITY_THRESHOLD
from app.db import get_db
from app.duplicate_matching import DeterministicEmbeddingGateway
from app.duplicate_service import (
    find_duplicates,
    get_owned_item,
    merge_duplicate,
    record_not_duplicate,
    submit_for_review,
)
from app.models.base import new_uuid
from app.models.duplicate import SDItem

app = FastAPI(title="Supply and Demand Duplicate Matching API", version="1.0.0")
gateway = DeterministicEmbeddingGateway()


class Caller:
    def __init__(self, org_id: str, site_id: str, user_id: str, role: str):
        self.org_id = org_id
        self.site_id = site_id
        self.user_id = user_id
        self.role = role


def caller_context(
    x_org_id: Annotated[str, Header(min_length=1, max_length=64)],
    x_site_id: Annotated[str, Header(min_length=1, max_length=64)],
    x_user_id: Annotated[str, Header(min_length=1, max_length=64)],
    x_user_role: Annotated[str, Header(min_length=1, max_length=32)],
) -> Caller:
    return Caller(x_org_id, x_site_id, x_user_id, x_user_role)


def reviewer_context(caller: Caller = Depends(caller_context)) -> Caller:
    if caller.role != "reviewer":
        raise HTTPException(status_code=403, detail="reviewer role required")
    return caller


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.post("/api/sd/items", response_model=schemas.ItemOut, status_code=201)
def create_item(
    payload: schemas.ItemCreate,
    caller: Caller = Depends(caller_context),
    session: Session = Depends(get_db),
) -> SDItem:
    item = SDItem(
        id=new_uuid(),
        kind=payload.kind,
        kind_type=payload.kind_type,
        title=payload.title,
        description=payload.description,
        status="draft",
        org_id=caller.org_id,
        site_id=caller.site_id,
        created_by=caller.user_id,
    )
    session.add(item)
    session.flush()
    return item


@app.post("/api/sd/items/{item_id}/submit", response_model=schemas.SubmissionResult)
def submit_item(
    item_id: uuid.UUID,
    caller: Caller = Depends(caller_context),
    session: Session = Depends(get_db),
) -> dict:
    item = get_owned_item(session, item_id, caller.org_id, caller.site_id)
    try:
        candidates = submit_for_review(
            session, item, gateway=gateway, threshold=SIMILARITY_THRESHOLD
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="duplicate matching dependency failed") from exc
    return {"item": item, "duplicate_candidates": candidates}


@app.get("/api/sd/items/{item_id}/duplicates", response_model=schemas.DuplicateList)
def get_duplicates(
    item_id: uuid.UUID,
    caller: Caller = Depends(caller_context),
    session: Session = Depends(get_db),
) -> dict:
    item = get_owned_item(session, item_id, caller.org_id, caller.site_id)
    return {
        "item_id": item.id,
        "candidates": find_duplicates(session, item, threshold=SIMILARITY_THRESHOLD),
    }


@app.post("/api/sd/items/{item_id}/merge", response_model=schemas.ItemOut)
def merge_item(
    item_id: uuid.UUID,
    payload: schemas.MergeRequest,
    caller: Caller = Depends(reviewer_context),
    session: Session = Depends(get_db),
) -> SDItem:
    return merge_duplicate(
        session,
        item_id=item_id,
        target_id=payload.target_id,
        org_id=caller.org_id,
        site_id=caller.site_id,
    )


@app.post("/api/sd/items/{item_id}/not-duplicate", response_model=schemas.NotDuplicateResult)
def mark_not_duplicate(
    item_id: uuid.UUID,
    payload: schemas.NotDuplicateRequest,
    caller: Caller = Depends(reviewer_context),
    session: Session = Depends(get_db),
) -> dict[str, bool]:
    record_not_duplicate(
        session,
        item_id=item_id,
        other_id=payload.other_id,
        org_id=caller.org_id,
        site_id=caller.site_id,
        reviewer_id=caller.user_id,
    )
    return {"recorded": True}
