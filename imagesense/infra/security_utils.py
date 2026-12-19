"""
ImageSense - Security, Privacy (POPIA/GDPR), Rate-Limiting & Sanitization Utilities
Centralizes:
- Magic-byte file type sniffing (no extension-only trust)
- Image pixel & PDF page/DPI limits (decompression bomb & OOM defense)
- Path-containment verification (path traversal defense)
- CSV / Excel formula injection defense (preserving genuine negative numbers)
- In-memory sliding-window rate limiting & daily VLM cost/call caps
- Redacted logging helpers (no PII, OCR text, prompts, or API keys in logs)
"""

import os
import re
import time
import uuid
import hmac
import hashlib
import logging
import threading
from collections import defaultdict, deque
from typing import Dict, Any, Optional, Tuple, Deque
from PIL import Image

# ---------------------------------------------------------------------------
# Configurable Security & Privacy Limits
# ---------------------------------------------------------------------------

MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "64"))
MAX_IMAGE_PIXELS = int(os.environ.get("MAX_IMAGE_PIXELS", str(25_000_000)))  # 25 MP
MAX_PDF_PAGES = int(os.environ.get("MAX_PDF_PAGES", "25"))
PDF_RENDER_DPI = min(int(os.environ.get("PDF_RENDER_DPI", "200")), 300)
RETENTION_HOURS = float(os.environ.get("RETENTION_HOURS", "48"))

# Privacy mode: "offline_only" (default, POPIA-safe) or "cloud_vlm"
PRIVACY_MODE = os.environ.get("IMAGESENSE_PRIVACY_MODE", "offline_only").strip().lower()

# Daily Cloud VLM caps per tenant
DAILY_VLM_CALL_CAP = int(os.environ.get("DAILY_VLM_CALL_CAP", "100"))
DAILY_VLM_COST_CAP_USD = float(os.environ.get("DAILY_VLM_COST_CAP_USD", "1.00"))

# Formula injection prefixes for spreadsheet cells
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_INVISIBLE_LEADING_CHARS = "\ufeff\u200b\u200c\u200d\u2060\u00a0 \t\r\n\v\f"
_GENUINE_NUMBER_RE = re.compile(r"^-?\d[\d,\s]*(\.\d+)?$")
_PAREN_NEGATIVE_RE = re.compile(r"^\(\s*\d[\d,\s]*(\.\d+)?\s*\)$")

# Magic byte signatures for allowed document/image formats
MAGIC_SIGNATURES: Tuple[Tuple[str, bytes, Optional[Tuple[int, bytes]]], ...] = (
    ("png", b"\x89PNG\r\n\x1a\n", None),
    ("jpeg", b"\xff\xd8\xff", None),
    ("gif", b"GIF87a", None),
    ("gif", b"GIF89a", None),
    ("bmp", b"BM", None),
    ("tiff", b"II*\x00", None),
    ("tiff", b"MM\x00*", None),
    ("webp", b"RIFF", (8, b"WEBP")),
    ("pdf", b"%PDF-", None),
)

logger = logging.getLogger("imagesense.security")


def redact_value(text: Optional[str], keep_chars: int = 0) -> str:
    """Redacts sensitive text/PII/API keys before logging."""
    if not text:
        return "<empty>"
    if keep_chars > 0 and len(text) > keep_chars:
        return f"{text[:keep_chars]}***[REDACTED len={len(text)}]"
    return f"[REDACTED len={len(text)}]"


def sniff_file_type(header_bytes: bytes) -> Optional[str]:
    """
    Identifies real file type from leading magic bytes.
    Returns canonical format name ('png', 'jpeg', 'pdf', etc.) or None if unrecognized.
    """
    if not header_bytes:
        return None
    for fmt, prefix, extra in MAGIC_SIGNATURES:
        if header_bytes.startswith(prefix):
            if extra is not None:
                offset, expected = extra
                if len(header_bytes) < offset + len(expected):
                    continue
                if header_bytes[offset:offset + len(expected)] != expected:
                    continue
            return fmt
    return None


def validate_magic_bytes(file_storage, claimed_ext: Optional[str] = None) -> Tuple[bool, Optional[str], str]:
    """
    Reads the first 32 bytes of a Werkzeug FileStorage (or binary stream),
    rewinds it, and verifies the magic bytes match an allowed format.
    """
    stream = getattr(file_storage, "stream", file_storage)
    pos = stream.tell()
    header = stream.read(32)
    stream.seek(pos)

    detected = sniff_file_type(header)
    if not detected:
        return False, None, "Unsupported or spoofed file content (magic bytes mismatch)."

    if claimed_ext:
        norm_ext = claimed_ext.lower().lstrip(".")
        if norm_ext == "jpg":
            norm_ext = "jpeg"
        if norm_ext in {"tif", "tiff"}:
            norm_ext = "tiff"
        if norm_ext != detected:
            return False, detected, f"File extension '.{claimed_ext}' does not match detected content '{detected}'."

    if detected != "pdf":
        try:
            Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
            with Image.open(stream) as img:
                img.verify()
        except Exception:
            return False, detected, "Corrupted or oversized image payload rejected."
        finally:
            stream.seek(pos)

    return True, detected, "OK"


def generate_opaque_filename(ext: str) -> str:
    """Generates an unpredictable UUID-based filename with a safe lowercase extension."""
    clean_ext = re.sub(r"[^a-z0-9]", "", ext.lower())
    return f"{uuid.uuid4().hex}.{clean_ext}" if clean_ext else uuid.uuid4().hex


def is_path_within_root(target_path: str, root_dir: str) -> bool:
    """Strict path containment check preventing '../' traversal and symlink escapes."""
    if not target_path or "\x00" in target_path:
        return False
    real_root = os.path.realpath(root_dir)
    real_target = os.path.realpath(target_path)
    try:
        return os.path.commonpath([real_root, real_target]) == real_root and real_target != real_root
    except ValueError:
        return False


def safe_resolve_in_dir(root_dir: str, filename: str) -> Optional[str]:
    """Resolves a single-segment filename strictly inside root_dir."""
    if not filename or "/" in filename or "\\" in filename or "\x00" in filename:
        return None
    if filename in (".", ".."):
        return None
    candidate = os.path.join(root_dir, filename)
    if is_path_within_root(candidate, root_dir):
        return os.path.realpath(candidate)
    return None


def sanitize_spreadsheet_cell(value: Any) -> str:
    """
    Defends against CSV/Excel formula injection (DDE/CSV injection) without
    corrupting genuine negative numbers or accounting values.
    Strips invisible Unicode format/whitespace characters before checking prefixes.
    """
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(_INVISIBLE_LEADING_CHARS)
    if not stripped:
        return s

    # Preserve genuine negative numbers (e.g. -45.00, -1,250.50, (45.00))
    if _GENUINE_NUMBER_RE.match(stripped) or _PAREN_NEGATIVE_RE.match(stripped):
        return s

    if stripped[0] in _FORMULA_PREFIXES or s[0] in _FORMULA_PREFIXES:
        return "'" + s
    return s


# ---------------------------------------------------------------------------
# In-Memory Rate Limiter & Daily VLM Quota Tracker
# ---------------------------------------------------------------------------

def _get_redis_client():
    redis_url = os.environ.get("REDIS_URL", "").strip()
    if not redis_url:
        return None
    try:
        import redis  # type: ignore
        return redis.from_url(redis_url, decode_responses=True)
    except Exception:
        return None


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter (Redis-backed when REDIS_URL is set, in-memory fallback)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._events: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
        self._redis = _get_redis_client()

    def allow(self, scope: str, actor: str, max_requests: int, window_seconds: int) -> Tuple[bool, int]:
        now = time.time()
        cutoff = now - window_seconds
        if self._redis is not None:
            try:
                rkey = f"imagesense:rl:{scope}:{actor or 'anonymous'}"
                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(rkey, 0, cutoff)
                pipe.zcard(rkey)
                _, count = pipe.execute()
                if int(count) >= max_requests:
                    return False, max(1, window_seconds)
                pipe2 = self._redis.pipeline()
                pipe2.zadd(rkey, {f"{now}:{uuid.uuid4().hex[:6]}": now})
                pipe2.expire(rkey, window_seconds + 5)
                pipe2.execute()
                return True, 0
            except Exception:
                pass

        key = (scope, actor or "anonymous")
        with self._lock:
            q = self._events[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - q[0])))
                return False, retry_after
            q.append(now)
            return True, 0


_VLM_QUOTA_LUA = """
local ckey = KEYS[1]
local skey = KEYS[2]
local call_cap = tonumber(ARGV[1])
local cost_cap = tonumber(ARGV[2])
local est_cost = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])
local calls = tonumber(redis.call('GET', ckey) or '0')
local cost = tonumber(redis.call('GET', skey) or '0')
if (calls + 1) > call_cap then
  return {0, 'call_cap'}
end
if (cost + est_cost) > cost_cap then
  return {0, 'cost_cap'}
end
redis.call('INCR', ckey)
redis.call('EXPIRE', ckey, ttl)
redis.call('INCRBYFLOAT', skey, est_cost)
redis.call('EXPIRE', skey, ttl)
return {1, 'ok'}
"""


class DailyVlmQuotaTracker:
    """Tracks per-tenant daily Cloud VLM calls and estimated USD spend (atomic Redis or in-memory)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._usage: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._redis = _get_redis_client()

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def check_and_record(self, tenant_id: str, estimated_cost_usd: float = 0.0005) -> Tuple[bool, str]:
        if PRIVACY_MODE != "cloud_vlm":
            return False, "Cloud VLM is disabled in offline_only privacy mode."
        day = self._today()
        if self._redis is not None:
            ckey = f"imagesense:vlm:calls:{tenant_id or 'default'}:{day}"
            skey = f"imagesense:vlm:cost:{tenant_id or 'default'}:{day}"
            try:
                res = self._redis.eval(
                    _VLM_QUOTA_LUA, 2, ckey, skey,
                    DAILY_VLM_CALL_CAP, DAILY_VLM_COST_CAP_USD, estimated_cost_usd, 86400
                )
                if int(res[0]) == 1:
                    return True, "OK"
                reason = res[1] if len(res) > 1 else "cap"
                if reason == "call_cap":
                    return False, f"Daily Cloud VLM call cap ({DAILY_VLM_CALL_CAP}) reached."
                return False, f"Daily Cloud VLM cost cap (${DAILY_VLM_COST_CAP_USD:.2f}) reached."
            except Exception:
                # Atomic INCR + rollback fallback if Lua EVAL is disabled
                try:
                    new_calls = self._redis.incr(ckey)
                    self._redis.expire(ckey, 86400)
                    if int(new_calls) > DAILY_VLM_CALL_CAP:
                        self._redis.decr(ckey)
                        return False, f"Daily Cloud VLM call cap ({DAILY_VLM_CALL_CAP}) reached."
                    new_cost = float(self._redis.incrbyfloat(skey, estimated_cost_usd))
                    self._redis.expire(skey, 86400)
                    if new_cost > DAILY_VLM_COST_CAP_USD:
                        self._redis.decr(ckey)
                        self._redis.incrbyfloat(skey, -estimated_cost_usd)
                        return False, f"Daily Cloud VLM cost cap (${DAILY_VLM_COST_CAP_USD:.2f}) reached."
                    return True, "OK"
                except Exception:
                    pass

        key = (tenant_id or "default", day)
        with self._lock:
            rec = self._usage.setdefault(key, {"calls": 0, "cost_usd": 0.0})
            if rec["calls"] + 1 > DAILY_VLM_CALL_CAP:
                return False, f"Daily Cloud VLM call cap ({DAILY_VLM_CALL_CAP}) reached."
            if rec["cost_usd"] + estimated_cost_usd > DAILY_VLM_COST_CAP_USD:
                return False, f"Daily Cloud VLM cost cap (${DAILY_VLM_COST_CAP_USD:.2f}) reached."
            rec["calls"] += 1
            rec["cost_usd"] += estimated_cost_usd
            return True, "OK"


rate_limiter = SlidingWindowRateLimiter()
vlm_quota = DailyVlmQuotaTracker()


def constant_time_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def hash_tenant_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()[:16]
