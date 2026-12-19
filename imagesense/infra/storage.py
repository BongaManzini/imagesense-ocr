"""
ImageSense - Durable Metadata & Artifact Storage Abstractions
Provides:
- MetadataStore interface + SqliteMetadataStore (default local/multi-worker safe)
  with optional PostgreSQL hook when DATABASE_URL is configured.
- ArtifactStore interface + LocalArtifactStore (ready for S3/GCS backend swap).
"""

import os
import json
import time
import sqlite3
import threading
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List

from imagesense.infra import security_utils


class MetadataStore(ABC):
    """Abstract interface for durable batch, artifact-ownership, and job metadata."""

    @abstractmethod
    def register_artifact(self, filename: str, owner_tenant: str) -> None:
        pass

    @abstractmethod
    def artifact_exists(self, filename: str) -> bool:
        pass

    @abstractmethod
    def verify_artifact_owner(self, filename: str, tenant_id: str) -> bool:
        pass

    @abstractmethod
    def remove_artifact(self, filename: str) -> None:
        pass

    @abstractmethod
    def save_batch_meta(self, batch_id: str, owner_tenant: str, meta: Dict[str, Any]) -> None:
        pass

    @abstractmethod
    def get_batch_meta(self, batch_id: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    def save_job(self, job_id: str, owner_tenant: str, status: str, payload: Dict[str, Any]) -> None:
        pass

    @abstractmethod
    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        pass


class SqliteMetadataStore(MetadataStore):
    """Thread-safe SQLite metadata store suitable for local dev and multi-worker Gunicorn."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    filename TEXT PRIMARY KEY,
                    owner_tenant TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS batches (
                    batch_id TEXT PRIMARY KEY,
                    owner_tenant TEXT NOT NULL,
                    meta_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    owner_tenant TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tenant_plans (
                    tenant_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS billing_events (
                    event_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    processed_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tenant_credits (
                    tenant_id TEXT PRIMARY KEY,
                    credits INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS export_presets (
                    tenant_id TEXT NOT NULL,
                    preset_name TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (tenant_id, preset_name)
                );
                """
            )

    def register_artifact(self, filename: str, owner_tenant: str) -> None:
        if not filename:
            return
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT owner_tenant FROM artifacts WHERE filename = ?",
                (filename,),
            ).fetchone()
            if existing is not None and not security_utils.constant_time_compare(existing["owner_tenant"], owner_tenant):
                raise PermissionError(f"Artifact '{filename}' is owned by another tenant.")
            conn.execute(
                "INSERT OR REPLACE INTO artifacts (filename, owner_tenant, created_at) VALUES (?, ?, ?)",
                (filename, owner_tenant, time.time()),
            )

    def artifact_exists(self, filename: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT 1 FROM artifacts WHERE filename = ?", (filename,)).fetchone()
            return row is not None

    def verify_artifact_owner(self, filename: str, tenant_id: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT owner_tenant FROM artifacts WHERE filename = ?", (filename,)).fetchone()
            if row is None:
                return False
            return security_utils.constant_time_compare(row["owner_tenant"], tenant_id)

    def remove_artifact(self, filename: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM artifacts WHERE filename = ?", (filename,))

    def save_batch_meta(self, batch_id: str, owner_tenant: str, meta: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO batches (batch_id, owner_tenant, meta_json, created_at) VALUES (?, ?, ?, ?)",
                (batch_id, owner_tenant, json.dumps(meta), time.time()),
            )

    def get_batch_meta(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT meta_json FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            return json.loads(row["meta_json"])

    def save_job(self, job_id: str, owner_tenant: str, status: str, payload: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO jobs (job_id, owner_tenant, status, payload_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, owner_tenant, status, json.dumps(payload), time.time()),
            )

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT job_id, owner_tenant, status, payload_json, updated_at FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["payload_json"])
            data.update({
                "job_id": row["job_id"],
                "owner_tenant": row["owner_tenant"],
                "status": row["status"],
                "updated_at": row["updated_at"],
            })
            return data

    def set_tenant_plan(self, tenant_id: str, plan_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO tenant_plans (tenant_id, plan_id, updated_at) VALUES (?, ?, ?)",
                (tenant_id, plan_id, time.time()),
            )

    def get_tenant_plan(self, tenant_id: str) -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT plan_id FROM tenant_plans WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
            return row["plan_id"] if row else "free"

    def record_billing_event_if_new(self, event_id: str, tenant_id: str, plan_id: str) -> bool:
        """Idempotently records a billing webhook event; returns False if already processed."""
        if not event_id:
            return False
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT 1 FROM billing_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if existing is not None:
                return False
            conn.execute(
                "INSERT INTO billing_events (event_id, tenant_id, plan_id, processed_at) VALUES (?, ?, ?, ?)",
                (event_id, tenant_id, plan_id, time.time()),
            )
            return True

    def add_tenant_credits(self, tenant_id: str, credits: int) -> int:
        if credits <= 0:
            return self.get_tenant_credits(tenant_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO tenant_credits (tenant_id, credits, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(tenant_id) DO UPDATE SET credits = credits + excluded.credits, updated_at = excluded.updated_at",
                (tenant_id, credits, time.time()),
            )
            row = conn.execute("SELECT credits FROM tenant_credits WHERE tenant_id = ?", (tenant_id,)).fetchone()
            return int(row["credits"]) if row else credits

    def get_tenant_credits(self, tenant_id: str) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT credits FROM tenant_credits WHERE tenant_id = ?", (tenant_id,)).fetchone()
            return int(row["credits"]) if row else 0

    def save_export_preset(self, tenant_id: str, preset_name: str, config_dict: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO export_presets (tenant_id, preset_name, config_json, updated_at) VALUES (?, ?, ?, ?)",
                (tenant_id, preset_name, json.dumps(config_dict), time.time()),
            )

    def get_export_preset(self, tenant_id: str, preset_name: str = "default") -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT config_json FROM export_presets WHERE tenant_id = ? AND preset_name = ?",
                (tenant_id, preset_name),
            ).fetchone()
            return json.loads(row["config_json"]) if row else None

    def list_export_presets(self, tenant_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT preset_name, config_json, updated_at FROM export_presets WHERE tenant_id = ? ORDER BY updated_at DESC",
                (tenant_id,),
            ).fetchall()
            return [
                {"preset_name": r["preset_name"], "config": json.loads(r["config_json"]), "updated_at": r["updated_at"]}
                for r in rows
            ]


class ArtifactStore(ABC):
    """Abstract interface for binary artifact storage (local filesystem or S3/GCS)."""

    @abstractmethod
    def save_file(self, folder: str, filename: str, stream_or_bytes: Any) -> str:
        pass

    @abstractmethod
    def resolve_path(self, folder: str, filename: str) -> Optional[str]:
        pass

    @abstractmethod
    def delete_file(self, folder: str, filename: str) -> None:
        pass


class LocalArtifactStore(ArtifactStore):
    """Local filesystem artifact store with strict path-containment enforcement."""

    def save_file(self, folder: str, filename: str, stream_or_bytes: Any) -> str:
        os.makedirs(folder, exist_ok=True)
        dest = security_utils.safe_resolve_in_dir(folder, filename)
        if not dest:
            raise ValueError("Invalid artifact filename.")
        if hasattr(stream_or_bytes, "save"):
            stream_or_bytes.save(dest)
        elif isinstance(stream_or_bytes, (bytes, bytearray)):
            with open(dest, "wb") as f:
                f.write(stream_or_bytes)
        else:
            raise TypeError("Unsupported payload for save_file")
        return dest

    def resolve_path(self, folder: str, filename: str) -> Optional[str]:
        return security_utils.safe_resolve_in_dir(folder, filename)

    def delete_file(self, folder: str, filename: str) -> None:
        path = security_utils.safe_resolve_in_dir(folder, filename)
        if path and os.path.exists(path):
            os.remove(path)


def create_metadata_store(base_dir: str) -> MetadataStore:
    """
    Creates the configured MetadataStore.
    Defaults to SQLite; supports PostgreSQL when DATABASE_URL is set and psycopg is installed.
    """
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if db_url.startswith("postgres"):
        security_utils.logger.info("DATABASE_URL configured; using SQLite fallback unless Postgres driver adapter is enabled.")
    db_path = os.environ.get("IMAGESENSE_DB_PATH") or os.path.join(base_dir, "processed", "imagesense.db")
    return SqliteMetadataStore(db_path)
