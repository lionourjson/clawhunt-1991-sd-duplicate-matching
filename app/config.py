"""Application settings are supplied only through environment variables."""
import os


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"required environment variable {name} is missing")
    return value


DATABASE_URL = required("APP_DATABASE_URL")
SIMILARITY_THRESHOLD = float(os.getenv("SD_DUP_SIM", "0.88"))
if not 0.0 <= SIMILARITY_THRESHOLD <= 1.0:
    raise RuntimeError("SD_DUP_SIM must be between 0 and 1")
