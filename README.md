# DABAN POLICE AI — Improved College Demonstration Prototype

This is the improved version of the original DABAN POLICE AI project. The original interface, branding, vehicle-registration workflow, QR labels, scanner, inspection workflow, three language choices, account roles, history, and audit log are retained.

## Requirements
- Windows 10/11, macOS, or Linux
- Python 3.10 or newer
- Chrome or Microsoft Edge recommended
- Internet connection for the first installation (to install Python packages)
- Camera access requires `localhost` or HTTPS

## Windows — easiest method
1. Extract the ZIP file.
2. Open the `DABAN_POLICE_AI` folder.
3. Double-click `START_DABAN.bat`.
4. Wait until the terminal says the server is running.
5. Open `http://127.0.0.1:8000` in Chrome or Edge.
6. Keep the black terminal window open while using the system. Close it to stop the server.

The first run creates a Python virtual environment and installs the required packages. Later runs reuse the environment.

## Windows — manual method
Open PowerShell inside the `DABAN_POLICE_AI` folder and run:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Then visit `http://127.0.0.1:8000`.

If PowerShell blocks activation, run this once in that PowerShell window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## macOS / Linux
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Then visit `http://127.0.0.1:8000`.

## Demo accounts
- Administrator: `admin` / `DabanDemo2026!`
- Police officer: `officer` / `OfficerDemo2026!`

These credentials are for classroom demonstration only. Create your own accounts and change/remove demo credentials before any real deployment. Do not use real personal data in this prototype.

## Recommended demonstration sequence
1. Sign in as the administrator.
2. Open Vehicle Registry and add a fictional vehicle.
3. Add optional vehicle photographs and identity-document samples.
4. Save the record; the application creates its QR label.
5. Download the QR as PNG or PDF and test it with a phone.
6. Sign out and sign in as the officer.
7. Open QR Scanner and scan the QR using a supported browser.
8. Open AI Inspection and enter a fictional observed plate for the demonstration comparison.
9. Open Inspection History.
10. Sign in as administrator to review the dashboard, accounts, and audit log.

## What was repaired and improved
- Fixed vehicle registration failing due to the incorrect `vehicle_id` variable.
- Fixed encrypted document saving to use the actual newly created vehicle ID.
- Ensured the identity-number fields entered during registration are saved.
- Added duplicate/blank registration-plate validation.
- Protected vehicle photographs behind an authenticated endpoint instead of exposing the uploads folder as a public static directory.
- Kept identity-document downloads restricted to administrators.
- Restricted officer vehicle lookup responses to a safe field allowlist.
- Restricted inspection responses to a safe vehicle summary rather than returning the full private database record.
- Added administrator account enable/disable controls and prevented disabling the signed-in administrator or the last active administrator.
- Generated a unique local secret key automatically on first launch if `DABAN_SECRET` is not configured.
- Added a database migration for older photo URL paths.
- Updated the service-worker cache version.

## Important files created while running
The application creates these items in the project folder:
- `daban_police.db` — SQLite database containing accounts, vehicles, and inspection records.
- `.daban_secret` — unique secret used to sign sessions, QR codes, and encrypt uploaded identity documents.
- `uploads/` — uploaded vehicle photos and encrypted identity-document files.
- `.venv/` — Python virtual environment.

**Keep `daban_police.db`, `.daban_secret`, and `uploads/` together.** Back up all three. If `.daban_secret` is lost or changed, existing encrypted documents cannot be decrypted and existing QR signatures may no longer validate. Do not upload the secret file or database to public websites.

## QR and camera notes
- QR codes contain a random record token and an HMAC signature, not the owner's identity documents.
- Test each printed QR label before using it.
- Camera access is normally available on the same computer at `localhost`. Access from a phone on the local network requires HTTPS configured on the host.
- The QR scanner uses the browser's built-in `BarcodeDetector` API. If a browser does not support it, use a current Chrome/Edge browser that supports QR detection.

## AI and integration limitations
The AI Inspection screen is a clearly labelled demonstration workflow. It shows a camera preview and compares the plate entered by the operator with the local demo database. It does **not** perform automatic number-plate recognition (ANPR), vehicle make/model recognition, or AI color recognition. No official police, traffic, government, passport, or national-ID database is connected. GPS is not automatically collected.

## Security and deployment
This remains a college prototype, not a certified or production-ready law-enforcement system. Use fictional test records only. Before any real deployment, a qualified security review is required, along with HTTPS, strong unique administrator credentials, protected backups, access policies, audit review, retention rules, and a production deployment configuration.

To use HTTPS behind a trusted reverse proxy, set `DABAN_HTTPS_ONLY=1` and configure the proxy to terminate HTTPS. If you supply your own `DABAN_SECRET`, it must be at least 32 characters long and must remain stable across restarts and backups.

## Troubleshooting
- If `py` is not recognized, install Python 3 and enable “Add Python to PATH”.
- If port 8000 is busy, run `uvicorn app:app --port 8001` and open `http://127.0.0.1:8001`.
- If the camera cannot start, allow camera permission and use HTTPS or localhost.
- If a package installation fails, update pip with `py -m pip install --upgrade pip` and run `pip install -r requirements.txt` again.
- Do not delete `.daban_secret` if you need to keep access to existing encrypted documents and QR labels.

## Online deployment (Railway)

This package includes a Dockerfile for Railway. The app is configured to store its SQLite database, encrypted documents, vehicle photos, and secret key in `/data`, which must be a persistent Railway Volume. Keep a single running replica because this prototype uses SQLite.

1. Create a private GitHub repository and upload the contents of this `DABAN_POLICE_AI` folder to its root. Do not upload `daban_police.db`, `.daban_secret`, `uploads/`, or real identity documents.
2. In Railway, create a project and deploy the GitHub repository. Railway detects the included `Dockerfile`.
3. Open the service's **Settings → Volumes**, add a volume, and set its mount path to `/data`.
4. In **Variables**, set:
   - `DABAN_SECRET` = a long random secret (at least 32 characters; keep it private and never change it after launch).
   - `DABAN_ADMIN_USERNAME` = your chosen administrator username (at least 4 characters).
   - `DABAN_ADMIN_PASSWORD` = a unique password of at least 14 characters.
   - `DABAN_DATA_DIR` = `/data` (already set by the Dockerfile; leave it as-is).
5. In **Settings → Networking**, generate a public domain. Railway provides HTTPS.
6. Deploy and open the generated `https://...` address. Sign in using the administrator credentials you set above.
7. Keep one replica. Back up the database, `.daban_secret`, and `uploads/` together from the persistent volume.

Railway's service and persistent-volume features may require a paid plan or usage billing; check its current pricing before deploying. Official guides: https://docs.railway.com/services, https://docs.railway.com/volumes, https://docs.railway.com/builds/dockerfiles.

**Important:** This is still a college demonstration prototype, not an approved police production system. Do not upload real citizens' identity documents or sensitive vehicle records. A public URL is accessible from anywhere, so deployment should be limited to fictional demo data until a qualified security and legal review is completed. Do not share the administrator password or `DABAN_SECRET`.

## Officer permission profiles (updated)
Administrators can open **Accounts → Permissions** for each officer and control QR scanning, basic vehicle details, owner name, vehicle photos, identity-document availability, inspections, own inspection history, and all-officer inspection history. These permissions are enforced by the API, not only hidden in the interface. Identity-document downloads remain administrator-only in this prototype even if document visibility is enabled; the officer permission only controls whether document availability metadata is shown.

## QR appearance note
The QR image now uses circular dot modules and a round gold badge treatment with the DABAN emblem. The underlying QR encoding grid and finder patterns remain standard and square because ordinary QR scanners require that geometry for reliable decoding. The design must be tested on printed labels and multiple phone cameras before field use; do not crop the QR into a perfect circle, because that can make it unscannable.

## Language note
The interface includes Sorani Kurdish, Arabic and English language support, with expanded translations for common navigation and workflow labels. Review every screen in all three languages before real deployment; any remaining untranslated or context-sensitive wording should be corrected in a language QA pass.
