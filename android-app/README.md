# IDP Android Client

Native Android client for the FastAPI Intelligent Document Processing (IDP) backend in
[`../backend`](../backend). The app captures documents, uploads batches for OCR and
field extraction, lets a human verify low-confidence fields, and exports consolidated
reports.

Built with Kotlin, Jetpack Compose, Material 3, MVVM, Coroutines/Flow, Retrofit, OkHttp,
CameraX, Coil, and manual dependency injection.

## Requirements

- JDK 17 (AGP 8.7.3 does not run on JDK 11)
- Android Studio Ladybug or newer (optional; the included wrapper works from the CLI)
- Android SDK Platform 35 and Build Tools 35.0.0
- Android 8.0 (API 26) or newer on the device/emulator
- The backend running and reachable from the device

The build uses:

| Component | Version |
| --- | --- |
| Android Gradle Plugin | 8.7.3 |
| Gradle | 8.9 (wrapper included) |
| Kotlin | 2.0.21 |
| Compose BOM | 2024.12.01 |
| compileSdk / targetSdk | 35 |
| minSdk | 26 |

## Build and install

```bash
cd android-app

# Point Gradle at your SDK if ANDROID_HOME is not set.
echo "sdk.dir=$HOME/Android/Sdk" > local.properties

./gradlew assembleDebug
# APK: app/build/outputs/apk/debug/app-debug.apk

# With a device or emulator attached:
./gradlew installDebug
```

Run static analysis:

```bash
./gradlew lintDebug
```

## Start the backend

From the repository root:

```bash
cd backend
source .venv/bin/activate          # or create it with: python3.12 -m venv .venv
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

`--host 0.0.0.0` is required for a physical phone on the same Wi-Fi network.

## Connect the app to the backend

The app defaults to `http://10.0.2.2:8000/api/v1/`, which maps to the host machine's
`localhost` from the Android emulator.

For a physical phone:

1. Find the laptop's LAN address (for example `192.168.1.25`).
2. Open the app, tap the gear icon in the top bar.
3. Enter `http://192.168.1.25:8000/api/v1/` and save.
4. Keep the phone and laptop on the same network and allow port 8000 through the
   laptop firewall if needed.

The URL is normalized to include `http://` and a trailing slash. The setting is stored
in `SharedPreferences`; Retrofit is rebuilt automatically when it changes. Cleartext HTTP
is enabled in the manifest for local demos.

## Features

### Capture & Upload

- Live CameraX preview with a shutter button; captures are staged as JPEG files.
- `OpenMultipleDocuments` picker for PDF, JPG, and PNG files.
- Batch staging with per-file removal, 20-document and 25-MB-per-file limits.
- Streaming multipart upload with real progress (`ProgressRequestBody`), so large files
  are never loaded into memory.
- Navigates to the processing queue after a successful upload.

### Processing Queue

- Lists processed documents with filename, type chip (`INVOICE`, `RECEIPT`, `FORM`, `ID`),
  latency badge, field count, and confidence.
- Green `VERIFIED`, amber `NEEDS_REVIEW`, red `FAILED`, and neutral `PROCESSING` states.
- Pull-to-refresh via the toolbar action; failed documents show the backend error.
- Tapping a reviewable document opens the review screen.

### Review

- Preprocessed page preview loaded from the backend (`/files/...`) with Coil.
- Document-type chips show the detected type and its confidence. When the AI is
  unsure, the reviewer picks the correct type; the backend swaps in that type's
  fields (`PATCH /documents/{id}/type`) and keeps values already typed.
- Scrollable `OutlinedTextField` for every extracted field.
- Fields below the backend confidence threshold (default `0.85`) or with validation
  issues are highlighted in amber.
- Validation errors and warnings are shown as alerts.
- **Approve & Verify** submits every field with human confidence `1.0`. The backend
  re-runs validation; if any rule fails, the document remains `NEEDS_REVIEW` and the
  remaining alerts are shown.

### Search

- Type any related word to find a processed document without opening the
  spreadsheet: a vendor or customer name, an item, an invoice number, an amount
  (`1960`), a date or month (`december 2026`), or a word with a related meaning
  (`medicine` finds a pharmacy bill).
- Results update as you type (350 ms debounce) and show vendor, date, total and
  why the document matched, with query words highlighted. Meaning-only matches
  are listed separately under **Related documents**.
- Tap a result to open the full document and its fields; recent searches and
  example queries are offered as chips.

### Analytics & Export

- KPI cards: total documents, auto-verified rate (no human involved),
  human-verified count, AI field accuracy on reviewed documents, the extraction
  engine in use (LayoutLMv3 / rules), average machine confidence, latency, and
  manual time saved (credited only for values the AI got right).
- One-tap Excel (`.xlsx`) and CSV downloads through OkHttp.
- Files are written to `cacheDir/exports` and opened in an installed viewer through
  `FileProvider` (`${applicationId}.fileprovider`) and `Intent.ACTION_VIEW`.

### Settings

- In-app dialog for the backend base URL, including reset to the emulator default.
- Invalid URLs are rejected with inline guidance.
- The same normalized URL is used for Retrofit, exports, and preview resolution.

## Project structure

```text
android-app/app/src/main/java/com/team6/idp/
├── IdpApplication.kt          # Application entry point
├── MainActivity.kt            # Compose host activity
├── di/AppContainer.kt         # Manual dependency injection
├── data/
│   ├── download/              # OkHttp export downloader
│   ├── mapper/                # Defensive DTO → domain mapping
│   ├── remote/                # Retrofit API, DTOs, network, progress body
│   ├── repository/            # DocumentRepository implementation
│   └── settings/              # SharedPreferences-backed settings
├── domain/
│   ├── model/                 # Documents, validation, metrics, URL rules
│   ├── repository/            # Repository contracts
│   └── usecase/               # Upload/list/detail/review/metrics/export
├── presentation/
│   ├── analytics/             # KPI + export screen/viewmodel
│   ├── common/                # Shared Compose components/formatters
│   ├── navigation/            # NavHost, bottom navigation, settings state
│   ├── queue/                 # Queue screen/viewmodel
│   ├── review/                # Review screen/viewmodel
│   ├── settings/              # Settings dialog/viewmodel
│   └── upload/                # Camera, picker, progress, viewmodel
└── ui/theme/                  # Material 3 color scheme and typography
```

Data flow: Compose screen → ViewModel → use case → repository interface →
`DocumentRepositoryImpl` → Retrofit/OkHttp → FastAPI. DTO fields are nullable and mapped
defensively, so backend additions do not crash older clients.

## API endpoints used

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/documents/process` | Multipart batch OCR/extraction |
| `GET` | `/documents` | Paginated queue listing |
| `GET` | `/documents/{id}` | Full document, fields, validation |
| `PATCH` | `/documents/{id}/review` | Human corrections and approval |
| `PATCH` | `/documents/{id}/type` | Correct/confirm the document type |
| `GET` | `/search?q=` | Context search across processed documents |
| `GET` | `/export/excel` | Consolidated XLSX report |
| `GET` | `/export/csv` | Consolidated CSV report |
| `GET` | `/metrics` | KPI metrics |

Preview and original files are served from the server root (`/files/...`); the app
resolves those paths against the server origin, not the `/api/v1/` prefix.

## Document types and statuses

| Backend value | UI label |
| --- | --- |
| `INVOICE` | `INVOICE` |
| `RECEIPT` | `RECEIPT` |
| `APPLICATION_FORM` | `FORM` |
| `IDENTITY_DOC` | `ID` |

`PROCESSING`, `VERIFIED`, `NEEDS_REVIEW`, and `FAILED` are rendered with distinct
status chips.

## Troubleshooting

- **"Could not connect" / "Host not found"** — confirm `uvicorn` is running with
  `--host 0.0.0.0`, the phone is on the same Wi-Fi, and the URL uses the laptop's LAN
  address rather than `localhost`.
- **HTTP 404 on every request** — the URL is missing `/api/v1/`; reset it in Settings.
- **Preview images do not load** — the device must be able to reach the backend host;
  preview URLs are resolved to `http://<host>:8000/files/...`.
- **No app opens a downloaded XLSX** — install a spreadsheet viewer, or use the CSV
  export.
- **Camera preview is black** — grant camera permission in system settings; file upload
  still works without the camera.

## Verification

The project was compiled and linted in this repository:

```text
./gradlew :app:assembleDebug   → BUILD SUCCESSFUL
./gradlew :app:lintDebug       → 0 errors
```

The debug APK is generated at `app/build/outputs/apk/debug/app-debug.apk`.
