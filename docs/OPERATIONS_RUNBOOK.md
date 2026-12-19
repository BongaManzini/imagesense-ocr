# ImageSense-OCR Operations Runbook (Single 2–4 GB VPS)

## 1. Initial Production Deploy
```bash
# 1. Configure environment (never commit .env)
cp .env.example .env
# Set DOMAIN=ocr.yourdomain.co.za, FLASK_SECRET_KEY=$(openssl rand -hex 32),
# IMAGESENSE_PRIVACY_MODE=offline_only, TRUST_PROXY_HOPS=1

# 2. Validate & start stack (Caddy TLS + Flask/Gunicorn + Redis)
docker compose config -q
docker compose up --build -d

# 3. Verify liveness & readiness
curl -fsS http://127.0.0.1:5000/healthz
curl -fsS http://127.0.0.1:5000/readyz
```

## 2. Secret Rotation (`FLASK_SECRET_KEY` / `IMAGESENSE_AUTH_TOKEN`)
1. Generate a new 32-byte hex secret: `openssl rand -hex 32`.
2. Update `FLASK_SECRET_KEY` (and/or `IMAGESENSE_AUTH_TOKEN`) in `.env`.
3. Recreate the app container with zero-downtime recreate:
   ```bash
   docker compose up -d --no-deps --force-recreate imagesense-ocr
   ```
   *(Existing browser sessions will be invalidated and must re-start.)*

## 3. Memory & Load Verification
```bash
# End-to-end smoke + concurrency + container RAM report
python tests/e2e_smoke.py

# Optional sustained load test
locust -f tests/locustfile.py --host https://ocr.yourdomain.co.za
```
Target budget on a 2–4 GB VPS: `imagesense-ocr` capped at `1536M`–`2048M`, `redis` at `256M`, `caddy` at `128M`.

## 4. Backups & Restore Verification
```bash
# Create & integrity-verify backup
./scripts/backup_and_restore.sh

# Restore from a backup
./scripts/backup_and_restore.sh --restore backups/imagesense_sqlite_YYYYMMDDTHHMMSSZ.db
```

## 5. Incident Response
- **High RAM / Stuck OCR Workers**: `docker compose logs --tail=100 imagesense-ocr`, verify `MAX_IMAGE_PIXELS` / `MAX_PDF_PAGES` in `.env`, restart app: `docker compose restart imagesense-ocr`.
- **Disk Full from Uploads**: Run manual purge or lower `RETENTION_HOURS` (e.g. `12`) and restart.
- **Suspected Key/Token Compromise**: Rotate `FLASK_SECRET_KEY` + `IMAGESENSE_AUTH_TOKEN` (and `GEMINI_API_KEY` if `cloud_vlm` was enabled) immediately, then review structured JSON logs.
