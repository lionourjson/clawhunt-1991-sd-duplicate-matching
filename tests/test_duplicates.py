"""Service and HTTP tests against the isolated PostgreSQL fixture."""
from __future__ import annotations

import math
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from app.duplicate_matching import evaluate_pair
from app.duplicate_service import find_duplicates, merge_duplicate, record_not_duplicate
from app.models.duplicate import DuplicateDecision, SDItem
from tests.conftest import HEADERS, MEMBER_HEADERS

API = "/api/sd/items"


def payload(title: str, *, kind_type: str = "studio") -> dict:
    return {"kind": "request", "kind_type": kind_type, "title": title, "description": "synthetic description"}


def insert_item(
    session,
    *,
    title: str,
    kind_type: str = "studio",
    kind: str = "request",
    status: str = "pending_review",
    org_id: str = "org-fable",
    site_id: str = "site-north",
    embedding: list[float] | None = None,
    created_at: datetime | None = None,
) -> SDItem:
    item = SDItem(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        kind=kind,
        kind_type=kind_type,
        title=title,
        description="fictional test record",
        status=status,
        embedding=embedding,
        created_at=created_at or datetime.now(timezone.utc),
        updated_at=created_at or datetime.now(timezone.utc),
        created_by="synthetic-user",
    )
    session.add(item)
    session.flush()
    return item


def create_and_submit(client, title: str, *, kind_type: str = "studio") -> tuple[str, dict]:
    created = client.post(API, json=payload(title, kind_type=kind_type), headers=HEADERS)
    assert created.status_code == 201
    item_id = created.json()["id"]
    submitted = client.post(f"{API}/{item_id}/submit", headers=HEADERS)
    assert submitted.status_code == 200
    return item_id, submitted.json()


def test_rule_one_same_org_kind_type_within_90_days(db_session):
    now = datetime.now(timezone.utc)
    item = insert_item(db_session, title="studio demand", created_at=now, embedding=[0.0, 1.0])
    candidate = insert_item(
        db_session, title="another studio", created_at=now - timedelta(days=90), embedding=[1.0, 0.0]
    )
    matches = find_duplicates(db_session, item, now=now)
    assert [candidate["id"] for candidate in matches] == [str(candidate.id)]
    assert "same_kind_type_90d" in matches[0]["matched_rules"]


def test_rule_one_excludes_older_than_90_days(db_session):
    now = datetime.now(timezone.utc)
    item = insert_item(db_session, title="today", created_at=now)
    insert_item(db_session, title="old same kind", created_at=now - timedelta(days=90, seconds=1))
    assert find_duplicates(db_session, item, now=now) == []


def test_rule_two_cosine_equal_to_default_threshold_hits():
    left = {"org_id": "o", "site_id": "s", "kind": "request", "kind_type": "a", "title": "one", "status": "pending_review", "deleted_at": None, "created_at": "2026-11-20T00:00:00Z", "embedding": [1.0, 0.0]}
    right = {**left, "kind_type": "b", "title": "two", "embedding": [0.88, math.sqrt(1 - 0.88**2)]}
    assert evaluate_pair(left, right)["matched_rules"] == ["vector_cosine_180d"]


def test_rule_two_excludes_below_threshold_and_outside_180_days(db_session):
    now = datetime.now(timezone.utc)
    item = insert_item(db_session, title="vector source", kind_type="a", embedding=[1.0, 0.0], created_at=now)
    insert_item(db_session, title="below threshold", kind_type="b", embedding=[0.87, math.sqrt(1 - 0.87**2)], created_at=now)
    insert_item(db_session, title="outside window", kind_type="c", embedding=[1.0, 0.0], created_at=now - timedelta(days=180, seconds=1))
    assert find_duplicates(db_session, item, now=now) == []


def test_rule_two_includes_exact_180_day_boundary(db_session):
    now = datetime.now(timezone.utc)
    item = insert_item(db_session, title="vector source", kind_type="a", embedding=[1.0, 0.0], created_at=now)
    target = insert_item(db_session, title="vector target", kind_type="b", embedding=[1.0, 0.0], created_at=now - timedelta(days=180))
    matches = find_duplicates(db_session, item, now=now)
    assert matches[0]["id"] == str(target.id)
    assert "vector_cosine_180d" in matches[0]["matched_rules"]


def test_rule_three_normalizes_unicode_case_and_punctuation(db_session):
    item = insert_item(db_session, title="  Ｃｏｌｄ-chain: 需求! ", kind_type="a", embedding=[1.0, 0.0])
    target = insert_item(db_session, title="cold chain 需求", kind_type="b", embedding=[0.0, 1.0])
    matches = find_duplicates(db_session, item)
    assert matches[0]["id"] == str(target.id)
    assert matches[0]["matched_rules"] == ["normalized_title_exact"]


def test_empty_or_malformed_vectors_do_not_raise():
    base = {"org_id": "o", "site_id": "s", "kind": "request", "kind_type": "a", "title": "left", "status": "pending_review", "deleted_at": None, "created_at": "2026-11-20T00:00:00Z", "embedding": []}
    target = {**base, "kind_type": "b", "title": "right", "embedding": [float("nan")]}
    assert evaluate_pair(base, target)["matched_rules"] == []


def test_submit_attaches_candidates_without_blocking(client):
    _, _ = create_and_submit(client, "First request")
    created = client.post(API, json=payload("Second request"), headers=HEADERS)
    item_id = created.json()["id"]
    submitted = client.post(f"{API}/{item_id}/submit", headers=HEADERS)
    assert submitted.status_code == 200
    assert submitted.json()["item"]["status"] == "pending_review"
    assert len(submitted.json()["duplicate_candidates"]) == 1
    assert submitted.json()["duplicate_candidates"][0]["matched_rules"] == ["same_kind_type_90d"]


def test_merge_closes_new_item_and_is_idempotent(client):
    source_id, _ = create_and_submit(client, "New demand")
    target_id, _ = create_and_submit(client, "Existing demand")
    merged = client.post(f"{API}/{source_id}/merge", json={"target_id": target_id}, headers=HEADERS)
    assert merged.status_code == 200
    assert merged.json()["status"] == "closed"
    assert merged.json()["close_reason"] == "duplicate"
    assert merged.json()["duplicate_of"] == target_id
    again = client.post(f"{API}/{source_id}/merge", json={"target_id": target_id}, headers=HEADERS)
    assert again.status_code == 200


def test_not_duplicate_suppresses_pair_in_both_directions_and_is_idempotent(client):
    first_id, _ = create_and_submit(client, "Pair alpha")
    second_id, result = create_and_submit(client, "Pair beta")
    assert result["duplicate_candidates"]
    request = {"other_id": second_id}
    marked = client.post(f"{API}/{first_id}/not-duplicate", json=request, headers=HEADERS)
    assert marked.status_code == 200
    repeated = client.post(f"{API}/{second_id}/not-duplicate", json={"other_id": first_id}, headers=HEADERS)
    assert repeated.status_code == 200
    for item_id in (first_id, second_id):
        candidates = client.get(f"{API}/{item_id}/duplicates", headers=HEADERS)
        assert candidates.status_code == 200
        assert candidates.json()["candidates"] == []


def test_merge_requires_reviewer_role(client):
    source_id, _ = create_and_submit(client, "Member source")
    target_id, _ = create_and_submit(client, "Member target")
    response = client.post(
        f"{API}/{source_id}/merge",
        json={"target_id": target_id},
        headers=MEMBER_HEADERS,
    )
    assert response.status_code == 403


def test_cross_site_item_access_is_forbidden(client):
    other_site = {**HEADERS, "X-Site-Id": "site-secret"}
    item = client.post(API, json=payload("Private record"), headers=other_site).json()
    response = client.get(f"{API}/{item['id']}/duplicates", headers=HEADERS)
    assert response.status_code == 403


def test_cross_org_item_access_is_forbidden(client):
    other_org = {**HEADERS, "X-Org-Id": "org-secret"}
    item = client.post(API, json=payload("Private org record"), headers=other_org).json()
    response = client.get(f"{API}/{item['id']}/duplicates", headers=HEADERS)
    assert response.status_code == 403


def test_self_merge_invalid_uuid_and_extra_body_fields_rejected(client):
    item_id, _ = create_and_submit(client, "Self merge")
    self_merge = client.post(f"{API}/{item_id}/merge", json={"target_id": item_id}, headers=HEADERS)
    assert self_merge.status_code == 422
    bad_uuid = client.get(f"{API}/not-a-uuid/duplicates", headers=HEADERS)
    assert bad_uuid.status_code == 422
    extra = client.post(f"{API}/{item_id}/merge", json={"target_id": item_id, "org_id": "spoof"}, headers=HEADERS)
    assert extra.status_code == 422


def test_mark_not_duplicate_requires_existing_same_tenant_objects(client):
    item_id, _ = create_and_submit(client, "Known item")
    unknown = client.post(
        f"{API}/{item_id}/not-duplicate",
        json={"other_id": str(uuid.uuid4())},
        headers=HEADERS,
    )
    assert unknown.status_code == 404


def test_embedding_gateway_failure_rolls_back_submit(client, monkeypatch):
    from app import main

    class FailedGateway:
        def embed(self, text: str) -> list[float]:
            raise TimeoutError("synthetic gateway timeout")

    item = client.post(API, json=payload("Gateway failure"), headers=HEADERS)
    item_id = item.json()["id"]
    monkeypatch.setattr(main, "gateway", FailedGateway())
    response = client.post(f"{API}/{item_id}/submit", headers=HEADERS)
    assert response.status_code == 503
    stored = client.get(f"{API}/{item_id}/duplicates", headers=HEADERS)
    assert stored.status_code == 200
    assert client.post(f"{API}/{item_id}/submit", headers=HEADERS).status_code == 503


def test_merge_rejects_source_outside_pending_review(client):
    created = client.post(API, json=payload("Not submitted"), headers=HEADERS)
    target_id, _ = create_and_submit(client, "Published target")
    result = client.post(
        f"{API}/{created.json()['id']}/merge",
        json={"target_id": target_id},
        headers=HEADERS,
    )
    assert result.status_code == 409


def test_not_duplicate_persistence_uses_canonical_pair_key(db_session):
    first = insert_item(db_session, title="Canonical A")
    second = insert_item(db_session, title="Canonical B")
    record_not_duplicate(db_session, item_id=first.id, other_id=second.id, org_id=first.org_id, site_id=first.site_id, reviewer_id="reviewer")
    record_not_duplicate(db_session, item_id=second.id, other_id=first.id, org_id=first.org_id, site_id=first.site_id, reviewer_id="reviewer")
    assert len(db_session.scalars(select(DuplicateDecision)).all()) == 1


def test_merge_with_missing_target_fails_without_mutating_source(client):
    source_id, _ = create_and_submit(client, "Source with missing target")
    response = client.post(
        f"{API}/{source_id}/merge",
        json={"target_id": str(uuid.uuid4())},
        headers=HEADERS,
    )
    assert response.status_code == 404
    source = client.get(f"{API}/{source_id}/duplicates", headers=HEADERS)
    assert source.status_code == 200


def test_three_rules_return_all_matching_rule_names(db_session):
    now = datetime.now(timezone.utc)
    item = insert_item(db_session, title="same title", kind_type="x", embedding=[1.0, 0.0], created_at=now)
    target = insert_item(db_session, title="Same-title", kind_type="x", embedding=[1.0, 0.0], created_at=now)
    matches = find_duplicates(db_session, item, now=now)
    assert matches[0]["id"] == str(target.id)
    assert set(matches[0]["matched_rules"]) == {"same_kind_type_90d", "vector_cosine_180d", "normalized_title_exact"}


def test_precision_evaluation_meets_acceptance_for_30_fictional_pairs():
    from scripts.evaluate_precision import build_report

    report = build_report(Path("data/duplicate_pairs.json"))
    assert "| Precision | 100.0% |" in report
    assert "| Target met | yes |" in report


def test_empty_candidates_and_unknown_item(client):
    created = client.post(API, json=payload("No similar record"), headers=HEADERS)
    item_id = created.json()["id"]
    empty = client.get(f"{API}/{item_id}/duplicates", headers=HEADERS)
    assert empty.status_code == 200
    assert empty.json()["candidates"] == []
    unknown = client.get(f"{API}/{uuid.uuid4()}/duplicates", headers=HEADERS)
    assert unknown.status_code == 404


def test_item_create_rejects_blank_title_and_unsupported_kind(client):
    blank_title = client.post(API, json={**payload(" ")}, headers=HEADERS)
    bad_kind = client.post(API, json={**payload("A title"), "kind": "other"}, headers=HEADERS)
    assert blank_title.status_code == 422
    assert bad_kind.status_code == 422


def test_merge_checks_target_tenant_and_reviewable_status(client):
    source_id, _ = create_and_submit(client, "Merge source")
    draft_target = client.post(API, json=payload("Draft target"), headers=HEADERS).json()
    not_reviewable = client.post(
        f"{API}/{source_id}/merge",
        json={"target_id": draft_target["id"]},
        headers=HEADERS,
    )
    assert not_reviewable.status_code == 409
    other_org = {**HEADERS, "X-Org-Id": "org-secret"}
    foreign_target = client.post(API, json=payload("Foreign target"), headers=other_org).json()
    forbidden = client.post(
        f"{API}/{source_id}/merge",
        json={"target_id": foreign_target["id"]},
        headers=HEADERS,
    )
    assert forbidden.status_code == 403


def test_concurrent_not_duplicate_marks_create_one_pair(pg_engine):
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    org_id = f"org-race-{uuid.uuid4()}"
    site_id = "site-race"
    with factory.begin() as session:
        first = insert_item(session, title="Concurrent A", org_id=org_id, site_id=site_id)
        second = insert_item(session, title="Concurrent B", org_id=org_id, site_id=site_id)
        first_id, second_id = first.id, second.id

    barrier = Barrier(2)

    def mark(item_id, other_id):
        with factory.begin() as session:
            barrier.wait(timeout=10)
            record_not_duplicate(
                session, item_id=item_id, other_id=other_id,
                org_id=org_id, site_id=site_id, reviewer_id="reviewer-race",
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [
                pool.submit(mark, first_id, second_id),
                pool.submit(mark, second_id, first_id),
            ]
            for result in results:
                result.result(timeout=20)
        with factory() as session:
            rows = session.scalars(
                select(DuplicateDecision).where(
                    DuplicateDecision.org_id == org_id,
                    DuplicateDecision.left_item_id.in_([first_id, second_id]),
                    DuplicateDecision.right_item_id.in_([first_id, second_id]),
                )
            ).all()
            assert len(rows) == 1
    finally:
        with factory.begin() as session:
            session.execute(delete(DuplicateDecision).where(DuplicateDecision.org_id == org_id))
            session.execute(delete(SDItem).where(SDItem.id.in_([first_id, second_id])))


def test_concurrent_merge_is_serialized_and_idempotent(pg_engine):
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    org_id = f"org-merge-{uuid.uuid4()}"
    site_id = "site-merge"
    now = datetime.now(timezone.utc)
    with factory.begin() as session:
        target = insert_item(session, title="Concurrent target", org_id=org_id, site_id=site_id, status="published", created_at=now)
        source = insert_item(session, title="Concurrent source", org_id=org_id, site_id=site_id, created_at=now)
        source_id, target_id = source.id, target.id

    barrier = Barrier(2)

    def merge_once():
        with factory.begin() as session:
            barrier.wait(timeout=10)
            item = merge_duplicate(
                session, item_id=source_id, target_id=target_id,
                org_id=org_id, site_id=site_id,
            )
            return item.status, item.duplicate_of

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(merge_once) for _ in range(2)]
            assert [result.result(timeout=20) for result in results] == [
                ("closed", target_id), ("closed", target_id),
            ]
    finally:
        with factory.begin() as session:
            session.execute(delete(SDItem).where(SDItem.id == source_id))
            session.execute(delete(SDItem).where(SDItem.id == target_id))
