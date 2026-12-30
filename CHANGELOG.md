# Doctor Finder Texas V5 — Production foundation

## V5 implementation

- Reworked the project as a static, same-origin frontend with Supabase Auth/Postgres backend configuration.
- Added account registration, email-confirmation redirect handling, sign-in/sign-out, authenticated saved-clinic synchronization, and centralized signed-in app feedback.
- Kept anonymous saved clinics and feedback local to the browser; feedback is clearly described as product feedback, not provider reviews.
- Added server-side paginated search and city/category facets; reduced clinic insurance and appointment evidence reads to the visible page only.
- Enforced exact payer and exact plan matching so nearby plan names cannot inherit network status.
- Added evidence-backed appointment links from reviewed CSV imports; no live slot availability is claimed.
- Added Supabase SQL migration with RLS, least-privilege public read policies, user-owned data policies, search/enrichment RPCs, and service-role-only import reconciliation functions.
- Added CMS monthly NPPES provider/org import, weekly CMS update/deactivation handling, selected Texas HHSC facility imports, HRSA FQHC/Look-Alike location import, and DSHS local public health directory import.
- Missing snapshot records are flagged for review, not automatically labelled closed. A failed or unreadable source fails the workflow instead of reporting success.
- Added a separate manual import workflow for reviewed insurance-plan and appointment-link evidence.
- Added GitHub Actions test/deploy, weekly directory refresh, monthly reconciliation, and reviewed-data import workflows.
- Added static release validator and Pages build that publishes only the public website files.
- Updated sign-up confirmation redirect to use the site's base URL, preserving GitHub Pages repository paths.
- Added automatic refresh of expired Supabase sessions before protected database operations.
- Updated importers to prefer Supabase `sb_secret_` server keys in the `apikey` header, while preserving temporary compatibility with legacy JWT service-role keys. The browser accepts only a publishable key and blocks secret/service-role keys.
- Removed provider rating filter/sort controls that have no source-backed database field; exact plan comparison is enforced client-side.

## Verification performed for this release

- Latest audited frontend Chromium suite: 30/30 checks passed; zero browser errors.
- Latest signed-in and integration user flows: 20/20 checks passed; zero browser errors. Includes email-confirmation redirect under a GitHub Pages repository path and refresh of an expired access token.
- Latest importer fixture suite: 27/27 checks passed, including secondary-office import, NPI deactivation propagation, HHSC closure-workbook exclusion, and newest-weekly-file selection.
- Latest static release validation: 71/71 checks passed.
- GitHub Actions YAML: 4/4 workflow files parsed; GitHub Pages build produced seven public runtime files.
- GitHub Pages build: seven public runtime files emitted; migration, importer scripts, tests, and admin CSVs are not copied into the public website artifact.

## Explicit limitations

- The initial Supabase directory must be imported by the maintainer after configuring credentials; the checked-in JSON is empty by design.
- No single public source lists every Texas clinic. The data sources cover known registry and selected licensed/community facility categories, not every facility/provider or every service point.
- NPPES registration is not state licensure or proof a clinic is open.
- Insurance plan data is manually reviewed and imported; no real-time payer eligibility integration exists.
- Appointment entries are outbound links; no real-time calendar slot or booking API integration exists.
- A production Supabase project, credentials, live email confirmations, real source import, and GitHub Pages deployment have not been exercised in this environment.

## Post-V5 audit hardening

- Added CMS NPPES Practice Location Reference File parsing so secondary Texas offices appear as separate address listings tied to the provider NPI. Added strict reference-file lookup, primary-address deduplication, and deactivation propagation.
- Added a monthly full-snapshot size guard: fewer than 1,000 primary Texas NPI records is logged as partial and cannot trigger stale-record reconciliation.
- Consolidated the HHSC General Hospitals and Special Hospitals sources into one combined workbook import after confirming both pages link to the same spreadsheet.
- Added UI labelling for secondary practice locations as “Additional office” and explained that this address is not a separate license confirmation.
- Expanded importer and browser regression tests for secondary-office joins, duplicate prevention, missing reference files, truncation protection, and duplicate HHSC source protection.
- Added statewide payer facets to the insurance filter and kept payer evidence limited to current, source-backed records for active Texas listings.

- Excluded HHSC nursing-facility closure workbooks from the active-directory import path; closure records are not misrepresented as active facilities. Added a regression test and release check.
- Propagated NPI deactivation state to every additional office for that NPI so secondary-office status cannot remain misleadingly active.
- CMS weekly refresh now chooses the archive with the latest date range rather than assuming the download page's link order is chronological.


## December 30, 2026 — Run-ready package improvements

- Added `RUN-LOCALLY.md` with Windows, macOS, and Linux instructions for previewing the site without installing Node.js or a package manager.
- Added `scripts/start-local.ps1` and `scripts/start-local.sh` to launch a localhost-only Python static server.
- Updated the main README with a local-preview quick start and a clear explanation of what works before Supabase is configured.
- Expanded release validation to require the local-run documentation and launch scripts.
- Re-ran the frontend browser suite (30/30), signed-in mocked-backend user flows (20/20), importer fixtures (27/27), release validation (74/74), four workflow YAML parses, JavaScript syntax, Python compilation, JSON parsing, and the GitHub Pages build.
