import os
import tempfile
from pathlib import Path

# Provide isolated test environment variables before importing app
os.environ.setdefault("JWT_SECRET", "pytest-jwt-secret-key-at-least-32-bytes")
os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite:///{(Path(tempfile.gettempdir()) / 'soa10_bai2_test_init.db').as_posix()}",
)
os.environ.setdefault("REDIS_URL", "memory://")
os.environ.setdefault("FORCE_HTTPS", "false")
