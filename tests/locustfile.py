"""
Optional Locust load-test profile for ImageSense-OCR.
Run with:
    locust -f tests/locustfile.py --host http://127.0.0.1:5000
"""

import io
import re
from PIL import Image, ImageDraw
from locust import HttpUser, task, between


def _build_sample_png() -> bytes:
    img = Image.new("RGB", (500, 250), color=(255, 255, 255))
    ImageDraw.Draw(img).text((20, 40), "Item Qty Price Total\nOil 2 45.00 90.00", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


SAMPLE_PNG = _build_sample_png()


class ImageSenseUser(HttpUser):
    wait_time = between(1, 3)

    @task(1)
    def upload_and_audit(self):
        r_idx = self.client.get("/")
        m = re.search(r'name="csrf_token"\s+value="([^"]+)"', r_idx.text)
        csrf = m.group(1) if m else ""

        self.client.post(
            "/upload",
            data={"csrf_token": csrf, "preset": "auto"},
            files={"document": ("slip.png", SAMPLE_PNG, "image/png")},
        )
