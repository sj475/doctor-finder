from __future__ import annotations
import json
from pathlib import Path
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]

CLINICS = [
    {"id":"tx-0001","name":"Frisco Family Care","category":"Primary Care","city":"Frisco","address":"123 Main Street","state":"TX","phone":"972-555-0100","website":"https://example.org/frisco","sourceUrl":"https://example.org/source/1","sourceName":"Test public directory","status":"Public record","updatedAt":"2026-12-01","rating":4.8,"insurances":["Blue Cross"],"plans":["PPO"],"acceptingPatients":True,"walkIn":False},
    {"id":"tx-0002","name":"North Texas Behavioral Health","category":"Mental Health","city":"Plano","address":"44 Oak Avenue","state":"TX","sourceUrl":"https://example.org/source/2","sourceName":"CMS NPPES Secondary Practice Locations","sourceStatus":"secondary_practice_location_reference_file","status":"Additional practice location listed in CMS NPPES","rating":4.2,"insurances":["Aetna"],"plans":["HMO"],"acceptingPatients":False,"walkIn":True},
    {"id":"tx-xss","name":"<img src=x onerror=alert(1)> Clinic","category":"Dental","city":"Dallas","sourceUrl":"https://example.org/source/3","sourceName":"Test public directory","status":"Public record"}
]

def build_test_document(storage_blocked: bool = False):
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "assets/styles.css").read_text(encoding="utf-8")
    js = (ROOT / "assets/app.js").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="./assets/styles.css" />', f'<style>{css}</style>')
    html = html.replace('  <script src="./assets/config.js" defer></script>', '')
    html = html.replace('  <script src="./assets/app.js" defer></script>', '')
    html = html.replace('<head>', '<head><base href="http://doctor-finder.test/">')
    soup = BeautifulSoup(html, "html.parser")
    for meta in soup.find_all("meta"):
        if meta.get("http-equiv", "").lower() == "content-security-policy":
            meta.decompose()
    html = str(soup)
    # Test-only shims: opaque about:blank origin, deterministic feed and short nudge delay.
    js = js.replace("const NUDGE_DELAY_MS = 75_000;", "const NUDGE_DELAY_MS = 120;")
    js = js.replace("new URL(rawPath, window.location.href)", "new URL(rawPath, document.baseURI)")
    js = js.replace("url.origin !== window.location.origin", "url.origin !== new URL(document.baseURI).origin")
    storage_shim = ("Object.defineProperty(window, 'localStorage', { configurable:true, get:()=>{ throw new Error('storage blocked'); } }); Object.defineProperty(window, 'sessionStorage', { configurable:true, get:()=>{ throw new Error('storage blocked'); } });" if storage_blocked else "const __store = new Map(); const __storage = { getItem:k=>__store.has(k)?__store.get(k):null, setItem:(k,v)=>__store.set(k,String(v)), removeItem:k=>__store.delete(k) }; Object.defineProperty(window, 'localStorage', { configurable:true, value:__storage }); Object.defineProperty(window, 'sessionStorage', { configurable:true, value:__storage });")
    shim = f'''<script>
      {storage_shim}
      window.DOCTOR_FINDER_CONFIG = {{}};
      window.__directoryPayload = {{ metadata:{{generatedAt:'2026-12-29T12:00:00Z'}}, clinics:{json.dumps(CLINICS)} }};
      window.fetch = async (url) => new Response(JSON.stringify(window.__directoryPayload), {{status:200, headers:{{'Content-Type':'application/json'}}}});
    </script><script>{js}</script>'''
    return html.replace('</body>', shim + '</body>')

def run():
    checks = []
    errors = []
    # Static document integrity checks.
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    ids = [node.get("id") for node in soup.select("[id]")]
    checks.append(("HTML has no duplicate IDs", len(ids) == len(set(ids))))
    checks.append(("CSP and same-origin asset references are present", "Content-Security-Policy" in html and "./assets/styles.css" in html and "./assets/app.js" in html))
    checks.append(("No inline event handlers or style attributes", not any(k.lower().startswith("on") for node in soup.find_all(True) for k in node.attrs) and not any(node.has_attr("style") for node in soup.find_all(True))))
    checks.append(("All referenced local assets exist", (ROOT / "assets/styles.css").is_file() and (ROOT / "assets/app.js").is_file() and (ROOT / "data/texas-clinics.json").is_file()))

    with sync_playwright() as p:
        launch_options = {"headless": True, "args": ["--no-sandbox"]}
        chromium_path = Path("/usr/bin/chromium")
        if chromium_path.exists():
            launch_options["executable_path"] = str(chromium_path)
        browser = p.chromium.launch(**launch_options)
        page = browser.new_page(viewport={"width":1365,"height":900})
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.on("console", lambda msg: errors.append(f"console {msg.type}: {msg.text}") if msg.type == "error" else None)
        page.set_content(build_test_document(), wait_until="domcontentloaded")
        page.wait_for_selector(".card[data-clinic-id='tx-0001']")
        checks.append(("Synthetic directory feed loads and renders three listings", page.locator(".card").count() == 3))
        checks.append(("Secondary office is clearly labelled as an additional office", "Additional office" in page.locator("[data-clinic-id='tx-0002']").inner_text()))
        page.locator("[data-action='details'][data-id='tx-0002']").click()
        checks.append(("Secondary office details explain that it is not a separate license confirmation", "not a separate license confirmation" in page.locator("#modalDetails").inner_text()))
        page.locator("#closeModal").click()
        checks.append(("Review invitation is hidden on first paint", page.locator("#reviewNudge").is_hidden()))

        # Show nudge only after interaction + delay.
        page.locator("#searchInput").fill("Frisco")
        page.wait_for_timeout(180)
        page.locator("#resetBtn").click()  # second deliberate interaction unlocks the invitation
        checks.append(("Review invitation waits for engagement before appearing", page.locator("#reviewNudge").is_visible()))
        page.locator("#nudgeReviewBtn").click()
        checks.append(("Review invitation opens the feedback dialog", page.locator("#reviewBackdrop.open").is_visible()))
        checks.append(("Feedback save is disabled until a rating is selected", page.locator("#submitReviewBtn").is_disabled()))
        page.locator("button[data-star='4']").click()
        comment = "The search was clear; please add more locations."
        page.locator("#reviewComment").fill(comment)
        checks.append(("Star selection is accessible and comment count is accurate", page.locator("button[data-star='4']").get_attribute("aria-pressed") == "true" and page.locator("#submitReviewBtn").is_enabled() and page.locator("#commentCount").inner_text() == str(len(comment))))
        page.locator("#submitReviewBtn").click()
        checks.append(("Feedback confirmation accurately says it was saved locally", "saved in this browser" in page.locator("#reviewSavedBox").inner_text()))
        checks.append(("Saving feedback dismisses the invitation", page.locator("#reviewNudge").is_hidden()))
        page.locator("#closeReview").click()

        page.locator("#searchInput").fill("Frisco")
        checks.append(("Search filters the directory by city", page.locator(".card").count() == 1))
        page.locator("#resetBtn").click()
        checks.append(("Reset restores the complete listing set", page.locator(".card").count() == 3))
        page.locator("[data-action='save'][data-id='tx-0001']").click()
        checks.append(("Saved listing updates saved-count control", "Compare Saved (1)" in page.locator("#compareBtn").inner_text()))
        page.locator("#compareBtn").click()
        checks.append(("Compare dialog shows the saved clinic", page.locator("#compareBackdrop.open").is_visible() and "Frisco Family Care" in page.locator("#compareBody").inner_text()))
        page.locator("#closeCompare").click()
        page.locator("[data-action='details'][data-id='tx-0001']").click()
        checks.append(("Clinic details modal includes phone contact", page.locator("#modalBackdrop.open").is_visible() and "972-555-0100" in page.locator("#modalDetails").inner_text()))
        page.locator("#closeModal").click()
        checks.append(("Untrusted listing text cannot inject HTML", page.locator("[data-clinic-id='tx-xss'] img").count() == 0 and "<img src=x" in page.locator("[data-clinic-id='tx-xss']").inner_text()))
        checks.append(("Missing ratings are not displayed as zero-star ratings", page.locator("[data-clinic-id='tx-xss'] .rating").count() == 0))

        page.evaluate("window.__directoryPayload = {clinics:[{id:'dup',name:'One'},{id:'dup',name:'Two'}]}")
        page.locator("#directoryUpdatesBtn").click()
        page.locator("#refreshFeedBtn").click()
        page.wait_for_timeout(100)
        checks.append(("Duplicate feed is rejected without replacing existing records", "Duplicate clinic ID" in page.locator("#updatesStatus").inner_text() and page.locator(".card").count() == 3))
        page.evaluate("window.__directoryPayload = {clinics:[{id:'missing-name',name:''}]}")
        page.locator("#refreshFeedBtn").click()
        page.wait_for_timeout(100)
        checks.append(("Malformed feed is rejected without clearing good records", "valid ID or name" in page.locator("#updatesStatus").inner_text() and page.locator(".card").count() == 3))
        page.locator("#dataFeedUrl").fill("https://untrusted.example/texas-clinics.json")
        page.locator("#refreshFeedBtn").click()
        checks.append(("Cross-origin data feeds are blocked", "same website" in page.locator("#updatesStatus").inner_text()))
        page.locator("#dataFeedUrl").fill("./data/texas-clinics.json")
        page.locator("#runSelfTestBtn").click()
        checks.append(("Built-in self-test passes all checks", "15/15" in page.locator("#updatesStatus").inner_text()))
        page.locator("#closeUpdates").click()
        page.locator("#themeBtn").click()
        checks.append(("Theme toggle applies dark mode", page.locator("html").get_attribute("data-theme") == "dark"))
        page.locator("#themeBtn").click()

        page.set_viewport_size({"width":360,"height":780})
        page.locator("#openReviewBtn").click()
        metrics = page.evaluate("({client:document.documentElement.clientWidth, scroll:document.documentElement.scrollWidth, modal:document.querySelector('#reviewBackdrop .modal').getBoundingClientRect().width})")
        checks.append(("Mobile view has no horizontal overflow and review modal fits", metrics["scroll"] <= metrics["client"] + 1 and metrics["modal"] <= metrics["client"]))
        page.keyboard.press("Escape")
        checks.append(("Review modal closes with Escape", page.locator("#reviewBackdrop").is_hidden()))

        blocked = browser.new_page(viewport={"width":390,"height":844})
        blocked.on("pageerror", lambda exc: errors.append(f"storage-fallback pageerror: {exc}"))
        blocked.set_content(build_test_document(storage_blocked=True), wait_until="domcontentloaded")
        blocked.wait_for_selector(".card[data-clinic-id='tx-0001']")
        checks.append(("App stays usable when both browser storage APIs are blocked", not blocked.locator("#storageNotice").is_hidden()))
        blocked.locator("#openReviewBtn").click()
        blocked.locator("button[data-star='3']").click()
        blocked.locator("#submitReviewBtn").click()
        checks.append(("Feedback remains usable with memory-only storage", "remain only until you close this page" in blocked.locator("#reviewSavedBox").inner_text()))
        browser.close()

    for name, ok in checks:
        print(("PASS" if ok else "FAIL") + " | " + name)
    for err in errors:
        print("ERROR | " + err)
    passed = sum(1 for _, ok in checks if ok)
    print(f"RESULT: {passed}/{len(checks)} checks passed; {len(errors)} browser errors")
    if passed != len(checks) or errors:
        raise SystemExit(1)

if __name__ == "__main__":
    run()
