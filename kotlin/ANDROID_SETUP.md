# ImageSense-OCR Android Setup & Security Guide

## 1. Module Architecture
- `:core` (`kotlin/core/`) — Pure Kotlin/JVM library (`AuditEngine`, `SchemaTemplates`, `LlmValidator`, `OfflineQueueModels`, `SecureTokenStore`). Zero Android dependencies; runs fast via `gradle :core:test`.
- `:cli` (`kotlin/cli/`) — Command-line runner depending on `:core`.
- `:app` (`kotlin/app/`) — Android Jetpack Compose + Material 3 app (CameraX, ML Kit Text Recognition, Room offline queue, WorkManager sync, Android Keystore `EncryptedSharedPreferences`).

`settings.gradle.kts` automatically includes `:app` when `ANDROID_HOME`, `ANDROID_SDK_ROOT`, or `kotlin/local.properties` is present, so `:core:test` works on headless CI without the Android SDK.

## 2. On-Device OCR Trade-off: ML Kit vs. Tess4J/Tesseract
- **ML Kit Text Recognition (`com.google.mlkit:text-recognition:16.0.1`)**: Chosen for `:app` because it is ~2–4 MB, runs offline on-device with fast GPU/NNAPI acceleration, and avoids bundling 30+ MB native `libtesseract` `.so` + `tessdata` binaries per ABI.
- **Tess4J / Native Tesseract**: Better for dense bordered tables if paired with OpenCV Android SDK, but increases APK size significantly. Complex borderless/handwritten slips can optionally be refined via the authenticated backend (`/api/llm_refine`) when the user enables **Cloud VLM Sync via Server**.

## 3. Configuration & Release Signing
1. Set `BACKEND_BASE_URL` in `kotlin/gradle.properties` (must be `https://` in release builds):
   ```properties
   BACKEND_BASE_URL=https://ocr.yourdomain.co.za
   ```
2. Configure release keystore signing in `kotlin/app/build.gradle.kts` via environment variables (`KEYSTORE_PATH`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`) — never commit keystores or passwords.
3. Release builds enable R8 shrinking (`isMinifyEnabled = true`, `isShrinkResources = true`), `allowBackup="false"`, `cleartextTrafficPermitted="false"`, and Android Keystore-backed `EncryptedSharedPreferences`.

## 4. Build & Test Commands
```bash
cd kotlin

# Pure Kotlin core + parity fixtures + offline queue tests (no Android SDK needed)
gradle :core:test

# CLI demo
gradle :cli:run

# Android APK / unit tests (requires Android SDK)
gradle :app:assembleRelease
```

## 5. Google Play Data Safety Disclosures
- **Default (`Offline Only`)**: Zero data collected or shared off-device; images are stripped of EXIF/GPS metadata, stored in app-private internal storage (`filesDir/private_slips`), and auto-purged after `RETENTION_HOURS` (default `48h`).
- **Optional (`Cloud VLM Sync via Server`)**: User-initiated opt-in; extracted table data is transmitted over TLS (`https://`) to the user's configured ImageSense backend for refinement. Declare "Photos and financial documents — App functionality (optional user-initiated sync), encrypted in transit, not used for advertising."
