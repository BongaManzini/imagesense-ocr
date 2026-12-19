"""
ImageSense - Async Job Queue Abstraction
Decouples heavy OCR/OpenCV/Tesseract/VLM workloads from Flask/Gunicorn workers.
Supports:
- ASYNC_MODE=sync (default for local dev & tests): runs inline via JobStore
- ASYNC_MODE=async: runs via background ThreadPoolExecutor (or Redis queue when REDIS_URL is set)
"""

import os
import json
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, Any, Optional

from imagesense.infra.storage import MetadataStore


class JobStore(ABC):
    """Abstract job queue interface."""

    @abstractmethod
    def submit_batch(
        self,
        owner_tenant: str,
        fn: Callable[..., Dict[str, Any]],
        *args,
        **kwargs
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    def get_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    def get_result(self, job_id: str) -> Optional[Dict[str, Any]]:
        pass


class HybridJobStore(JobStore):
    """
    Runs OCR jobs synchronously when ASYNC_MODE=sync, or asynchronously in a
    ThreadPoolExecutor (with optional Redis status mirror when REDIS_URL is set).
    """

    def __init__(self, metadata_store: MetadataStore, max_workers: int = 2):
        self.metadata_store = metadata_store
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self._redis = None
        redis_url = os.environ.get("REDIS_URL", "").strip()
        if redis_url:
            try:
                import redis  # type: ignore
                self._redis = redis.from_url(redis_url, decode_responses=True)
            except Exception:
                self._redis = None

    @property
    def async_enabled(self) -> bool:
        return os.environ.get("ASYNC_MODE", "sync").strip().lower() == "async"

    def _persist(self, job_id: str, owner_tenant: str, status: str, payload: Dict[str, Any]) -> None:
        self.metadata_store.save_job(job_id, owner_tenant, status, payload)
        if self._redis is not None:
            try:
                self._redis.setex(
                    f"imagesense:job:{job_id}",
                    3600,
                    json.dumps({"job_id": job_id, "owner_tenant": owner_tenant, "status": status, **payload}),
                )
            except Exception:
                pass

    def submit_batch(
        self,
        owner_tenant: str,
        fn: Callable[..., Dict[str, Any]],
        *args,
        **kwargs
    ) -> Dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        self._persist(job_id, owner_tenant, "queued", {})

        def _run() -> Dict[str, Any]:
            self._persist(job_id, owner_tenant, "processing", {})
            try:
                result = fn(*args, **kwargs)
                self._persist(job_id, owner_tenant, "completed", result)
                return {"job_id": job_id, "status": "completed", **result}
            except Exception as exc:
                err_payload = {"error": str(exc)}
                self._persist(job_id, owner_tenant, "failed", err_payload)
                return {"job_id": job_id, "status": "failed", **err_payload}

        if not self.async_enabled:
            return _run()

        self.executor.submit(_run)
        return {"job_id": job_id, "status": "queued"}

    def get_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        if self._redis is not None:
            try:
                raw = self._redis.get(f"imagesense:job:{job_id}")
                if raw:
                    return json.loads(raw)
            except Exception:
                pass
        return self.metadata_store.get_job(job_id)

    def get_result(self, job_id: str) -> Optional[Dict[str, Any]]:
        return self.get_status(job_id)
