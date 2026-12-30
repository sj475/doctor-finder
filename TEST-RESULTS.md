# Doctor Finder V5 — Final test report

Tested on December 30, 2026 (America/Chicago), against the exact project files in this folder.

## Automated results

| Suite | Result | What it exercises |
|---|---:|---|
| Front-end Chromium tests | **30/30 passed** | Initial render, review invitation timing, review form validation, local feedback state, search, reset, save, compare, details, XSS-safe text, malformed/duplicate feed handling, cross-origin feed rejection, dark mode, mobile layout, Escape close, blocked-storage fallback |
| Signed-in user-flow tests | **20/20 passed** | Mocked Supabase registration, email-confirmation redirect at a GitHub Pages repository path, sign-in, expired-token refresh, saved-clinic sync, server-side search/facets, exact insurance-plan matching, booking link evidence, central feedback, sign-out, mobile layout |
| Importer fixture tests | **27/27 passed** | CMS latest weekly-date-range selection, file discovery and ZIP reading, NPI normalization, taxonomy categories, deactivation safety, primary plus secondary office joins, weekly out-of-state primary-address handling, strict missing-reference-file handling, monthly truncation guard, secondary office deactivation propagation, duplicate HHSC hospital-source protection, explicit exclusion of closure workbooks from active imports, HHSC workbook parsing/failure behavior, HRSA/DSHS source parsing, reviewed-data evidence, and Supabase key handling |
| Release validator | **74/74 checks passed** | Required files, HTML IDs, CSP, local asset references, browser config and secret separation, JSON parse, SQL tables/RLS/policies/RPCs, application feature markers, exact plan matching, secondary-office coverage, monthly import guard, newest-weekly-file selection, HHSC source de-duplication and closure-workbook exclusion, deactivation propagation, workflows and documentation |
| GitHub Actions YAML | **4/4 parsed** | Deployment, weekly directory refresh, monthly reconciliation, reviewed-data import workflows |
| JavaScript syntax | **Passed** | `node --check assets/app.js` |
| Python compilation | **Passed** | `python -m compileall -q scripts tests` |
| GitHub Pages build | **Passed** | Builds `dist/` with only seven public runtime files |

Browser tests report zero JavaScript page errors or browser console errors. The frontend suite also verifies that secondary NPPES addresses appear as “Additional office” and are not described as separate license confirmations.

The importer suite exercises a synthetic full monthly archive containing both `npidata_pfile_*.csv` and `pl_pfile_*.csv`, including multiple Texas offices, non-Texas rows, primary-address deduplication, and truncated-snapshot protection. It does not download the live CMS archive.

The combined automated test and release-check count is **151/151** (30 frontend + 20 signed-in flow + 27 importer + 74 release checks). Added Windows PowerShell and macOS/Linux local-run scripts plus a concise local setup guide. The local-run instructions explicitly explain that backend-dependent features remain unavailable until Supabase is configured and the initial directory import is completed.

## Test boundaries

- Supabase was **mocked**. The tests do not sign in to a real Supabase project or exercise live Auth email delivery, live database RLS enforcement, live PostgREST policies, or real production credentials.
- Importer tests use small synthetic fixtures. The full CMS NPPES archive was **not downloaded or imported** in this session; the checked-in `data/texas-clinics.json` starts empty.
- The SQL migration was inspected by release checks but was not executed against a live PostgreSQL/Supabase instance.
- The GitHub Pages workflow was syntax-checked and the static build ran locally, but the website was **not deployed** because no GitHub repository or hosting account was connected.
- No automated test can establish that every Texas clinic has been found. Coverage and provider information still need source-by-source review after the first import.
- Insurance and appointment CSV imports are source-backed manual updates. The app does not provide real-time payer eligibility checks, appointment slot availability, or online booking itself.

## Reproduce locally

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

# Optional: run the local static preview
# Windows: powershell -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
# macOS/Linux: ./scripts/start-local.sh
```
