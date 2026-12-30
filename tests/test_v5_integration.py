"""End-to-end, user-style test of packaged V5 assets with a mocked Supabase project.

No real account, API key, patient data, CMS download, or production database is used.
"""
from __future__ import annotations
import json
import sys
from urllib.parse import parse_qs, urlparse
from datetime import datetime, timezone
from pathlib import Path
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]



def run():
    origin = "https://demo-user.github.io/doctor-finder"
    supabase_origin = "https://demo.supabase.co"
    now = datetime.now(timezone.utc).isoformat()
    clinic = {
        "id": "npi-1234567890", "npi": "1234567890", "entity_type": "organization",
        "name": "North Texas Family Clinic", "category": "Primary Care", "city": "Frisco", "state": "TX",
        "address": "500 Main Street", "phone": "972-555-0100", "website": "https://clinic.example",
        "source_url": "https://npiregistry.cms.hhs.gov/provider-view/1234567890", "source_name": "CMS NPPES",
        "status": "NPI record — state license not confirmed", "listing_status": "public_record",
        "npi_status": "listed_in_nppes", "license_status": "not_checked", "is_active": True,
        "updated_at": now, "rating": None, "insurances": [], "plans": []
    }
    insurance = [{
        "clinic_id": clinic["id"], "payer_name": "Blue Cross Example", "plan_name": "BlueChoice PPO Gold",
        "network_status": "in_network", "verified_at": now,
        "verification_source_url": "https://insurer.example/directory", "is_active": True
    }]
    appointment = [{
        "clinic_id": clinic["id"], "booking_url": "https://booking.example/clinic/123",
        "source_url": "https://clinic.example/appointments", "provider_name": "Clinic scheduling",
        "verified_at": now, "is_active": True
    }]
    calls = {"saved_get": 0, "saved_post": [], "saved_delete": 0, "feedback": [], "signup": 0, "signup_redirect_to": "", "login": 0, "refresh": 0, "logout": 0, "network_get": 0, "appointment_get": 0, "search": 0, "facets": 0, "sync_runs": 0}
    stored_saved = []

    def route_handler(route):
        request = route.request
        path = request.url.replace(supabase_origin, "")
        headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "apikey,authorization,content-type,prefer",
            "Access-Control-Allow-Methods": "GET,POST,DELETE,OPTIONS",
            "Access-Control-Max-Age": "3600",
            "Content-Type": "application/json"
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers, body="")
            return
        if path.startswith("/auth/v1/signup"):
            calls["signup"] += 1
            calls["signup_redirect_to"] = parse_qs(urlparse(request.url).query).get("redirect_to", [""])[0]
            route.fulfill(status=200, headers=headers, body=json.dumps({"user": {"id": "user-test-001", "email": "tester@example.com"}, "session": None}))
            return
        if path.startswith("/auth/v1/token?grant_type=password"):
            calls["login"] += 1
            session = {"access_token": "test-access-token", "refresh_token": "test-refresh-token", "expires_at": int(datetime.now(timezone.utc).timestamp()) - 60, "expires_in": 1, "token_type": "bearer", "user": {"id": "user-test-001", "email": "tester@example.com"}}
            route.fulfill(status=200, headers=headers, body=json.dumps(session))
            return
        if path.startswith("/auth/v1/token?grant_type=refresh_token"):
            calls["refresh"] += 1
            session = {"access_token": "test-access-token-2", "refresh_token": "test-refresh-token-2", "expires_in": 3600, "token_type": "bearer", "user": {"id": "user-test-001", "email": "tester@example.com"}}
            route.fulfill(status=200, headers=headers, body=json.dumps(session))
            return
        if path.startswith("/auth/v1/logout"):
            calls["logout"] += 1
            route.fulfill(status=204, headers=headers, body="")
            return
        if path.startswith("/rest/v1/rpc/texas_directory_facets"):
            calls["facets"] += 1
            route.fulfill(status=200, headers=headers, body=json.dumps({
                "categories":["Primary Care"],
                "cities":["Frisco"],
                # The second payer is not attached to the first visible clinic. Its
                # presence proves the payer filter uses global facets, not page-only enrichment.
                "payers":["Blue Cross Example", "United Healthcare Example"]
            }))
            return
        if path.startswith("/rest/v1/rpc/search_texas_clinics"):
            calls["search"] += 1
            payload = json.loads(request.post_data or "{}")
            matches = True
            if payload.get("p_query") and payload["p_query"].lower() not in clinic["name"].lower(): matches = False
            if payload.get("p_city") and payload["p_city"] != clinic["city"]: matches = False
            if payload.get("p_category") and payload["p_category"] != clinic["category"]: matches = False
            if payload.get("p_network_only"):
                if payload.get("p_payer") and payload["p_payer"].lower() != insurance[0]["payer_name"].lower(): matches = False
                if payload.get("p_plan") and payload["p_plan"].strip().lower() != insurance[0]["plan_name"].strip().lower(): matches = False
            if payload.get("p_saved_only") and clinic["id"] not in payload.get("p_saved_ids", []): matches = False
            rows = [clinic] if matches else []
            route.fulfill(status=200, headers=headers, body=json.dumps({"rows":rows,"total_count":len(rows)}))
            return
        if path.startswith("/rest/v1/rpc/clinic_directory_enrichment"):
            ids = set(json.loads(request.post_data or "{}").get("p_clinic_ids", []))
            calls["network_get"] += 1
            calls["appointment_get"] += 1
            route.fulfill(status=200, headers=headers, body=json.dumps({
                "networks": [row for row in insurance if row["clinic_id"] in ids],
                "appointments": [row for row in appointment if row["clinic_id"] in ids]
            }))
            return
        if path.startswith("/rest/v1/saved_clinics"):
            if request.method == "GET":
                calls["saved_get"] += 1
                route.fulfill(status=200, headers=headers, body=json.dumps(stored_saved))
            elif request.method == "POST":
                body = json.loads(request.post_data or "[]")
                calls["saved_post"].extend(body)
                stored_saved.extend(body)
                route.fulfill(status=201, headers=headers, body="")
            elif request.method == "DELETE":
                calls["saved_delete"] += 1
                route.fulfill(status=204, headers=headers, body="")
            else:
                route.fulfill(status=405, headers=headers, body=json.dumps({"message":"unsupported"}))
            return
        if path.startswith("/rest/v1/clinic_insurance_networks") or path.startswith("/rest/v1/clinic_appointment_links"):
            route.fulfill(status=400, headers=headers, body=json.dumps({"message":"Bulk enrichment reads are disabled"}))
            return
        if path.startswith("/rest/v1/directory_sync_runs"):
            calls["sync_runs"] += 1
            route.fulfill(status=200, headers=headers, body=json.dumps([{"source_name":"CMS NPPES","status":"succeeded","finished_at":now,"records_processed":1,"records_changed":1}]))
            return
        if path.startswith("/rest/v1/app_feedback"):
            calls["feedback"].append(json.loads(request.post_data or "[]"))
            route.fulfill(status=201, headers=headers, body="")
            return
        route.fulfill(status=404, headers=headers, body=json.dumps({"message":f"No test route for {path}"}))

    html = (ROOT / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "assets/styles.css").read_text(encoding="utf-8")
    js = (ROOT / "assets/app.js").read_text(encoding="utf-8")
    js = js.replace("new URL(rawPath, window.location.href)", "new URL(rawPath, document.baseURI)")
    js = js.replace("url.origin !== window.location.origin", "url.origin !== new URL(document.baseURI).origin")
    html = html.replace('<link rel="stylesheet" href="./assets/styles.css" />', f'<style>{css}</style>')
    html = html.replace('  <script src="./assets/config.js" defer></script>', '')
    html = html.replace('  <script src="./assets/app.js" defer></script>', '')
    html = html.replace('<head>', f'<head><base href="{origin}/">')
    soup = BeautifulSoup(html, "html.parser")
    for meta in soup.find_all("meta"):
        if meta.get("http-equiv", "").lower() == "content-security-policy":
            meta.decompose()
    html = str(soup)
    config_script = "<script>window.DOCTOR_FINDER_CONFIG={supabaseUrl:'https://demo.supabase.co',supabasePublishableKey:'sb_publishable_test'};</script>"
    document = html.replace("</body>", config_script + f"<script>{js}</script></body>")

    checks = []
    errors = []
    with sync_playwright() as p:
        launch = {"headless": True, "args": ["--no-sandbox"]}
        chromium = Path("/usr/bin/chromium")
        if chromium.exists(): launch["executable_path"] = str(chromium)
        browser = p.chromium.launch(**launch)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
            page.on("console", lambda msg: errors.append(f"console {msg.type}: {msg.text}") if msg.type == "error" else None)
            page.route(f"{supabase_origin}/**", route_handler)
            page.set_default_timeout(7000)
            page.set_content(document, wait_until="domcontentloaded")
            page.wait_for_selector(".card[data-clinic-id='npi-1234567890']")
            checks.append(("Packaged V5 HTML/CSS/JS run together", page.title() == "Doctor Finder | Find care in Texas" and page.locator(".card").count() == 1))
            checks.append(("Database clinic record displays NPI and license caveat", "NPI record" in page.locator(".card").inner_text()))
            checks.append(("Directory uses server-side search and city/category facets", calls["facets"] == 1 and calls["search"] >= 1))
            checks.append(("Insurance payer choices load from statewide facets, not only the first page", not page.locator("#insuranceFilter").is_disabled() and page.locator("#insuranceFilter option").all_text_contents()[-1] == "United Healthcare Example"))

            # User account creation with email-confirmation state, then sign-in.
            page.locator("#accountBtn").click()
            page.locator("#accountModeToggle").click()
            page.locator("#accountEmail").fill("tester@example.com")
            page.locator("#accountPassword").fill("not-a-real-password-123")
            page.locator("#accountSubmit").click()
            page.wait_for_function("document.querySelector('#accountStatus').textContent.includes('Check your email')")
            checks.append(("Account creation handles email-confirmation flow", calls["signup"] == 1 and "Check your email" in page.locator("#accountStatus").inner_text()))
            checks.append(("Email confirmation redirects back to the current site path", calls["signup_redirect_to"] == origin + "/"))
            page.locator("#accountPassword").fill("not-a-real-password-123")
            page.locator("#accountSubmit").click()
            page.wait_for_function("document.querySelector('#accountBtn').textContent.includes('tester@example.com')")
            checks.append(("Email/password sign-in updates account state", calls["login"] == 1 and "tester@example.com" in page.locator("#accountBtn").inner_text()))
            checks.append(("Expired sign-in session refreshes before a database operation", calls["refresh"] >= 1))
            # Account button updates synchronously when the session is stored; wait for
            # the subsequent cloud-save request before asserting the asynchronous sync.
            for _ in range(40):
                if calls["saved_get"] >= 1:
                    break
                page.wait_for_timeout(50)
            checks.append(("Saved-practice cloud sync starts after sign-in", calls["saved_get"] >= 1))
            checks.append(("Directory sync timestamp is sourced from import logs", calls["sync_runs"] >= 1 and "Source sync" in page.locator("#statHealth").inner_text()))
            checks.append(("Insurance and booking details load only for visible page records", calls["network_get"] >= 1 and calls["appointment_get"] >= 1))

            page.locator("[data-action='save'][data-id='npi-1234567890']").click()
            page.wait_for_function("document.querySelector('#compareBtn').textContent.includes('(1)')")
            for _ in range(30):
                if calls["saved_post"]: break
                page.wait_for_timeout(50)
            checks.append(("Saved practice is written to the authenticated account", bool(calls["saved_post"]) and calls["saved_post"][0]["clinic_id"] == clinic["id"]))

            page.locator("#insuranceFilter").select_option(label="Blue Cross Example")
            page.locator("#planNameInput").fill("BlueChoice PPO Gold")
            page.wait_for_function("document.querySelector('#resultCount').textContent.includes('of 1 practices')")
            checks.append(("Exact payer and plan search returns confirmed in-network result", page.locator(".card").count() == 1))
            page.locator("#planNameInput").fill("Different plan")
            page.wait_for_function("document.querySelector('#resultCount').textContent.includes('of 0 practices')")
            checks.append(("Different plan does not inherit another plan's network status", page.locator(".card").count() == 0))
            page.locator("#planNameInput").fill("BlueChoice PPO")
            page.wait_for_function("document.querySelector('#resultCount').textContent.includes('of 0 practices')")
            checks.append(("Partial plan names do not match a different exact plan", page.locator(".card").count() == 0))
            page.locator("#planNameInput").fill("BlueChoice PPO Gold")
            page.wait_for_function("document.querySelector('#resultCount').textContent.includes('of 1 practices')")
            page.wait_for_function("document.querySelector('#accountBackdrop').hidden")
            page.locator("[data-action='details'][data-id='npi-1234567890']").evaluate("el => el.click()")
            page.wait_for_function("document.querySelector('#modalBackdrop').classList.contains('open')")
            booking_link = page.locator("#modalActions a").filter(has_text="Open booking site")
            page.wait_for_function("document.querySelector('#modalActions a[href^=\"https://booking.example/\"]') !== null")
            checks.append(("Clinic detail shows booking link only for recent HTTPS evidence", booking_link.count() == 1 and booking_link.get_attribute("href") == appointment[0]["booking_url"]))
            if page.locator("#modalBackdrop").is_visible(): page.locator("#closeModal").click()

            page.locator("#openReviewBtn").click()
            page.locator("button[data-star='5']").click()
            page.locator("#reviewComment").fill("The clinic listing was easy to compare.")
            page.locator("#submitReviewBtn").click()
            page.wait_for_function("document.querySelector('#reviewSavedBox').textContent.includes('sent securely')")
            checks.append(("Signed-in feedback is submitted centrally", bool(calls["feedback"]) and calls["feedback"][0][0]["rating"] == 5))
            page.locator("#closeReview").click()

            page.locator("#accountBtn").click()
            page.locator("#accountSignOut").click()
            page.locator("#closeAccount").click()
            checks.append(("Sign-out clears client account state", calls["logout"] == 1 and page.locator("#accountBtn").inner_text() == "Sign in"))

            page.locator("#openReviewBtn").click()
            page.keyboard.press("Escape")
            checks.append(("Feedback dialog closes accessibly with Escape", page.locator("#reviewBackdrop").is_hidden()))
            page.set_viewport_size({"width": 360, "height": 780})
            dims = page.evaluate("({w:document.documentElement.clientWidth, sw:document.documentElement.scrollWidth})")
            checks.append(("Mobile viewport has no horizontal page overflow", dims["sw"] <= dims["w"] + 1))
        finally:
            browser.close()

    for name, passed in checks:
        print(("PASS" if passed else "FAIL") + " | " + name)
    for error in errors:
        print("ERROR | " + error)
    total_passed = sum(1 for _, passed in checks if passed)
    print(f"RESULT: {total_passed}/{len(checks)} user-flow checks passed; {len(errors)} browser errors")
    if total_passed != len(checks) or errors:
        raise SystemExit(1)

if __name__ == "__main__":
    run()
