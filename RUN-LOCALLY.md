# Run Doctor Finder locally

This is a static website. You do not need Node.js or a package manager to preview the interface. Python 3 is enough to serve the files safely over localhost.

## Windows

1. Extract the project ZIP.
2. Open the extracted `Doctor-Finder-V5` folder.
3. Right-click `scripts/start-local.ps1` and choose **Run with PowerShell**, or open PowerShell in the project folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
   ```

4. Open <http://127.0.0.1:8000/> in your browser.
5. Keep the PowerShell window open. Press `Ctrl+C` to stop the server.

## macOS or Linux

1. Extract the project ZIP and open a terminal in the project folder.
2. Run:

   ```bash
   chmod +x scripts/start-local.sh
   ./scripts/start-local.sh
   ```

3. Open <http://127.0.0.1:8000/> in your browser.
4. Keep the terminal open. Press `Ctrl+C` to stop the server.

## What works before Supabase is configured?

The interface, filters, saved-list browser storage, comparison dialog, theme, feedback dialog, and local self-test can be previewed. The checked-in Texas clinic feed is intentionally empty; the site must not invent sample clinics. Account registration, cloud saves, centralized feedback, server-side search, insurance evidence, and booking links require the Supabase project, database migration, and imported records described in `README.md`.

## Before publishing

- Configure `assets/config.js` with the Supabase project URL and browser publishable key only.
- Apply `database/migrations/001_initial_schema.sql` in the Supabase SQL Editor.
- Add importer secrets to GitHub Actions as described in `GITHUB-SETUP.md`.
- Run the initial monthly CMS import and review the source coverage before inviting users.

Never put a Supabase secret/service-role key, database password, or private patient information in this project or the browser configuration.
