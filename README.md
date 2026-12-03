# Gmail Bulk Attachment Downloader

A local web app that connects to your Gmail (read-only), scans your **Inbox** for attachments, lets you pick file types
and a search term, and downloads everything into **one folder per sender**, skipping duplicates by SHA-256, with live
progress, pause/resume/cancel, history and CSV export. Nothing leaves your computer.

## Honest status
- Automated tests (40, mocked Gmail API) pass; the server, token guard, SSE and static assets were smoke-tested on Linux.
- **Not tested:** a real Google sign-in, real Gmail downloads, the Windows `.bat` scripts, the native folder dialog, and the UI in a
  real browser (JS only syntax-checked). Do the manual test in section 7 with a test account before trusting it with your mail.

## Design decisions (deviations from the brief)
- **Frontend is plain HTML/CSS/JS served by FastAPI** instead of React/Vite/Tailwind. No Node.js or build step is needed, which makes
  `start.bat` simpler and more reliable. Lucide-style icons are inlined. If you prefer React, the REST API is stable and can be reused.
- **Live progress uses Server-Sent Events** (`/api/events`).
- **Tokens** are stored in `data/token.json` (outside source control, file mode 600 where supported). On Windows this relies on your
  user profile permissions; it is not encrypted at rest.

## 1. Requirements
Windows 10/11, **Python 3.11+** (tick "Add to PATH"), a Google account, a web browser. Node.js is **not** needed.

## 2. Google Cloud setup (once)
1. Open https://console.cloud.google.com/ and sign in.
2. Create a project (e.g. "Gmail Attachment Downloader").
3. **APIs & Services → Library →** search "Gmail API" → **Enable**.
4. **APIs & Services → OAuth consent screen** (Google Auth Platform): choose **External**, fill app name and your email, then add the scope
   `https://www.googleapis.com/auth/gmail.readonly`.
5. Under **Audience / Test users**, add your own Gmail address (required while the app is in *Testing*).
6. **Credentials → Create credentials → OAuth client ID → Application type: Desktop app.**
7. Download the JSON and save it as **`backend\credentials.json`**.
8. Run `start.bat`, open **Connect Gmail**, click **Connect Gmail Account**, sign in on Google's page and allow read-only access.

**Testing-mode limits:** only listed test users can sign in; Google shows an "unverified app" warning (Advanced → continue); and
**refresh tokens expire after 7 days**, so you must click Connect again weekly. Publishing the app to "In production" removes the 7-day expiry,
but because `gmail.readonly` is a restricted scope Google may demand verification for public use - unnecessary for personal use.
Never share `credentials.json` or `data\token.json`.

## 3. Run
Double-click **`start.bat`** (first run creates the virtualenv and installs packages). The browser opens `http://127.0.0.1:8000`.
Stop with Ctrl+C in the window or **`stop.bat`**.

## 4. Using it
1. **Connect Gmail.**
2. **Scan & Search:** optionally enter a term (subject / sender / anywhere), press **Scan Inbox**. Review the summary and matching emails.
3. **Download:** tick file types (or add custom extensions), choose the folder (**Choose Download Folder** or type a path), check the preview,
   then **Start Download**. Use **Pause / Resume / Cancel**. Files land in `<folder>\<sender email>\<original filename>`.
4. **History:** search/filter, retry failed items, export CSV. **Settings:** concurrency, inline images, duplicates, theme, recovery.

Behaviour notes: same name + different content → `name (1).ext`; same content → skipped and logged; inline signature images are excluded by
default; Inbox only; files are never overwritten; the app only calls Gmail list/get endpoints.

## 5. Project layout
```
backend/app/  main.py (guard, static) · run.py · config.py · database.py · errors.py · state.py
  models/ (7 tables) · api/routes.py · utils/{files,retry}.py
  services/ oauth · gmail · email_scanner · attachment · duplicate · download_manager · history · settings
  tests/   (mocked Gmail: fakes.py)
frontend/ index.html · static/{app.js,styles.css}
data/ (db, token, log - git-ignored) · downloads/ · setup.bat · start.bat · stop.bat
```

## 6. Automated tests
`cd backend && .venv\Scripts\python -m pytest -q` - covers OAuth error handling, pagination, search queries, attachment parsing, extension
filters, sanitising/path traversal, sender folders, SHA-256 duplicates, same-name-different-content, failures/retry, pause/resume, restart
recovery, history, CSV (with formula-injection guard) and the API token guard.

## 7. Manual end-to-end test (use a throw-away Gmail account)
1. Email yourself 6 messages from a second account: 2 PDFs, 1 DOCX, 1 PNG, the *same* PDF again in a second email, and two different files named `a.pdf`.
2. Connect → Scan: expect those counts. Search "invoice" etc. to check filtering.
3. Select only PDF+DOCX → Start. Expect: sender folder, no PNG, one duplicate skipped, `a.pdf` and `a (1).pdf`.
4. Start again with a large mailbox, press Pause mid-way, close the app, restart, Resume: no file repeats.
5. Make a folder read-only → expect clear "Permission denied" failures; fix and use Retry.
6. Disconnect → token file deleted; Google account → Security → Third-party access no longer lists the app.

## 8. Troubleshooting
- **"credentials file not found"** → save the OAuth JSON as `backend\credentials.json`.
- **"Access blocked / app not verified / 403 access_denied"** → add your address as a Test user.
- **Works for a week then asks to reconnect** → Testing-mode refresh-token expiry; reconnect.
- **redirect_uri_mismatch** → the client must be type *Desktop app*; port 8000 must be free (or set `GAD_PORT` and use the same in `.env`).
- **Port in use** → `stop.bat`, or change `GAD_PORT`.
- **Folder dialog does nothing** → type the path manually (needs Python's tkinter, included in the python.org installer).
- **Logs:** `data\app.log` (no tokens are logged).

## 9. Known limitations
- Content check is a magic-byte sanity check, **not** antivirus. Do not open attachments you do not trust.
- Gmail's `has:attachment` also matches inline images; they are stored but excluded by default.
- Scanning reads each message in full format (Gmail has no attachment-only listing), but bodies are not stored.
- A single download session runs at a time. Windows path length is capped (~245 chars) and long names are truncated.
