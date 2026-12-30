# Doctor Finder Texas — V5

Doctor Finder is a searchable Texas healthcare-provider directory with source-labelled listings, account-based saved practices, user feedback, and scheduled public-source imports. The interface is intentionally a straightforward directory—not an AI chatbot.

> **Important coverage and launch note:** V5 is a working application project, not a promise that every clinic in Texas is already listed. The checked-in directory JSON starts empty. The first bulk import must be run after Supabase is configured. No single public registry represents every Texas clinic. CMS NPPES contains provider and organization NPI records; it is not a clinic census and an NPI is not proof of Texas licensure, credentialing, current operation, insurance participation, or appointment availability. Texas HHSC, HRSA, and DSHS sources expand coverage but still represent specific facility/program categories.

## V5 features

### Website

- Searchable directory with server-side pagination, city/category facets, and filters.
- Clinic details with NPI/source status clearly distinguished from license status.
- Saved clinics for visitors (browser storage) and account holders (Supabase).
- Clinic compare view.
- No provider-rating sort or rating filter is shown because the configured public registries do not supply a consistent, current clinic rating field. This avoids displaying unsupported ratings.
- Responsive layout and dark mode.
- Feedback invitation and accessible rating dialog. Feedback is local for anonymous visitors and stored centrally in Supabase for signed-in users. This is product feedback, not public provider reviews or star ratings.
- Account registration, email confirmation, sign-in, sign-out, and saved-clinic synchronization.
- Search uses a database RPC; insurance and appointment enrichment is fetched only for the visible page.
- Exact payer plus plan matching. A related or similarly named plan is not treated as a match.

### Backend and data workflows

- Supabase/PostgreSQL schema with row-level security (RLS), user-owned saved clinics, feedback, source sync logs, clinic records, insurance evidence, and appointment-link evidence.
- Monthly CMS NPPES snapshot import and weekly CMS change/deactivation import, including the separate Practice Location Reference File. Non-primary Texas offices are imported as distinct listings tied to the same NPI and clearly labelled as additional offices.
- Selected Texas HHSC facility-directory imports, HRSA health-center location import, and Texas DSHS local-health-department directory import. General and special hospitals use one combined HHSC workbook import to prevent duplicate listings. HHSC nursing-facility closure workbooks are deliberately excluded from the active-directory importer until a separate closure-status mapping is implemented; they are never ingested as active facilities.
- Import safeguards reject a suspiciously small monthly Texas NPPES snapshot (fewer than 1,000 primary locations) before stale-record reconciliation, and missing/changed reference files are not treated as an empty replacement snapshot.
- Importer safeguards: a missing source record is flagged for review rather than automatically declared closed; failed/unreadable source refreshes fail the workflow; known CMS deactivations are recorded; source provenance is stored.
- Separate manual import for source-backed, reviewed insurance-plan and appointment-link CSVs.
- GitHub Actions workflows for testing, GitHub Pages deployment, scheduled directory refresh, and reviewed-data import.

### Not provided without external arrangements or data

- **Not every Texas clinic:** public data is incomplete and source categories differ. The first import and subsequent reconciliation are required; coverage must be reviewed.
- **No live insurance eligibility check:** the application only displays plan/network evidence deliberately entered from a trustworthy source in the reviewed CSV workflow. It does not connect to payer member systems, verify an individual's benefits, or guarantee payment/coverage.
- **No live appointment inventory or booking engine:** V5 can link to a clinic's external booking page when a recent, source-backed link has been imported. It does not fetch real appointment slots, create appointments, or reserve visits.
- **No provider star-rating/review aggregation:** feedback is about the Doctor Finder application, not a public clinic rating feature.
- **No admin dashboard:** database maintenance and reviewed CSV import are controlled through GitHub Actions and Supabase tools.
- **No live production environment has been configured by this package:** you must create your Supabase project, configure GitHub secrets, and enable Pages.

## Run locally first

For a quick local preview, use the included [RUN-LOCALLY.md](RUN-LOCALLY.md). Windows users can run `scripts/start-local.ps1`; macOS/Linux users can run `scripts/start-local.sh`. Both start a local-only Python web server at `http://127.0.0.1:8000/`. The interface can be previewed before Supabase is configured, but the checked-in directory feed is intentionally empty and account/cloud features remain unavailable until the backend setup is complete.

## Architecture

- Static frontend: HTML, CSS, and vanilla JavaScript in `index.html` and `assets/`.
- Hosted static deployment: GitHub Pages (`.github/workflows/deploy.yml`).
- Backend: Supabase Auth and PostgreSQL/PostgREST RPCs.
- Schema: `database/migrations/001_initial_schema.sql`.
- Public-source importer: `scripts/import_directory.py`.
- Reviewed insurance/booking feed importer: `scripts/import_verified_feeds.py`.
- Release validation and public-site build: `scripts/validate_release.py`, `scripts/build_site.py`.

## 1. Create the Supabase project

1. Create a Supabase project at <https://supabase.com/>.
2. Open **SQL Editor** in the project dashboard.
3. Run the complete SQL in `database/migrations/001_initial_schema.sql`.
4. In **Authentication → URL Configuration**, set **Site URL** to the final GitHub Pages URL, including the repository path, for example:

   `https://YOUR-USERNAME.github.io/YOUR-REPOSITORY/`

5. Add that same URL to the allowed redirect URLs. The application sends the email-confirmation redirect to the website's base path. If you later use a custom domain, update both the Supabase Site URL and allowed redirect list.
6. In **Authentication → Providers → Email**, decide whether email confirmations are required (recommended for a public application). Test that confirmation emails arrive and return to the correct Pages URL. Configure a production SMTP provider in Supabase if the built-in email service's limits are not sufficient.

### Configure the browser key

Open `assets/config.js` and replace the blank values:

```javascript
window.DOCTOR_FINDER_CONFIG = Object.freeze({
  supabaseUrl: 'https://YOUR-PROJECT-REF.supabase.co',
  supabasePublishableKey: 'YOUR_SUPABASE_PUBLISHABLE_KEY',
  directoryFeedPath: './data/texas-clinics.json'
});
```

The publishable key (`sb_publishable_...`) is intended for browser use when RLS is correctly configured. **Never put a Supabase secret key (`sb_secret_...`), legacy service-role key, database password, SMTP password, or other private credential in `assets/config.js` or any frontend file.** Supabase publishable keys rely on RLS to protect data; secret keys bypass RLS and must remain server-side/in Actions secrets. Supabase is deprecating the legacy `anon` and `service_role` keys in early 2027, so use the new publishable/secret key pair for a new project. <https://supabase.com/docs/guides/getting-started/api-keys>

## 2. Put the project in GitHub

1. Download and unzip the V5 project ZIP.
2. Sign in to GitHub and create a new repository, for example `doctor-finder-texas`.
3. Choose a **public** repository if you use GitHub Free. GitHub Pages supports private repositories only on eligible paid plans, and the published Pages site is public on the internet even when its source repository is private. Never put private credentials or personal data in the repository. <https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site>
4. Upload the **contents** of the unzipped project to the repository root. Do not upload only the ZIP file and do not put the project files inside an extra nested `Doctor-Finder-V5/Doctor-Finder-V5/` folder.
5. Ensure the default branch is named `main`.
6. In **Settings → Secrets and variables → Actions → New repository secret**, add:
   - `SUPABASE_URL` — your project URL, e.g. `https://YOUR-PROJECT-REF.supabase.co`.
   - `SUPABASE_SECRET_KEY` — the new Supabase secret key (`sb_secret_...`). It is used only by backend importer workflows. Never share it or put it in the repository. The importer sends this key only through the `apikey` header.
   - `SUPABASE_SERVICE_ROLE_KEY` — optional legacy fallback only if you still use an older JWT-style service-role key. Do not use it for a new setup; Supabase is deprecating the legacy `anon` and `service_role` keys in early 2027.
7. In **Settings → Pages**, select **GitHub Actions** as the build and deployment source.
8. Open **Actions**. The `Test and deploy Doctor Finder` workflow runs on pushes to `main`; it runs the checks, builds the public `dist/` website, and deploys it to Pages.

The published address will normally be:

`https://YOUR-USERNAME.github.io/YOUR-REPOSITORY/`

## 3. Run the initial directory import

The `data/texas-clinics.json` placeholder is intentionally empty. After the Supabase migration and the `SUPABASE_URL` and `SUPABASE_SECRET_KEY` repository secrets are in place:

1. Open **Actions** in GitHub.
2. Select **Reconcile monthly Texas provider directory**.
3. Choose **Run workflow** on the `main` branch.
4. Monitor the job log through completion. This initial job downloads and processes the CMS monthly bulk dataset and refreshes supported Texas facility sources. The CMS archive is large (over 1 GB compressed at the December 2026 release), so the initial run can take a while and may encounter runner storage/time limits. A failed run must be investigated; do not treat a failed or partial import as a complete directory.
5. After the initial monthly snapshot succeeds, run **Refresh weekly Texas directory updates** once, or let its Monday schedule run. The monthly reconciliation is scheduled for the 16th of each month.

The importer updates Supabase directly; the public site reads from Supabase at runtime, so a directory refresh does not require rebuilding the static Pages files.

### How statuses should be interpreted

- NPI present means the provider or organization is listed in NPPES; it does **not** prove a state license or a currently operating physical clinic. Secondary NPPES address records are separate additional-office listings, not separate license confirmations. HHSC closure workbooks are not treated as active facility listings; explicit closure imports require a dedicated status-aware process.
- HHSC/DSHS/HRSA source entries are labelled by their source and import scope; they do not imply that all Texas regulatory or provider data has been checked.
- Absence from a later snapshot or a temporary source failure is not enough to claim that a clinic has closed. The workflow preserves a review state unless a source provides an explicit deactivation/closed indication supported by the imported source.
- Check each source's licensing, update schedule, coverage, and terms before relying on it.

## 4. Import verified insurance-plan and appointment links

These data are not inferred by AI and are not generated from a payer brand alone. They must be reviewed against the actual clinic and exact plan.

1. Copy `examples/insurance_networks_template.csv` to `admin-data/insurance_networks.csv` when you have source evidence.
2. Copy `examples/appointment_links_template.csv` to `admin-data/appointment_links.csv` when you have a current official booking link.
3. Fill the exact column names in the templates. Include the clinic's database `clinic_id`, exact payer/plan, status, ISO timestamp (`verified_at`), and an HTTPS source URL. For booking, use the official scheduling URL and a source URL showing where it was confirmed.
4. Commit the reviewed CSV files to the repository. Do not include patient data, member IDs, diagnoses, appointment notes, or other protected/sensitive health information.
5. Open **Actions → Import reviewed insurance and appointment links → Run workflow**.
6. Review the job output. Rows without usable IDs, recent verification dates, acceptable statuses, or HTTPS evidence are rejected.

The app only displays evidence that is still within the recency window enforced by the frontend/backend. A listed plan match is not a guarantee of an individual's benefits; users should confirm with the insurer and clinic before receiving care. A booking link is only a link to the clinic's external scheduling service—not a live slot guarantee.

## 5. Run locally

Requires Python 3.10+ and Node.js for JavaScript syntax checking. Use a local web server because the app loads relative assets and data.

```bash
python -m http.server 8000
```

Open `http://localhost:8000`. Until Supabase is configured, account/cloud features remain unavailable; local directory UX and browser-saved clinics can still be inspected.

## 6. Run all tests before release

```bash
python -m pip install -r requirements-dev.txt -r scripts/requirements.txt
python -m playwright install chromium
node --check assets/app.js
python -m compileall -q scripts tests
python tests/test_app.py
python tests/test_v5_integration.py
python tests/test_import_directory.py
python scripts/validate_release.py
python scripts/build_site.py
```

The browser suites use a synthetic feed and a mocked Supabase API. They validate user interactions and integration contracts without using real patient data or production credentials. Importer tests use fixtures, not the full CMS download. The release validator checks the file structure, CSP, SQL/RLS requirements, and credentials separation. These tests are not a substitute for a first live Supabase migration, a successful real CMS import, checking Supabase email confirmation, reviewing source coverage, or monitoring the deployed GitHub Actions workflows.

## 7. Security and operating checklist

- Keep `SUPABASE_SECRET_KEY` only in GitHub Actions secrets. If you use the temporary legacy `SUPABASE_SERVICE_ROLE_KEY` fallback, keep that private too. Rotate any private key immediately if it is ever committed or shared.
- Keep RLS enabled. Never grant anonymous users write access to all clinics, insurance evidence, appointment evidence, or sync logs.
- Use HTTPS only for source and booking URLs.
- Do not collect patient health information in app feedback. Feedback is for website usability, not medical advice.
- Restrict GitHub repository write access to trusted maintainers. Protect `main` and require tests to pass before merging if others contribute.
- Review importer logs and unexpected source-volume changes after each run. A successful script status does not prove every possible Texas clinic was found.
- Keep a process for users/clinics to report incorrect or outdated directory information.
- Review applicable privacy, accessibility, consumer-protection, and healthcare requirements before public launch. Obtain appropriate professional advice for legal/compliance decisions.
- Configure hosting-level security headers where possible. The HTML includes a restrictive CSP, but GitHub Pages does not provide arbitrary server configuration in the same way as a custom web server.

## Public source references

- CMS NPPES bulk downloads and update files: <https://download.cms.gov/nppes/NPI_Files.html>
- CMS NPI Registry: <https://npiregistry.cms.hhs.gov/>
- Texas HHSC facility regulation: <https://www.hhs.texas.gov/providers/health-care-facilities-regulation>
- Texas DSHS services near you / local health departments: <https://www.dshs.texas.gov/services-near-you>
- HRSA Find a Health Center: <https://findahealthcenter.hrsa.gov/>
- Supabase API keys and RLS guidance: <https://supabase.com/docs/guides/getting-started/api-keys>
- Supabase Auth URL configuration: <https://supabase.com/docs/guides/auth/redirect-urls>
- GitHub Pages custom workflows: <https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages>
