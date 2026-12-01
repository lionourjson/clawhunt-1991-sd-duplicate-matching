# Supply and demand duplicate matching

FastAPI and SQLAlchemy service for fictional supply and demand records. PostgreSQL 16 stores records and review decisions. All API data in tests is synthetic.

## Run

Requires Python 3.11+, PostgreSQL 16, and an isolated application database. Install the pinned dependencies and provide the connection URLs through the environment or a secret manager. No password or database URL is embedded in application or fixture code.

```bash
python -m pip install -r requirements.txt
export APP_DATABASE_URL="$APP_DB_URL"
python -m alembic upgrade head
python -m uvicorn app.main:app
```

Set `APP_DB_URL` in the execution environment. For tests, `APP_DATABASE_TEST_URL` and `APP_DATABASE_ADMIN_URL` can provide explicit URLs; use a dedicated test database. When the test URL is absent, the fixture builds one from `APP_DATABASE_HOST` / `PGHOST`, `APP_DATABASE_PORT` / `PGPORT`, `APP_DATABASE_USER` / `PGUSER`, and `APP_DATABASE_PASSWORD` / `PGPASSWORD`. The local defaults are host `127.0.0.1`, port `5432`, role `postgres`, and isolated database `clawhunt_1991_test`; override the database name with `APP_DATABASE_TEST_NAME`. No password is embedded in the repository. When the admin URL is absent, it is derived from the test URL with database `postgres`. The fixture creates the dedicated test database when the configured role permits it, then creates and drops only this project's tables. During pytest, `APP_DATABASE_URL` defaults to the test URL when unset; set it explicitly if the test process needs a different application URL.

```bash
python -m pytest -v
python -m scripts.evaluate_precision --output reports/precision.md
```

The local test integration uses real PostgreSQL, not SQLite. The table stores the deterministic integration stub's vectors in PostgreSQL JSON; production-scale nearest-neighbor indexing can replace this column and query adapter with pgvector when the extension is provisioned. The service uses cosine similarity for its current deterministic test and small-workspace data path.

## API

All endpoints require `X-Org-Id`, `X-Site-Id`, `X-User-Id`, and `X-User-Role`. The deployed API must sit behind a trusted identity gateway that strips client-supplied identity headers and sets these values from the authenticated session. Review actions require role `reviewer`; missing or other roles receive 403. Tenant and site mismatches receive 403; unknown IDs receive 404.

- `POST /api/sd/items`: create a draft. JSON fields: `kind` (`request` or `capability`), `kind_type`, `title`, and optional `description`.
- `POST /api/sd/items/{id}/submit`: submit a draft for review. It transitions to `pending_review` and returns duplicate candidates with the successful submission. Candidate matches do not block submission.
- `GET /api/sd/items/{id}/duplicates`: return candidate `id`, `similarity`, and `matched_rules`.
- `POST /api/sd/items/{id}/merge`: reviewer body `{ "target_id": "<UUID>" }`. A pending review item closes with `close_reason=duplicate` and `duplicate_of` pointing to the target.
- `POST /api/sd/items/{id}/not-duplicate`: reviewer body `{ "other_id": "<UUID>" }`. The canonical unordered pair decision suppresses future candidate results in both directions.

## Matching rules

`SD_DUP_SIM` defaults to `0.88` and must be between zero and one. The matcher returns each eligible candidate once, with the union of its matched rules:

1. Same organization and site, same `kind` and `kind_type`, with records no more than 90 days apart.
2. Same organization and site, candidate status `pending_review` or `published`, within 180 days, and vector cosine at least `SD_DUP_SIM`.
3. Same organization and site with equal title after Unicode NFKC normalization, case folding, and removal of non-alphanumeric characters.

Deleted, closed, and rejected candidates are not offered for review. UUID parsing and body fields are validated by FastAPI/Pydantic. Merge locks source and target rows in stable ID order, validates both tenant scopes and target state, and updates the source in one transaction. Repeated identical merges are idempotent. Not-duplicate inserts use a database unique constraint and PostgreSQL conflict handling for idempotence under concurrent requests.

## Model gateway boundary

`EmbeddingGateway` is the adapter contract. `DeterministicEmbeddingGateway` is a local deterministic stand-in, not a production model. Item submission computes the vector before changing review state; a gateway failure returns 503 and the database dependency rolls back. Replace the adapter with the approved internal model gateway and provision its credentials via environment variables. This repository does not send data to a third-party SDK.

## Synthetic quality check

`data/duplicate_pairs.json` contains 30 hand-authored fictional pairs: positive examples for the three rules and negative examples for scope, category, threshold, status, deletion, and time windows. `scripts/evaluate_precision.py` evaluates them with the same pure rule evaluator used for live candidate search. `reports/precision.md` is generated by the command above. The set is a deterministic acceptance check; it is not a production quality estimate. Production calibration needs an approved labeled dataset.

## Project files

- `app/duplicate_matching.py`: title normalization, cosine score, deterministic embedding adapter, shared rule evaluator.
- `app/duplicate_service.py`: tenant-scoped candidate search, submission, merge, and not-duplicate state transitions.
- `app/main.py` and `app/schemas.py`: HTTP endpoints and request/response validation.
- `app/models/duplicate.py` and `alembic/versions/0001_supply_demand_duplicates.py`: PostgreSQL tables and initial migration.
- `tests/test_duplicates.py`: service, API, boundary, role, tenant, rollback, and idempotency checks.
- `data/duplicate_pairs.json` and `reports/precision.md`: fictional benchmark and generated report.
