"""Deterministic text embeddings and shared rule evaluation for live and offline checks."""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

SIMILARITY_THRESHOLD = 0.88
RULE_WINDOW_DAYS = 90
VECTOR_WINDOW_DAYS = 180
ELIGIBLE_STATUSES = {"pending_review", "published"}


class EmbeddingGateway(Protocol):
    def embed(self, text: str) -> list[float]: ...


class DeterministicEmbeddingGateway:
    """Local integration stub; replace this adapter with the approved model gateway."""

    def __init__(self, dimensions: int = 128):
        if dimensions < 8:
            raise ValueError("dimensions must be at least 8")
        self.dimensions = dimensions

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for token in re.findall(r"[\w\u3400-\u9fff]+", unicodedata.normalize("NFKC", text).casefold()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        return vector


def normalized_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(char for char in normalized if char.isalnum())


def cosine_similarity(left: Sequence[float] | None, right: Sequence[float] | None) -> float | None:
    if not left or not right or len(left) != len(right) or len(left) > 4096:
        return None
    try:
        a = [float(value) for value in left]
        b = [float(value) for value in right]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (*a, *b)):
        return None
    norm_a = math.hypot(*a)
    norm_b = math.hypot(*b)
    if norm_a == 0 or norm_b == 0:
        return None
    normalized_dot = sum((x / norm_a) * (y / norm_b) for x, y in zip(a, b))
    return max(-1.0, min(1.0, normalized_dot))


def evaluate_pair(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    threshold: float = SIMILARITY_THRESHOLD,
) -> dict[str, Any]:
    """Return rule hits and best score. Mappings support ORM objects and report data."""
    left_date = _as_datetime(left.get("created_at"))
    right_date = _as_datetime(right.get("created_at"))
    age = abs((left_date - right_date).total_seconds()) if left_date and right_date else None
    same_scope = left.get("org_id") == right.get("org_id") and left.get("site_id") == right.get("site_id")
    live = right.get("status") in ELIGIBLE_STATUSES and right.get("deleted_at") is None
    hits: list[str] = []
    scores: list[float] = []

    if (
        same_scope and live and age is not None and age <= timedelta(days=RULE_WINDOW_DAYS).total_seconds()
        and left.get("kind") == right.get("kind")
        and left.get("kind_type") == right.get("kind_type")
    ):
        hits.append("same_kind_type_90d")
        scores.append(1.0)

    if (
        same_scope and live and age is not None and age <= timedelta(days=VECTOR_WINDOW_DAYS).total_seconds()
        and right.get("status") in ELIGIBLE_STATUSES
    ):
        similarity = cosine_similarity(left.get("embedding"), right.get("embedding"))
        if similarity is not None and similarity >= threshold:
            hits.append("vector_cosine_180d")
            scores.append(similarity)

    left_title = normalized_title(str(left.get("title", "")))
    right_title = normalized_title(str(right.get("title", "")))
    if same_scope and live and left_title and left_title == right_title:
        hits.append("normalized_title_exact")
        scores.append(1.0)

    return {"matched_rules": hits, "similarity": max(scores, default=0.0)}


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None
