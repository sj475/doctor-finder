from __future__ import annotations
import csv
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import import_directory as importer
import import_verified_feeds as verified


class FakeResponse:
    def __init__(self, text="", content=b"", payload=None):
        self.text = text
        self.content = content
        self.payload = payload
    def raise_for_status(self):
        return None
    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append(url)
        key = url if url in self.mapping else str(url).split("?", 1)[0]
        value = self.mapping[key]
        if isinstance(value, Exception):
            raise value
        return value


class FakeHTTPResponse:
    status_code = 200
    ok = True
    text = "[]"
    def json(self):
        return []


class CaptureHTTPSession:
    def __init__(self):
        self.calls = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeHTTPResponse()
    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return FakeHTTPResponse()


class FakeDB:
    def __init__(self):
        self.upserts = []
        self.rpcs = []
        self.logs = []
    def upsert(self, table, rows, conflict="id"):
        self.upserts.append((table, [dict(row) for row in rows]))
    def rpc(self, name, payload):
        self.rpcs.append((name, payload))
        if name == "deactivate_nppes_providers":
            return len(payload.get("p_npis", []))
        return None
    def request(self, path, method="POST", payload=None, params=None, prefer=None):
        self.logs.append((path, payload))
        return FakeResponse()


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "NPI": "1234567890", "Entity Type Code": "2",
            "Provider Organization Name (Legal Business Name)": "North Texas Clinic Group",
            "Provider First Line Business Practice Location Address": "500 Main St",
            "Provider Business Practice Location Address City Name": "Frisco",
            "Provider Business Practice Location Address State Name": "TX",
            "Provider Business Practice Location Address Postal Code": "75034",
            "Provider Business Practice Location Address Telephone Number": "9725550100",
            "Healthcare Provider Taxonomy Code_1": "261Q00000X",
            "Healthcare Provider Primary Taxonomy Switch_1": "Y",
            "NPI Deactivation Date": "", "NPI Reactivation Date": ""
        }

    def test_normalize_nppes_organization(self):
        result = importer.normalize_nppes_row(self.row, "test-batch")
        self.assertEqual(result["id"], "npi-1234567890")
        self.assertEqual(result["name"], "North Texas Clinic Group")
        self.assertEqual(result["city"], "Frisco")
        self.assertEqual(result["category"], "Clinic / Center")
        self.assertEqual(result["license_status"], "not_checked")
        self.assertTrue(result["is_active"])
        self.assertIn("npiregistry.cms.hhs.gov", result["source_url"])

    def test_nppes_individual_provider_name_and_taxonomy(self):
        row = dict(self.row)
        row.update({"Entity Type Code":"1", "Provider Organization Name (Legal Business Name)":"", "Provider First Name":"Jordan", "Provider Middle Name":"A", "Provider Last Name (Legal Name)":"Smith", "Provider Credential Text":"MD", "Healthcare Provider Taxonomy Code_1":"207Q00000X"})
        result = importer.normalize_nppes_row(row, "b")
        self.assertEqual(result["name"], "Jordan A Smith, MD")
        self.assertEqual(result["category"], "Family Medicine")

    def test_nppes_deactivation_and_out_of_state_filter(self):
        deactivated = dict(self.row, **{"NPI Deactivation Date":"2025-01-01"})
        result = importer.normalize_nppes_row(deactivated, "b")
        self.assertEqual(result["listing_status"], "npi_deactivated")
        self.assertFalse(result["is_active"])
        outside = dict(self.row, **{"Provider Business Practice Location Address State Name":"OK"})
        self.assertIsNone(importer.normalize_nppes_row(outside, "b"))
        moved = importer.normalize_nppes_row(outside, "b", allow_out_of_state=True)
        self.assertEqual(moved["state"], "OK")

    def test_zip_csv_stream_reader(self):
        data = io.StringIO()
        writer = csv.DictWriter(data, fieldnames=list(self.row.keys()))
        writer.writeheader(); writer.writerow(self.row)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cms.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("npidata_pfile_fixture.csv", data.getvalue())
                archive.writestr("NPPES_Data_Dissemination_Readme.pdf", b"test")
            rows = list(importer.iter_csv_zip(path, ("npidata_pfile_",)))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["NPI"], "1234567890")

    def test_practice_location_reference_file_imports_secondary_texas_offices(self):
        fields = [
            "NPI",
            "Provider Secondary Practice Location Address- Address Line 1",
            "Provider Secondary Practice Location Address- Address Line 2",
            "Provider Secondary Practice Location Address - City Name",
            "Provider Secondary Practice Location Address - State Name",
            "Provider Secondary Practice Location Address - Postal Code",
            "Provider Secondary Practice Location Address - Telephone Number",
        ]
        rows = [
            {"NPI": "1234567890", fields[1]: "2500 Legacy Dr", fields[2]: "Suite 300", fields[3]: "Frisco", fields[4]: "TX", fields[5]: "75034", fields[6]: "9725550200"},
            {"NPI": "1234567890", fields[1]: "10 Market St", fields[2]: "", fields[3]: "Dallas", fields[4]: "TX", fields[5]: "75201", fields[6]: "2145550200"},
            {"NPI": "1234567890", fields[1]: "99 Other Rd", fields[2]: "", fields[3]: "Tulsa", fields[4]: "OK", fields[5]: "74101", fields[6]: "9185550200"},
            # Same as the provider's primary office; must not create a duplicate row.
            {"NPI": "1234567890", fields[1]: "500 Main St", fields[2]: "", fields[3]: "Frisco", fields[4]: "TX", fields[5]: "75034", fields[6]: "9725550100"},
        ]
        data = io.StringIO()
        writer = csv.DictWriter(data, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        provider = importer.normalize_nppes_row(self.row, "batch", allow_out_of_state=True)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cms.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("pl_pfile_20261201-20261231.csv", data.getvalue())
                archive.writestr("pl_pfile_20261201-20261231_FileHeader.csv", "header\n")
            npi_set = importer.collect_texas_secondary_npis(path)
            self.assertEqual(npi_set, {"1234567890"})
            secondary = list(importer.iter_secondary_location_rows(path, {"1234567890": provider}, "batch"))
        self.assertEqual(len(secondary), 2)
        self.assertEqual({item["city"] for item in secondary}, {"Frisco", "Dallas"})
        self.assertTrue(all(item["source_name"] == importer.SECONDARY_LOCATION_SOURCE for item in secondary))
        self.assertTrue(all(item["license_status"] == "not_checked" for item in secondary))
        self.assertTrue(all(item["npi"] == "1234567890" for item in secondary))
        self.assertEqual(len({item["id"] for item in secondary}), 2)

    def test_deactivated_npi_secondary_offices_are_inactive_too(self):
        location = {
            "NPI": "1234567890",
            "Provider Secondary Practice Location Address- Address Line 1": "10 Market St",
            "Provider Secondary Practice Location Address - City Name": "Dallas",
            "Provider Secondary Practice Location Address - State Name": "TX",
            "Provider Secondary Practice Location Address - Postal Code": "75201",
        }
        deactivated_provider = importer.normalize_nppes_row(
            dict(self.row, **{"NPI Deactivation Date": "2026-12-01"}),
            "batch",
            allow_out_of_state=True,
        )
        result = importer.normalize_secondary_location_row(location, deactivated_provider, "batch")
        self.assertIsNotNone(result)
        self.assertFalse(result["is_active"])
        self.assertEqual(result["listing_status"], "npi_deactivated")
        self.assertEqual(result["npi_status"], "deactivated")
        self.assertIn("NPI is deactivated", result["status"])

    def test_monthly_nppes_import_upserts_primary_and_secondary_texas_locations(self):
        main = io.StringIO()
        main_writer = csv.DictWriter(main, fieldnames=list(self.row.keys()))
        main_writer.writeheader()
        main_writer.writerow(self.row)

        location_fields = [
            "NPI",
            "Provider Secondary Practice Location Address- Address Line 1",
            "Provider Secondary Practice Location Address- Address Line 2",
            "Provider Secondary Practice Location Address - City Name",
            "Provider Secondary Practice Location Address - State Name",
            "Provider Secondary Practice Location Address - Postal Code",
            "Provider Secondary Practice Location Address - Telephone Number",
        ]
        locations = io.StringIO()
        location_writer = csv.DictWriter(locations, fieldnames=location_fields)
        location_writer.writeheader()
        location_writer.writerow({
            "NPI": "1234567890",
            location_fields[1]: "10 Market St",
            location_fields[2]: "Suite 4",
            location_fields[3]: "Dallas",
            location_fields[4]: "TX",
            location_fields[5]: "75201",
            location_fields[6]: "2145550200",
        })

        with tempfile.TemporaryDirectory() as temp:
            archive_path = Path(temp) / "monthly.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("npidata_pfile_20261201-20261231.csv", main.getvalue())
                archive.writestr("pl_pfile_20261201-20261231.csv", locations.getvalue())
                archive.writestr("pl_pfile_20261201-20261231_FileHeader.csv", "header\n")
            db = FakeDB()
            session = FakeSession({})
            with patch.object(importer, "MIN_MONTHLY_TEXAS_NPPES_RECORDS", 1), \
                 patch.object(importer, "discover_cms_files", return_value={"monthly": "https://cms.gov/monthly.zip", "weekly": "", "deactivation": ""}), \
                 patch.object(importer, "download_to_temp", return_value=archive_path):
                count = importer.import_nppes(db, session, "monthly")

        self.assertEqual(count, 2)
        imported = [row for _table, rows in db.upserts for row in rows]
        self.assertEqual({row["city"] for row in imported}, {"Frisco", "Dallas"})
        self.assertIn("finalize_nppes_import", [name for name, _payload in db.rpcs])
        self.assertIn("finalize_named_source_import", [name for name, _payload in db.rpcs])
        self.assertTrue(any(row["source_name"] == importer.SECONDARY_LOCATION_SOURCE for row in imported))

    def test_weekly_nppes_update_preserves_texas_secondary_office_when_primary_moves_out_of_state(self):
        weekly_row = dict(self.row, **{
            "Provider Business Practice Location Address State Name": "OK",
            "Provider Business Practice Location Address City Name": "Tulsa",
            "Provider First Line Business Practice Location Address": "1 Oklahoma Ave",
            "Provider Business Practice Location Address Postal Code": "74101",
        })
        main = io.StringIO()
        writer = csv.DictWriter(main, fieldnames=list(weekly_row.keys()))
        writer.writeheader(); writer.writerow(weekly_row)
        location_fields = [
            "NPI",
            "Provider Secondary Practice Location Address- Address Line 1",
            "Provider Secondary Practice Location Address - City Name",
            "Provider Secondary Practice Location Address - State Name",
            "Provider Secondary Practice Location Address - Postal Code",
        ]
        locations = io.StringIO()
        location_writer = csv.DictWriter(locations, fieldnames=location_fields)
        location_writer.writeheader()
        location_writer.writerow({
            "NPI": "1234567890", location_fields[1]: "10 Texas Plaza",
            location_fields[2]: "Frisco", location_fields[3]: "TX", location_fields[4]: "75034",
        })
        with tempfile.TemporaryDirectory() as temp:
            archive_path = Path(temp) / "weekly.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("npidata_pfile_20261221-20261227.csv", main.getvalue())
                archive.writestr("pl_pfile_20261221-20261227.csv", locations.getvalue())
            db = FakeDB()
            with patch.object(importer, "discover_cms_files", return_value={"monthly": "", "weekly": "https://cms.gov/weekly.zip", "deactivation": ""}), \
                 patch.object(importer, "download_to_temp", return_value=archive_path):
                count = importer.import_nppes(db, FakeSession({}), "weekly")
        imported = [row for _table, rows in db.upserts for row in rows]
        self.assertEqual(count, 2)
        primary = next(row for row in imported if row["id"] == "npi-1234567890")
        secondary = next(row for row in imported if row["source_name"] == importer.SECONDARY_LOCATION_SOURCE)
        self.assertEqual(primary["state"], "OK")
        self.assertFalse(primary["is_active"])
        self.assertEqual(secondary["city"], "Frisco")
        self.assertEqual(secondary["state"], "TX")
        self.assertTrue(secondary["is_active"])
        self.assertNotIn("finalize_nppes_import", [name for name, _payload in db.rpcs])

    def test_monthly_nppes_import_does_not_reconcile_truncated_snapshot(self):
        main = io.StringIO()
        writer = csv.DictWriter(main, fieldnames=list(self.row.keys()))
        writer.writeheader()  # Simulate a truncated/empty provider file.
        locations = io.StringIO()
        location_fields = ["NPI", "Provider Secondary Practice Location Address- Address Line 1", "Provider Secondary Practice Location Address - City Name", "Provider Secondary Practice Location Address - State Name", "Provider Secondary Practice Location Address - Postal Code"]
        location_writer = csv.DictWriter(locations, fieldnames=location_fields)
        location_writer.writeheader()
        with tempfile.TemporaryDirectory() as temp:
            archive_path = Path(temp) / "truncated.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("npidata_pfile_20261201-20261231.csv", main.getvalue())
                archive.writestr("pl_pfile_20261201-20261231.csv", locations.getvalue())
            db = FakeDB()
            with patch.object(importer, "discover_cms_files", return_value={"monthly": "https://cms.gov/monthly.zip", "weekly": "", "deactivation": ""}), \
                 patch.object(importer, "download_to_temp", return_value=archive_path):
                with self.assertRaisesRegex(RuntimeError, "expected at least"):
                    importer.import_nppes(db, FakeSession({}), "monthly")
        self.assertNotIn("finalize_nppes_import", [name for name, _payload in db.rpcs])
        self.assertTrue(any(path == "directory_sync_runs" for path, _ in db.logs))

    def test_practice_location_reader_fails_if_reference_file_missing(self):
        data = io.StringIO()
        writer = csv.DictWriter(data, fieldnames=list(self.row.keys()))
        writer.writeheader()
        writer.writerow(self.row)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cms.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("npidata_pfile_fixture.csv", data.getvalue())
            with self.assertRaisesRegex(ValueError, "pl_pfile_"):
                importer.collect_texas_secondary_npis(path)

    def test_discover_cms_latest_files(self):
        html = '''<a href="https://download.cms.gov/nppes/full_V2.zip">NPPES Data Dissemination V.2 (December 2026)</a>
                  <a href="https://download.cms.gov/nppes/deactivation_V2.zip">NPPES Data Dissemination V.2 - Monthly Deactivation Update - Dec 2026</a>
                  <a href="https://download.cms.gov/nppes/week1_V2.zip">NPPES Data Dissemination V.2 - Weekly Update - older</a>
                  <a href="https://download.cms.gov/nppes/week2_V2.zip">NPPES Data Dissemination V.2 - Weekly Update - newer</a>'''
        files = importer.discover_cms_files(FakeSession({importer.CMS_FILES_PAGE: FakeResponse(html)}))
        self.assertTrue(files["monthly"].endswith("full_V2.zip"))
        self.assertTrue(files["deactivation"].endswith("deactivation_V2.zip"))
        self.assertTrue(files["weekly"].endswith("week2_V2.zip"))

    def test_discover_cms_weekly_file_uses_latest_date_range_not_page_order(self):
        html = """<a href="https://download.cms.gov/nppes/week_new_V2.zip">NPPES Data Dissemination V.2 - Weekly Update - 122126_122726</a>
                  <a href="https://download.cms.gov/nppes/week_old_V2.zip">NPPES Data Dissemination V.2 - Weekly Update - 121426_122026</a>"""
        files = importer.discover_cms_files(FakeSession({importer.CMS_FILES_PAGE: FakeResponse(html)}))
        self.assertTrue(files["weekly"].endswith("week_new_V2.zip"))

    def test_hhsc_sources_do_not_duplicate_combined_hospital_directory(self):
        titles = [title for title, _url in importer.HHSC_SOURCES]
        urls = [url for _title, url in importer.HHSC_SOURCES]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertIn("General and Special Hospitals", titles)
        self.assertNotIn("General Hospitals", titles)
        self.assertNotIn("Special Hospitals", titles)

    def test_hhsc_xlsx_parser(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Facility Name", "Street Address", "City", "ZIP", "Phone", "License Number", "License Status", "Website"])
        sheet.append(["Texas Test Hospital", "1 Health Way", "Austin", "78701", "5125550100", "H1234", "Active", "https://hospital.example"])
        buffer = io.BytesIO(); workbook.save(buffer); workbook.close()
        page_url = "https://hhs.texas.gov/example"
        file_url = "https://hhs.texas.gov/files/directory.xlsx"
        html = f'<a href="{file_url}">Directory of hospitals (Excel)</a>'
        session = FakeSession({page_url: FakeResponse(html), file_url: FakeResponse(content=buffer.getvalue())})
        rows = list(importer.iter_hhsc_source(session, "General Hospitals", page_url, "batch"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Texas Test Hospital")
        self.assertEqual(rows[0]["city"], "Austin")
        self.assertEqual(rows[0]["license_status"], "Active")
        self.assertEqual(rows[0]["source_name"], "Texas HHSC - General Hospitals")

    def test_hhsc_import_skips_closure_workbook_in_active_facility_directory(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Facility Name", "Street Address", "City", "ZIP"])
        sheet.append(["Active Texas Nursing Facility", "1 Care Way", "Frisco", "75034"])
        buffer = io.BytesIO(); workbook.save(buffer); workbook.close()
        page_url = "https://hhs.texas.gov/nursing"
        active_url = "https://hhs.texas.gov/files/nursing-facilities.xlsx"
        closure_url = "https://hhs.texas.gov/files/nursing-facility-closures.xlsx"
        html = (
            f'<a href="{active_url}">Directory of Texas nursing facilities (Excel)</a>'
            f'<a href="{closure_url}">Texas nursing facilities closures (Excel)</a>'
        )
        session = FakeSession({
            page_url: FakeResponse(html),
            active_url: FakeResponse(content=buffer.getvalue()),
            # A request here would prove the closure workbook was not filtered.
            closure_url: RuntimeError("closure workbook must not be fetched as active facilities"),
        })
        rows = list(importer.iter_hhsc_source(session, "Nursing Facilities", page_url, "batch"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Active Texas Nursing Facility")
        self.assertIn(active_url, session.calls)
        self.assertNotIn(closure_url, session.calls)
        self.assertTrue(rows[0]["is_active"])

    def test_hhsc_import_fails_when_page_has_no_parseable_workbook(self):
        db = FakeDB()
        page_url = "https://hhs.texas.gov/empty"
        session = FakeSession({page_url: FakeResponse("<html><body>No directory workbook currently linked.</body></html>")})
        with patch.object(importer, "HHSC_SOURCES", [("Empty source", page_url)]):
            with self.assertRaisesRegex(RuntimeError, "One or more HHSC directory sources failed"):
                importer.import_hhsc(db, session)
        self.assertEqual(db.rpcs, [])
        self.assertTrue(any(path == "directory_sync_runs" for path, _ in db.logs))

    def test_deactivation_notices_update_only_known_texas_records(self):
        db = FakeDB()
        changed = importer.deactivate_existing_nppes_records(db, ["1234567890", "bad", "1234567890", "0987654321"], "batch")
        self.assertEqual(changed, 2)
        self.assertEqual(len(db.rpcs), 1)
        self.assertEqual(db.rpcs[0][0], "deactivate_nppes_providers")
        self.assertEqual(db.rpcs[0][1]["p_npis"], ["1234567890", "0987654321"])
        self.assertEqual(db.upserts, [])

    def test_missing_nppes_state_is_not_treated_as_out_of_state(self):
        row = dict(self.row)
        row["Provider Business Practice Location Address State Name"] = ""
        self.assertIsNone(importer.normalize_nppes_row(row, "b", allow_out_of_state=True))

    def test_hrsa_texas_health_centers_are_imported(self):
        response = FakeResponse(payload={"features": [{"attributes": {
            "OBJECTID": 7, "SITE_NM": "North Texas Community Health", "SITE_ADDRESS": "10 Clinic Way",
            "SITE_ZIP_CD": "75034", "SITE_CITY": "Frisco", "SITE_STATE_ABBR": "TX",
            "HCC_TYP_DESC": "FQHC Service Delivery Site"
        }}]})
        db = FakeDB()
        count = importer.import_hrsa_health_centers(db, FakeSession({importer.HRSA_LAYER_QUERY: response}))
        self.assertEqual(count, 1)
        self.assertEqual(db.upserts[0][1][0]["id"], "hrsa-site-7")
        self.assertEqual(db.rpcs[0][0], "finalize_named_source_import")

    def test_dshs_import_only_accepts_public_health_medical_departments(self):
        html = "<a href='https://amarillo.gov/health'>Amarillo Public Health</a>" \
               "<p>1000 Martin Rd., Amarillo, Texas 79107</p><p>806-378-6300</p>" \
               "<h3>Hours of Operation</h3>" \
               "<a href='https://example.gov/env'>Addison (City of) Environmental Health</a>" \
               "<p>16801 Westgrove Dr., Addison, Texas 75001</p><p>972-450-7000</p>"
        db = FakeDB()
        count = importer.import_dshs_local_health_departments(db, FakeSession({importer.DSHS_LOCAL_HEALTH_PAGE: FakeResponse(text=html)}))
        self.assertEqual(count, 1)
        row = db.upserts[0][1][0]
        self.assertEqual(row["city"], "Amarillo")
        self.assertEqual(row["address"], "1000 Martin Rd.")
        self.assertEqual(row["phone"], "806-378-6300")

    def test_hhsc_import_fails_workflow_when_official_source_fails(self):
        db = FakeDB()
        with patch.object(importer, "HHSC_SOURCES", [("Broken source", "https://hhs.texas.gov/broken")]):
            with self.assertRaises(RuntimeError):
                importer.import_hhsc(db, FakeSession({"https://hhs.texas.gov/broken": RuntimeError("source down")}))


    def test_new_supabase_secret_key_uses_apikey_header_only(self):
        session = CaptureHTTPSession()
        db = importer.SupabaseRest("https://demo.supabase.co", "sb_secret_example", session)
        db.request("clinics", "GET")
        headers = session.calls[-1][2]["headers"]
        self.assertEqual(headers["apikey"], "sb_secret_example")
        self.assertNotIn("Authorization", headers)

    def test_legacy_service_role_jwt_keeps_bearer_compatibility(self):
        session = CaptureHTTPSession()
        legacy = "eyJhbGciOiJub25lIn0.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.sig"
        db = importer.SupabaseRest("https://demo.supabase.co", legacy, session)
        db.request("clinics", "GET")
        headers = session.calls[-1][2]["headers"]
        self.assertEqual(headers["Authorization"], f"Bearer {legacy}")

    def test_reviewed_feed_import_supports_new_secret_key_header(self):
        with patch.object(verified.requests, "post", return_value=FakeHTTPResponse()) as post:
            verified.rest_upsert("clinics", [{"id":"example"}], "https://demo.supabase.co", "sb_secret_example", "id")
            headers = post.call_args.kwargs["headers"]
            self.assertEqual(headers["apikey"], "sb_secret_example")
            self.assertNotIn("Authorization", headers)

    def test_non_https_sources_rejected(self):
        self.assertEqual(importer.safe_https("http://example.com"), "")
        self.assertEqual(importer.safe_https("https://example.com/a"), "https://example.com/a")
        with self.assertRaises(ValueError):
            verified.validate_date("2026-12-29")

    def test_verified_insurance_rows_require_explicit_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "network.csv"
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=["clinic_id","payer_name","plan_name","network_status","verified_at","verification_source_url"])
                writer.writeheader(); writer.writerow({"clinic_id":"npi-1234567890","payer_name":"Example Health","plan_name":"PPO Gold","network_status":"in_network","verified_at":"2026-12-29T12:00:00Z","verification_source_url":"https://insurer.example/provider-search"})
            with patch.object(verified, "rest_upsert") as rest:
                verified.import_insurance(str(path), "https://demo.supabase.co", "secret")
                self.assertEqual(rest.call_args.args[0], "clinic_insurance_networks")
                self.assertEqual(rest.call_args.args[1][0]["network_status"], "in_network")
            path.write_text("clinic_id,payer_name,plan_name,network_status,verified_at,verification_source_url\nnpi-123,Example,PPO,in_network,2026-12-29T12:00:00Z,http://not-secure.example\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verified.import_insurance(str(path), "https://demo.supabase.co", "secret")

    def test_verified_booking_rows_require_https_links(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "booking.csv"
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=["clinic_id","booking_url","source_url","provider_name","verified_at"])
                writer.writeheader(); writer.writerow({"clinic_id":"npi-1234567890","booking_url":"https://booking.example/clinic","source_url":"https://clinic.example/appointments","provider_name":"Clinic","verified_at":"2026-12-29T12:00:00Z"})
            with patch.object(verified, "rest_upsert") as rest:
                verified.import_appointments(str(path), "https://demo.supabase.co", "secret")
                self.assertEqual(rest.call_args.args[0], "clinic_appointment_links")
            path.write_text("clinic_id,booking_url,source_url,provider_name,verified_at\nnpi-123,http://bad.example,http://bad.example,Clinic,2026-12-29T12:00:00Z\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verified.import_appointments(str(path), "https://demo.supabase.co", "secret")

if __name__ == "__main__":
    unittest.main(verbosity=2)
