#!/usr/bin/env python3
"""Static release checks for the public Doctor Finder site and backend project."""
from __future__ import annotations
import base64
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
checks = []
errors = []


def check(condition: bool, message: str) -> None:
    checks.append((condition, message))
    if not condition:
        errors.append(message)


for required in [
    "index.html", "assets/app.js", "assets/styles.css", "assets/config.js",
    "data/texas-clinics.json", "data/directory-changes.json",
    "database/migrations/001_initial_schema.sql", "scripts/import_directory.py",
    "scripts/import_verified_feeds.py", "tests/test_app.py", "tests/test_v5_integration.py",
    ".github/workflows/deploy.yml", ".github/workflows/refresh-directory-weekly.yml",
    ".github/workflows/refresh-directory-monthly.yml", ".github/workflows/import-verified-data.yml",
    "README.md",
        "RUN-LOCALLY.md",
        "scripts/start-local.ps1",
        "scripts/start-local.sh", "TEST-RESULTS.md", ".nojekyll", "examples/insurance_networks_template.csv",
    "examples/appointment_links_template.csv", "requirements-dev.txt", "scripts/requirements.txt",
]:
    check((ROOT / required).is_file(), f"Required project file exists: {required}")

html_path = ROOT / "index.html"
soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
ids = [el.get("id") for el in soup.select("[id]")]
check(len(ids) == len(set(ids)), "HTML IDs are unique")
check(soup.find("meta", attrs={"http-equiv": re.compile("content-security-policy", re.I)}) is not None, "HTML declares a Content Security Policy")
csp = (soup.find("meta", attrs={"http-equiv": re.compile("content-security-policy", re.I)}) or {}).get("content", "")
check("script-src 'self'" in csp and "'unsafe-inline'" not in csp, "CSP restricts scripts to same-origin without unsafe-inline")
check("connect-src 'self' https://*.supabase.co" in csp, "CSP allows only same-origin and Supabase API connections")
check(not soup.select("[onload], [onclick], [onerror], [onmouseover], [style]"), "No inline event handlers or inline style attributes")

referenced = []
for node in soup.select("script[src], link[href]"):
    key = "src" if node.name == "script" else "href"
    ref = node.get(key, "").strip()
    if not ref or ref.startswith(("#", "data:", "mailto:", "tel:")):
        continue
    parsed = urlparse(ref)
    if parsed.scheme or parsed.netloc:
        continue
    referenced.append(ref.split("?", 1)[0].split("#", 1)[0])
for ref in referenced:
    check((ROOT / ref).is_file(), f"Referenced asset exists: {ref}")

config = (ROOT / "assets/config.js").read_text(encoding="utf-8")
url_match = re.search(r"supabaseUrl\s*:\s*(['\"])(.*?)\1", config)
key_match = re.search(r"supabasePublishableKey\s*:\s*(['\"])(.*?)\1", config)
supabase_url = url_match.group(2).strip() if url_match else None
browser_key = key_match.group(2).strip() if key_match else None
config_is_template = supabase_url == "" and browser_key == ""
config_is_complete = bool(supabase_url and browser_key and urlparse(supabase_url).scheme == "https" and urlparse(supabase_url).netloc)
check(config_is_template or config_is_complete, "Browser Supabase config is either an untouched template or a complete HTTPS configuration")
private_browser_key = bool(re.search(r"sb_secret_[A-Za-z0-9_-]{12,}|SUPABASE_SERVICE_ROLE_KEY\s*[:=]\s*['\"][^'\"]+", config, re.I))
if browser_key and browser_key.count(".") == 2:
    try:
        token_payload = browser_key.split(".")[1]
        token_payload += "=" * (-len(token_payload) % 4)
        decoded_payload = json.loads(base64.urlsafe_b64decode(token_payload.encode("ascii")))
        private_browser_key = private_browser_key or decoded_payload.get("role") == "service_role"
    except Exception:
        pass
check(not private_browser_key, "No Supabase service-role or secret key is in browser configuration")

for data_file in ["data/texas-clinics.json", "data/directory-changes.json"]:
    try:
        payload = json.loads((ROOT / data_file).read_text(encoding="utf-8"))
        check(isinstance(payload, dict), f"{data_file} is valid JSON object")
    except Exception as exc:
        check(False, f"{data_file} parses as JSON ({exc})")

sql = (ROOT / "database/migrations/001_initial_schema.sql").read_text(encoding="utf-8").lower()
for table in ["clinics", "clinic_insurance_networks", "clinic_appointment_links", "saved_clinics", "app_feedback", "directory_sync_runs"]:
    check(f"create table if not exists public.{table}" in sql, f"Database schema defines {table}")
    check(f"alter table public.{table} enable row level security" in sql, f"RLS is enabled on {table}")
check("finalize_named_source_import(text, text) from public, anon, authenticated" in sql and "deactivate_nppes_providers(text[], text) from public, anon, authenticated" in sql, "Public callers cannot run source reconciliation/deactivation")
check("grant execute on function public.finalize_named_source_import(text, text) to service_role" in sql and "grant execute on function public.deactivate_nppes_providers(text[], text) to service_role" in sql, "Only importer role can run source reconciliation/deactivation")
check("search_texas_clinics" in sql and "texas_directory_facets" in sql and "clinic_directory_enrichment" in sql, "Server-side paginated search and page-scoped enrichment RPCs are included")

app = (ROOT / "assets/app.js").read_text(encoding="utf-8")
for feature, needle in [
    ("Supabase auth", "token?grant_type=password"),
    ("Automatic auth session refresh", "ensureFreshAuthSession"),
    ("User-owned saved practices", "saved_clinics"),
    ("Centralized feedback", "app_feedback"),
    ("Exact insurance plan matching", "p_plan"),
    ("Page-scoped insurance and appointment enrichment", "clinic_directory_enrichment"),
    ("External appointment links", "appointments"),
    ("Server-side search", "search_texas_clinics"),
]:
    check(needle in app, f"Frontend includes {feature}")

check("ratingFilter" not in app and "rating-desc" not in app and "ratingFilter" not in html_path.read_text(encoding="utf-8"), "Unsupported provider-rating filters are not exposed")
check("toLowerCase() !== planQuery" in app, "Client-side insurance plan matching requires exact names")
check("every clinic in texas" in (ROOT / "README.md").read_text(encoding="utf-8").lower() and "not a promise" in (ROOT / "README.md").read_text(encoding="utf-8").lower(), "README explicitly documents directory coverage limits")

importer = (ROOT / "scripts/import_directory.py").read_text(encoding="utf-8")
check("pl_pfile_" in importer and "iter_secondary_location_rows" in importer and "collect_texas_secondary_npis" in importer, "CMS secondary Practice Location Reference File is imported")
check("max(dated_weekly, key=" in importer and "datetime.strptime(range_match.group(2)" in importer, "CMS weekly delta selection is based on newest date range, not page order")
check("MIN_MONTHLY_TEXAS_NPPES_RECORDS = 1000" in importer and "expected at least" in importer, "Monthly NPPES reconciliation has a suspiciously-small-snapshot guard")
check('"General and Special Hospitals"' in importer and '"Special Hospitals"' not in importer, "Combined HHSC hospital workbook is configured only once")
check("closure|closures|closed|terminations?" in importer and "pending explicit status mapping" in importer, "HHSC closure workbooks cannot be imported as active facility directories")
check("Additional office" in app and "not a separate license confirmation" in app, "Secondary locations are labelled with their license-status limitation")
check('"listing_status": "npi_deactivated" if provider_deactivated' in importer and '"is_active": not provider_deactivated' in importer, "Secondary office listings are also deactivated when their NPI is deactivated")

for workflow in ["deploy.yml", "refresh-directory-weekly.yml", "refresh-directory-monthly.yml", "import-verified-data.yml"]:
    wf = ROOT / ".github/workflows" / workflow
    if wf.exists():
        body = wf.read_text(encoding="utf-8")
        if workflow == "deploy.yml":
            check("SUPABASE_SECRET_KEY" not in body and "SUPABASE_SERVICE_ROLE_KEY" not in body,
                  "Public Pages deployment job does not receive backend secret keys")
        else:
            secret_refs_ok = ("SUPABASE_SECRET_KEY" in body and "${{ secrets.SUPABASE_SECRET_KEY }}" in body)
            legacy_refs_ok = ("SUPABASE_SERVICE_ROLE_KEY" in body and "${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}" in body)
            check(secret_refs_ok and legacy_refs_ok, f"Workflow {workflow} uses protected Actions secrets, not embedded credentials")

print(f"Doctor Finder release validation: {len(checks)} checks")
for passed, message in checks:
    print(("PASS" if passed else "FAIL") + " | " + message)
if errors:
    print(f"FAILED: {len(errors)} release checks")
    raise SystemExit(1)
print("RESULT: all release checks passed")
