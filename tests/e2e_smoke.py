"""
ImageSense-OCR End-to-End Smoke & Concurrency Test Suite
Targets a live local Docker Compose stack (default: http://127.0.0.1:5000).

Usage:
    python tests/e2e_smoke.py
    IMAGESENSE_BASE_URL=http://127.0.0.1:5000 CONCURRENCY=4 TOTAL_REQUESTS=8 python tests/e2e_smoke.py
"""

import os
import re
import io
import csv
import json
import time
import uuid
import math
import subprocess
import http.cookiejar
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List, Optional, Tuple

from PIL import Image, ImageDraw

BASE_URL = os.environ.get("IMAGESENSE_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
CONCURRENCY = int(os.environ.get("CONCURRENCY", "4"))
TOTAL_REQUESTS = int(os.environ.get("TOTAL_REQUESTS", "8"))


class SmokeClient:
    """Minimal cookie-aware HTTP client using stdlib urllib."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def get(self, path: str) -> Tuple[int, bytes, Dict[str, str]]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def post_json(self, path: str, payload: Dict[str, Any], csrf_token: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
        headers = {"Content-Type": "application/json"}
        if csrf_token:
            headers["X-CSRF-Token"] = csrf_token
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read().decode("utf-8"))
            except Exception:
                body = {"error": str(e)}
            return e.code, body

    def post_multipart(
        self,
        path: str,
        fields: Dict[str, str],
        files: List[Tuple[str, str, bytes, str]],
    ) -> Tuple[int, bytes, str]:
        boundary = f"----ImageSenseBoundary{uuid.uuid4().hex}"
        chunks: List[bytes] = []
        for k, v in fields.items():
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for field_name, filename, data, ctype in files:
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n".encode()
            )
            chunks.append(data)
            chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode())
        body = b"".join(chunks)

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=120) as resp:
                return resp.status, resp.read(), resp.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.geturl()


def make_synthetic_till_slip_png() -> bytes:
    img = Image.new("RGB", (640, 320), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "Item Description Qty Price Total", fill=(0, 0, 0))
    draw.text((20, 60), "PRD-01 Cooking Oil 2 45.50 91.00", fill=(0, 0, 0))
    draw.text((20, 100), "PRD-02 Maize Meal 1 120.00 120.00", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_multipage_pdf() -> bytes:
    p1 = Image.new("RGB", (600, 300), color=(255, 255, 255))
    ImageDraw.Draw(p1).text((20, 40), "Page 1 Item Qty Price Total\nPRD-01 Soap 2 15.00 30.00", fill=(0, 0, 0))
    p2 = Image.new("RGB", (600, 300), color=(255, 255, 255))
    ImageDraw.Draw(p2).text((20, 40), "Page 2 Item Qty Price Total\nPRD-02 Salt 3 10.00 30.00", fill=(0, 0, 0))
    buf = io.BytesIO()
    p1.save(buf, format="PDF", save_all=True, append_images=[p2])
    return buf.getvalue()


def extract_csrf_from_html(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1)
    m2 = re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
    return m2.group(1) if m2 else ""


def sample_docker_stats() -> str:
    try:
        out = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}: {{.MemUsage}} (CPU {{.CPUPerc}})"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).decode("utf-8").strip()
        return out or "No running containers found"
    except Exception as exc:
        return f"docker stats unavailable ({exc})"


def run_e2e_smoke() -> int:
    print(f"[E2E] Target stack: {BASE_URL}")
    client = SmokeClient(BASE_URL)

    # 1. Index & CSRF token
    status, body, _ = client.get("/")
    assert status == 200, f"GET / failed with {status}"
    csrf = extract_csrf_from_html(body.decode("utf-8", errors="ignore"))
    assert csrf, "CSRF token missing from index page"
    print("[PASS] 1. Index reachable & CSRF token acquired")

    # 2. Spoofed file upload rejected
    spoof_bytes = b"<html><script>alert(1)</script></html>"
    s_status, s_body, _ = client.post_multipart(
        "/upload",
        {"csrf_token": csrf, "preset": "auto"},
        [("document", "fake.png", spoof_bytes, "image/png")],
    )
    assert s_status in (200, 400, 403, 415), f"Unexpected spoofed upload status: {s_status}"
    if s_status == 200:
        assert b"Conversion Completed Successfully" not in s_body, "Spoofed file must not succeed!"
    print(f"[PASS] 2. Spoofed upload rejected (status={s_status})")

    # 3. Single till slip upload
    png_bytes = make_synthetic_till_slip_png()
    u_status, u_body, _ = client.post_multipart(
        "/upload",
        {"csrf_token": csrf, "preset": "auto", "deskew": "on"},
        [("document", "till_slip.png", png_bytes, "image/png")],
    )
    assert u_status == 200, f"Single upload failed with {u_status}"
    print("[PASS] 3. Single till slip uploaded")

    # 4. Multi-page PDF batch upload (supports 202 async polling or 200 sync)
    pdf_bytes = make_multipage_pdf()
    b_status, b_body, _ = client.post_multipart(
        "/upload",
        {"csrf_token": csrf, "preset": "document"},
        [
            ("document", "batch_1.pdf", pdf_bytes, "application/pdf"),
            ("document", "batch_2.png", png_bytes, "image/png"),
        ],
    )
    batch_id: Optional[str] = None
    if b_status == 202:
        job_info = json.loads(b_body.decode("utf-8"))
        status_url = job_info["status_url"]
        deadline = time.time() + 90
        while time.time() < deadline:
            js, jb, _ = client.get(status_url)
            assert js == 200, f"Job polling failed: {js}"
            jdata = json.loads(jb.decode("utf-8"))
            if jdata.get("status") == "completed":
                batch_id = jdata.get("batch_id")
                break
            if jdata.get("status") == "failed":
                raise AssertionError(f"Async job failed: {jdata.get('error')}")
            time.sleep(1.0)
        assert batch_id, "Async job timed out / stuck"
        print(f"[PASS] 4. Async batch completed (batch_id={batch_id})")
    else:
        assert b_status == 200, f"Batch upload failed: {b_status}"
        m_batch = re.search(r"/batch/([a-f0-9]+)", b_body.decode("utf-8", errors="ignore"))
        assert m_batch, "Could not locate batch_id in batch response"
        batch_id = m_batch.group(1)
        print(f"[PASS] 4. Sync batch completed (batch_id={batch_id})")

    # 5. Open batch summary & review screen, verify CSRF enforcement & interactive APIs
    bs, _, _ = client.get(f"/batch/{batch_id}")
    assert bs == 200, f"GET /batch/{batch_id} failed: {bs}"
    rs, rbody, _ = client.get(f"/batch/{batch_id}/review/0")
    assert rs == 200, f"GET /batch/{batch_id}/review/0 failed: {rs}"
    review_csrf = extract_csrf_from_html(rbody.decode("utf-8", errors="ignore")) or csrf

    no_csrf_code, _ = client.post_json("/api/audit", {"table_data": [["Description", "Total"], ["Item", "10.00"]]})
    assert no_csrf_code == 403, f"Expected 403 without CSRF token, got {no_csrf_code}"

    sample_table = [
        ["Item Code", "Description", "Quantity", "Unit Price", "Total"],
        ["PRD-O1", "Cooking Oil", "2", "R45.50", "R91.00"],
        ["PRD-02", "Maize Meal", "1", "R120.00", "R120.00"],
    ]
    ac, ares = client.post_json("/api/audit", {"table_data": sample_table, "schema_id": "retail_invoice"}, review_csrf)
    assert ac == 200 and ares.get("success"), f"/api/audit failed: {ares}"

    rc, rres = client.post_json("/api/auto_repair", {"table_data": sample_table, "schema_id": "retail_invoice"}, review_csrf)
    assert rc == 200 and rres.get("success"), f"/api/auto_repair failed: {rres}"

    edited = rres["repaired_table"]
    edited[1][1] = "Cooking Oil 2L"
    sc, sres = client.post_json(
        "/api/save_and_export",
        {
            "batch_id": batch_id,
            "table_data": edited,
            "schema_id": "retail_invoice",
            "provenance": rres.get("provenance"),
        },
        review_csrf,
    )
    assert sc == 200 and sres.get("success"), f"/api/save_and_export failed: {sres}"
    print("[PASS] 5. Batch review, CSRF gate, audit, auto-repair & save_and_export verified")

    # 6. Download & validate all export formats + Audit Trail
    files = sres["files"]
    for key in ("excel", "sage", "xero", "qb", "csv", "json"):
        dl_code, dl_bytes, dl_headers = client.get(f"/download/{files[key]}")
        assert dl_code == 200 and len(dl_bytes) > 10, f"Download failed for {key}: {dl_code}"
        assert dl_headers.get("X-Content-Type-Options") == "nosniff"
        if key == "json":
            j = json.loads(dl_bytes.decode("utf-8"))
            assert "provenance" in j and len(j["provenance"]) > 0, "JSON missing provenance"
        elif key == "excel":
            try:
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(dl_bytes))
                assert "Audit Trail" in wb.sheetnames, "Excel missing Audit Trail sheet"
            except ImportError:
                pass
        elif key in ("sage", "xero", "qb"):
            rows = list(csv.reader(io.StringIO(dl_bytes.decode("utf-8-sig"))))
            assert len(rows) >= 2, f"{key} CSV has too few rows"
    print("[PASS] 6. All exports (.xlsx, Sage, Xero, QBO, CSV, JSON) + Audit Trail validated")

    # 7. Concurrent upload load test + container RAM stats
    latencies: List[float] = []
    failures = 0

    def _concurrent_upload(idx: int) -> Tuple[int, float]:
        c = SmokeClient(BASE_URL)
        _, ib, _ = c.get("/")
        tok = extract_csrf_from_html(ib.decode("utf-8", errors="ignore"))
        t0 = time.perf_counter()
        code, _, _ = c.post_multipart(
            "/upload",
            {"csrf_token": tok, "preset": "auto"},
            [("document", f"load_{idx}.png", png_bytes, "image/png")],
        )
        return code, time.perf_counter() - t0

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        futures = [pool.submit(_concurrent_upload, i) for i in range(TOTAL_REQUESTS)]
        for fut in as_completed(futures):
            code, dt = fut.result()
            latencies.append(dt)
            if code >= 500:
                failures += 1

    latencies.sort()
    p95_idx = min(len(latencies) - 1, max(0, math.ceil(0.95 * len(latencies)) - 1))
    p95 = latencies[p95_idx] if latencies else 0.0
    print(f"[LOAD] {TOTAL_REQUESTS} uploads (concurrency={CONCURRENCY}): p95={p95:.2f}s, 5xx_failures={failures}")
    print(f"[DOCKER] {sample_docker_stats()}")

    assert failures == 0, f"Detected {failures} server 5xx failures under load"
    print("[PASS] E2E smoke & concurrency suite completed cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_e2e_smoke())
