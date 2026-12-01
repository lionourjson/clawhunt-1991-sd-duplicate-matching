"""Tenant scoped duplicate search and review state transitions."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.duplicate_matching import (
    ELIGIBLE_STATUSES,
    EmbeddingGateway,
    SIMILARITY_THRESHOLD,
    evaluate_pair,
)
from app.models.duplicate import DuplicateDecision, SDItem
from app.models.base import new_uuid


def item_view(item: SDItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "org_id": item.org_id,
        "site_id": item.site_id,
        "kind": item.kind,
        "kind_type": item.kind_type,
        "title": item.title,
        "description": item.description,
        "status": item.status,
        "embedding": item.embedding,
        "created_at": item.created_at,
        "deleted_at": item.deleted_at,
    }


def get_owned_item(session: Session, item_id: uuid.UUID, org_id: str, site_id: str) -> SDItem:
    item = session.scalar(select(SDItem).where(SDItem.id == item_id))
    if item is None or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail="item not found")
    if item.org_id != org_id or item.site_id != site_id:
        raise HTTPException(status_code=403, detail="item is outside the caller's organization or site")
    return item


def find_duplicates(
    session: Session,
    item: SDItem,
    *,
    threshold: float = SIMILARITY_THRESHOLD,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Find active candidates. Existing not-duplicate decisions suppress a pair both ways."""
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("similarity threshold must be between 0 and 1")
    current = now or datetime.now(timezone.utc)
    rows = session.scalars(
        select(SDItem).where(
            SDItem.org_id == item.org_id,
            SDItem.site_id == item.site_id,
            SDItem.id != item.id,
            SDItem.deleted_at.is_(None),
            SDItem.status.in_(ELIGIBLE_STATUSES),
        )
    ).all()
    ids = [item.id, *(row.id for row in rows)]
    decisions = session.scalars(
        select(DuplicateDecision).where(
            DuplicateDecision.org_id == item.org_id,
            DuplicateDecision.site_id == item.site_id,
            DuplicateDecision.left_item_id.in_(ids),
            DuplicateDecision.right_item_id.in_(ids),
        )
    ).all() if len(ids) > 1 else []
    suppressed = {(decision.left_item_id, decision.right_item_id) for decision in decisions}
    current_data = item_view(item)
    results: list[dict[str, Any]] = []
    for candidate in rows:
        candidate_created = candidate.created_at
        if candidate_created is not None and candidate_created > current:
            continue
        pair = tuple(sorted((item.id, candidate.id), key=str))
        if pair in suppressed:
            continue
        outcome = evaluate_pair(current_data, item_view(candidate), threshold=threshold)
        if outcome["matched_rules"]:
            results.append({
                "id": str(candidate.id),
                "similarity": round(float(outcome["similarity"]), 6),
                "matched_rules": outcome["matched_rules"],
            })
    results.sort(key=lambda row: (-row["similarity"], row["id"]))
    return results


def submit_for_review(
    session: Session,
    item: SDItem,
    *,
    gateway: EmbeddingGateway,
    threshold: float = SIMILARITY_THRESHOLD,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    if item.status == "pending_review":
        return find_duplicates(session, item, threshold=threshold, now=now)
    if item.status != "draft":
        raise HTTPException(status_code=409, detail="only draft items can be submitted")
    vector = gateway.embed(f"{item.title}\n{item.description}")
    if not vector or any(not isinstance(value, (int, float)) for value in vector):
        raise HTTPException(status_code=503, detail="embedding gateway returned an invalid vector")
    item.embedding = [float(value) for value in vector]
    item.status = "pending_review"
    item.submitted_at = now or datetime.now(timezone.utc)
    session.flush()
    return find_duplicates(session, item, threshold=threshold, now=now)


def merge_duplicate(
    session: Session,
    *,
    item_id: uuid.UUID,
    target_id: uuid.UUID,
    org_id: str,
    site_id: str,
) -> SDItem:
    if item_id == target_id:
        raise HTTPException(status_code=422, detail="an item cannot be merged into itself")
    source = get_owned_item(session, item_id, org_id, site_id)
    target = get_owned_item(session, target_id, org_id, site_id)
    locked = session.scalars(
        select(SDItem)
        .where(SDItem.id.in_([source.id, target.id]))
        .order_by(SDItem.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    by_id = {row.id: row for row in locked}
    source, target = by_id[item_id], by_id[target_id]
    if source.status == "closed" and source.close_reason == "duplicate" and source.duplicate_of == target.id:
        return source
    if source.status != "pending_review":
        raise HTTPException(status_code=409, detail="source item must be pending review")
    if target.status not in ELIGIBLE_STATUSES:
        raise HTTPException(status_code=409, detail="target item must be pending review or published")
    source.status = "closed"
    source.close_reason = "duplicate"
    source.duplicate_of = target.id
    session.flush()
    return source


def record_not_duplicate(
    session: Session,
    *,
    item_id: uuid.UUID,
    other_id: uuid.UUID,
    org_id: str,
    site_id: str,
    reviewer_id: str,
) -> None:
    if item_id == other_id:
        raise HTTPException(status_code=422, detail="an item cannot be marked against itself")
    get_owned_item(session, item_id, org_id, site_id)
    get_owned_item(session, other_id, org_id, site_id)
    left, right = sorted((item_id, other_id), key=str)
    statement = pg_insert(DuplicateDecision).values(
        id=new_uuid(),
        org_id=org_id,
        site_id=site_id,
        left_item_id=left,
        right_item_id=right,
        decision="not_duplicate",
        decided_by=reviewer_id,
        created_by=reviewer_id,
    ).on_conflict_do_nothing(
        constraint="uq_sd_duplicate_pair"
    )
    session.execute(statement)
    session.flush()
