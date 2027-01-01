#!/usr/bin/env python3
"""Import Texas public provider/facility records into Supabase.

CMS NPPES bulk ZIPs are streamed from the archive; the multi-GB CSV is not
extracted to disk. The importer never deletes listings just because they are
missing from a later snapshot: they are marked needs_review instead.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
CMS_FILES_PAGE = "https://download.cms.gov/nppes/NPI_Files.html"
HRSA_LAYER_QUERY = "https://gisportal.hrsa.gov/server/rest/services/udsmapper/HealthCenterLocations/MapServer/1/query"
DSHS_LOCAL_HEALTH_PAGE = "https://www.dshs.texas.gov/services-near-you"
HEADERS = {"User-Agent": "DoctorFinderTexasDirectory/1.0 (+public-data-index; contact via repository issues)"}
TAXONOMY_LABELS = {
    "207Q00000X": "Family Medicine", "207R00000X": "Internal Medicine",
    "208000000X": "Pediatrics", "208D00000X": "General Practice",
    "207V00000X": "Obstetrics & Gynecology", "207N00000X": "Dermatology",
    "207RC0000X": "Cardiology", "207X00000X": "Orthopedic Surgery",
    "207P00000X": "Emergency Medicine", "2084P0800X": "Psychiatry",
    "122300000X": "Dentistry", "363L00000X": "Nurse Practitioner",
    "363A00000X": "Physician Assistant", "152W00000X": "Optometry",
    "111N00000X": "Chiropractic", "225100000X": "Physical Therapy",
    "225X00000X": "Occupational Therapy", "207QG0300X": "Geriatric Medicine",
    "207T00000X": "Neurological Surgery", "207Y00000X": "Otolaryngology",
    "207ZP0102X": "Anesthesiology", "2085R0202X": "Diagnostic Radiology",
    "2084N0400X": "Neurology", "208600000X": "Surgery",
    "333600000X": "Pharmacy", "261Q00000X": "Clinic / Center",
    "261QP2300X": "Primary Care Clinic", "261QU0200X": "Urgent Care Clinic",
    "261QM0801X": "Mental Health Clinic", "261QR0200X": "Radiology Clinic",
    "273R00000X": "Psychiatric Hospital", "282N00000X": "General Acute Care Hospital",
    "282E00000X": "Long-Term Care Hospital", "282J00000X": "Rehabilitation Hospital",
    "282NC0060X": "Children's Hospital", "282NR1301X": "Critical Access Hospital",
    "282NW0100X": "Rural General Acute Care Hospital", "282NC2000X": "Children's Hospital",
    "286500000X": "Military Hospital", "287300000X": "Psychiatric Hospital",
    "273Y00000X": "Rehabilitation Unit", "291U00000X": "Clinical Medical Laboratory",
    "332B00000X": "Durable Medical Equipment", "332H00000X": "Home Health",
    "324500000X": "Hospice", "313M00000X": "Nursing Facility",
}

HHSC_SOURCES = [
    ("General and Special Hospitals", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/hospitals-general-hospitals"),
    ("Ambulatory Surgical Centers", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/ambulatory-surgical-centers"),
    ("Birthing Centers", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/birthing-centers"),
    ("Freestanding Emergency Medical Care Facilities", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/freestanding-emergency-medical-care-facilities"),
    ("Nursing Facilities", "https://www.hhs.texas.gov/providers/long-term-care-providers/nursing-facilities-nf"),
    ("End Stage Renal Disease Facilities", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/end-stage-renal-disease-facilities"),
    ("Private Psychiatric Hospitals and Crisis Stabilization Units", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/hospitals-private-psychiatric-hospitals-crisis-stabilization-units"),
    ("Special Care Facilities", "https://www.hhs.texas.gov/providers/health-care-facilities-regulation/special-care-facilities"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:36] or "source"


def safe_https(url: str) -> str:
    from urllib.parse import urlparse
    parsed = urlparse(url or "")
    return url if parsed.scheme == "https" and parsed.netloc else ""


def discover_cms_files(session: requests.Session) -> Dict[str, str]:
    response = session.get(CMS_FILES_PAGE, timeout=(20, 90))
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    weekly, monthly, deactivation = [], None, None
    for anchor in soup.select("a[href]"):
        text = " ".join(anchor.get_text(" ", strip=True).split())
        href = urljoin(CMS_FILES_PAGE, anchor.get("href", ""))
        if not href.lower().endswith(".zip"):
            continue
        if "Weekly Update" in text:
            range_match = re.search(r"(?<!\d)(\d{6})_(\d{6})(?!\d)", f"{text} {href}")
            end_date = None
            if range_match:
                try:
                    end_date = datetime.strptime(range_match.group(2), "%m%d%y").date()
                except ValueError:
                    end_date = None
            weekly.append((end_date, len(weekly), href))
        elif "Monthly Deactivation Update" in text:
            deactivation = href
        elif "NPPES Data Dissemination V.2" in text and "Weekly" not in text:
            monthly = href
    dated_weekly = [item for item in weekly if item[0] is not None]
    selected_weekly = max(dated_weekly, key=lambda item: (item[0], item[1]))[2] if dated_weekly else (weekly[-1][2] if weekly else "")
    return {"monthly": monthly or "", "deactivation": deactivation or "", "weekly": selected_weekly}


def download_to_temp(session: requests.Session, url: str) -> Path:
    if not safe_https(url):
        raise ValueError(f"Refusing a non-HTTPS CMS archive URL: {url}")
    fd, name = tempfile.mkstemp(prefix="doctor-finder-cms-", suffix=".zip")
    os.close(fd)
    path = Path(name)
    try:
        with session.get(url, stream=True, timeout=(30, 240)) as response:
            response.raise_for_status()
            with path.open("wb") as output:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        output.write(chunk)
        if not zipfile.is_zipfile(path):
            raise ValueError("CMS download did not produce a valid ZIP archive.")
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def csv_member(zf: zipfile.ZipFile, prefixes: tuple[str, ...], strict: bool = False) -> str:
    candidates = [
        info for info in zf.infolist()
        if Path(info.filename).name.lower().endswith(".csv")
        and Path(info.filename).name.lower().startswith(prefixes)
        and "fileheader" not in Path(info.filename).name.lower()
    ]
    if not candidates and not strict:
        candidates = [
            info for info in zf.infolist()
            if Path(info.filename).name.lower().endswith(".csv")
            and "fileheader" not in info.filename.lower()
            and "header" not in info.filename.lower()
        ]
    if not candidates:
        expected = ", ".join(prefixes)
        raise ValueError(f"No CMS CSV matching expected filename prefix(es): {expected}.")
    candidates.sort(key=lambda item: item.file_size, reverse=True)
    return candidates[0].filename


def iter_csv_zip(path: Path, prefixes: tuple[str, ...], strict: bool = False) -> Iterator[Dict[str, str]]:
    with zipfile.ZipFile(path) as zf:
        member = csv_member(zf, prefixes, strict=strict)
        with zf.open(member, "r") as binary:
            text = io.TextIOWrapper(binary, encoding="utf-8-sig", errors="replace", newline="")
            reader = csv.DictReader(text)
            for row in reader:
                yield row


def first(row: Dict[str, str], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def taxonomy_from_row(row: Dict[str, str]) -> str:
    codes = []
    for i in range(1, 16):
        code = first(row, f"Healthcare Provider Taxonomy Code_{i}", f"Healthcare Provider Taxonomy Code {i}")
        if code:
            codes.append((code, first(row, f"Healthcare Provider Primary Taxonomy Switch_{i}") == "Y"))
    if not codes:
        return ""
    return next((code for code, primary in codes if primary), codes[0][0])


SECONDARY_LOCATION_SOURCE = "CMS NPPES Secondary Practice Locations"
MIN_MONTHLY_TEXAS_NPPES_RECORDS = 1000
SECONDARY_LOCATION_STATE_KEYS = (
    "Provider Secondary Practice Location Address - State Name",
    "Provider Secondary Practice Location Address- State Name",
    "Provider Secondary Practice Location Address State Name",
)
SECONDARY_LOCATION_CITY_KEYS = (
    "Provider Secondary Practice Location Address - City Name",
    "Provider Secondary Practice Location Address- City Name",
    "Provider Secondary Practice Location Address City Name",
)
SECONDARY_LOCATION_LINE1_KEYS = (
    "Provider Secondary Practice Location Address- Address Line 1",
    "Provider Secondary Practice Location Address - Address Line 1",
    "Provider Secondary Practice Location Address Line 1",
)
SECONDARY_LOCATION_LINE2_KEYS = (
    "Provider Secondary Practice Location Address- Address Line 2",
    "Provider Secondary Practice Location Address - Address Line 2",
    "Provider Secondary Practice Location Address Line 2",
)
SECONDARY_LOCATION_POSTAL_KEYS = (
    "Provider Secondary Practice Location Address - Postal Code",
    "Provider Secondary Practice Location Address- Postal Code",
    "Provider Secondary Practice Location Address Postal Code",
)
SECONDARY_LOCATION_PHONE_KEYS = (
    "Provider Secondary Practice Location Address - Telephone Number",
    "Provider Secondary Practice Location Address- Telephone Number",
    "Provider Secondary Practice Location Address Telephone Number",
)


def collect_texas_secondary_npis(path: Path) -> set[str]:
    npis: set[str] = set()
    rows_seen = 0
    for row in iter_csv_zip(path, ("pl_pfile_",), strict=True):
        rows_seen += 1
        npi = first(row, "NPI")
        state = first(row, *SECONDARY_LOCATION_STATE_KEYS).upper()
        if re.fullmatch(r"\d{10}", npi) and state == "TX":
            npis.add(npi)
    if rows_seen == 0:
        print("CMS NPPES practice-location reference file contains no rows.", file=sys.stderr)
    return npis


def normalize_secondary_location_row(row: Dict[str, str], provider: Dict, batch_id: str) -> Optional[Dict]:
    npi = first(row, "NPI")
    state = first(row, *SECONDARY_LOCATION_STATE_KEYS).upper()
    if not re.fullmatch(r"\d{10}", npi) or state != "TX" or not provider:
        return None
    line1 = first(row, *SECONDARY_LOCATION_LINE1_KEYS)
    line2 = first(row, *SECONDARY_LOCATION_LINE2_KEYS)
    address = ", ".join(part for part in (line1, line2) if part)
    city = first(row, *SECONDARY_LOCATION_CITY_KEYS)
    postal = first(row, *SECONDARY_LOCATION_POSTAL_KEYS)
    phone = first(row, *SECONDARY_LOCATION_PHONE_KEYS)
    if not address or not city:
        return None
    canonical = lambda value: re.sub(r"[^a-z0-9]", "", (value or "").casefold())
    if (
        canonical(address) == canonical(provider.get("address"))
        and canonical(city) == canonical(provider.get("city"))
        and canonical(postal)[:5] == canonical(provider.get("postal_code"))[:5]
    ):
        return None
    fingerprint = hashlib.sha256("|".join((npi, address, city, postal)).casefold().encode("utf-8")).hexdigest()[:18]
    provider_deactivated = provider.get("npi_status") == "deactivated"
    return {
        "id": f"npi-{npi}-loc-{fingerprint}",
        "npi": npi,
        "entity_type": provider.get("entity_type", "individual"),
        "name": provider.get("name", "Healthcare provider")[:180],
        "category": provider.get("category", "Healthcare provider")[:120],
        "primary_taxonomy": provider.get("primary_taxonomy", ""),
        "city": city[:90],
        "state": "TX",
        "postal_code": postal[:12],
        "address": address[:250],
        "phone": phone[:40],
        "website": "",
        "source_url": f"https://npiregistry.cms.hhs.gov/provider-view/{npi}",
        "source_name": SECONDARY_LOCATION_SOURCE,
        "status": "NPI is deactivated in CMS; this additional office is not currently active" if provider_deactivated else "Secondary practice location listed in CMS NPPES; confirm current operations and state licensing",
        "listing_status": "npi_deactivated" if provider_deactivated else "public_record",
        "npi_status": provider.get("npi_status", "listed_in_nppes"),
        "license_status": "not_checked",
        "source_status": "secondary_practice_location_reference_file",
        "updated_at": utc_now(),
        "last_seen_batch": batch_id,
        "is_active": not provider_deactivated,
    }


def iter_secondary_location_rows(path: Path, provider_by_npi: Dict[str, Dict], batch_id: str) -> Iterator[Dict]:
    for row in iter_csv_zip(path, ("pl_pfile_",), strict=True):
        npi = first(row, "NPI")
        normalized = normalize_secondary_location_row(row, provider_by_npi.get(npi), batch_id)
        if normalized:
            yield normalized


def normalize_nppes_row(row: Dict[str, str], batch_id: str, allow_out_of_state: bool = False) -> Optional[Dict]:
    npi = first(row, "NPI")
    if not re.fullmatch(r"\d{10}", npi):
        return None
    entity = first(row, "Entity Type Code")
    if entity not in {"1", "2"}:
        return None
    state = first(row, "Provider Business Practice Location Address State Name").upper()
    if not state:
        return None
    if state != "TX" and not allow_out_of_state:
        return None
    organization = first(row, "Provider Organization Name (Legal Business Name)")
    if entity == "2":
        name = organization
    else:
        first_name = first(row, "Provider First Name")
        middle = first(row, "Provider Middle Name")
        last_name = first(row, "Provider Last Name (Legal Name)")
        credential = first(row, "Provider Credential Text")
        name = " ".join(part for part in (first_name, middle, last_name) if part)
        if credential:
            name = f"{name}, {credential}"
    if not name.strip():
        return None
    taxonomy = taxonomy_from_row(row)
    category = TAXONOMY_LABELS.get(taxonomy, "Healthcare organization" if entity == "2" else "Healthcare provider")
    line1 = first(row, "Provider First Line Business Practice Location Address")
    line2 = first(row, "Provider Second Line Business Practice Location Address")
    address = ", ".join(part for part in (line1, line2) if part)
    city = first(row, "Provider Business Practice Location Address City Name")
    postal = first(row, "Provider Business Practice Location Address Postal Code")
    phone = first(row, "Provider Business Practice Location Address Telephone Number")
    deactivation = first(row, "NPI Deactivation Date")
    reactivation = first(row, "NPI Reactivation Date")
    inactive = bool(deactivation and not reactivation)
    listing_status = "npi_deactivated" if inactive else "public_record"
    return {
        "id": f"npi-{npi}", "npi": npi, "entity_type": "organization" if entity == "2" else "individual",
        "name": name[:180], "category": category, "primary_taxonomy": taxonomy,
        "city": city[:90], "state": state, "postal_code": postal[:12], "address": address[:250],
        "phone": phone[:40], "website": "", "source_url": f"https://npiregistry.cms.hhs.gov/provider-view/{npi}",
        "source_name": "CMS NPPES",
        "status": "NPI deactivated in CMS; this listing is not currently active" if inactive else "NPI record — state license and current operations not confirmed",
        "listing_status": listing_status, "npi_status": "deactivated" if inactive else "listed_in_nppes",
        "license_status": "not_checked", "source_status": "current_full_or_weekly_nppes_record",
        "updated_at": utc_now(), "last_seen_batch": batch_id, "is_active": not inactive,
    }


def iter_hhsc_source(session: requests.Session, title: str, page_url: str, batch_id: str) -> Iterator[Dict]:
    # The General and Special Hospitals directory has a stable direct Excel
    # download. Fetch it directly so a 403 on the HHSC HTML page does not block
    # this source. Other HHSC categories continue using their existing page-link
    # discovery below.
    if title == "Ambulatory Surgical Centers":
        workbook_path = (
            Path(__file__).resolve().parent.parent
            / "directory-ambulatory-surgical-centers.xlsx"
        )

        if not workbook_path.is_file():
            raise FileNotFoundError(
                f"HHSC ambulatory surgical centers workbook not found: {workbook_path}"
            )

        workbook = load_workbook(
            workbook_path, read_only=True, data_only=True
        )
        try:
            sheet = workbook[workbook.sheetnames[0]]
            rows = sheet.iter_rows(values_only=True)

            header_map = None
            for row_index, values in enumerate(rows):
                normalized = [
                    re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
                    for value in values
                ]
                if {
                    "name", "licensenumber", "address",
                    "city", "zip", "phone"
                }.issubset(set(normalized)):
                    header_map = {
                        header: index
                        for index, header in enumerate(normalized)
                        if header
                    }
                    break
                if row_index >= 12:
                    break

            if header_map is None:
                raise ValueError(
                    "Could not identify required headers in the HHSC "
                    "ambulatory surgical centers workbook."
                )

            def value_at(values, column):
                index = header_map.get(column)
                if index is None or index >= len(values):
                    return ""
                value = values[index]
                if value is None:
                    return ""
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                return str(value).strip()

            source_name = "Texas HHSC - Ambulatory Surgical Centers"
            imported = 0

            for values in rows:
                name = value_at(values, "name")
                if not name:
                    continue

                license_number = value_at(values, "licensenumber")
                address = value_at(values, "address")
                city = value_at(values, "city")
                state = value_at(values, "state") or "TX"
                postal = value_at(values, "zip")
                phone = value_at(values, "phone")
                ccn = value_at(values, "ccnnumber")

                identity = "|".join((
                    license_number,
                    name.casefold(),
                    address.casefold(),
                    city.casefold(),
                    postal,
                ))
                fingerprint = hashlib.sha256(
                    identity.encode("utf-8")
                ).hexdigest()[:18]

                yield {
                    "id": f"hhsc-asc-{fingerprint}",
                    "npi": "",
                    "entity_type": "facility",
                    "name": name[:180],
                    "category": "Ambulatory Surgical Center",
                    "primary_taxonomy": "",
                    "city": city[:90],
                    "state": state[:2].upper(),
                    "postal_code": postal[:12],
                    "address": address[:250],
                    "phone": phone[:40],
                    "website": "",
                    "source_url": page_url,
                    "source_name": source_name,
                    "status": (
                        "Listed in Texas HHSC Ambulatory Surgical Centers "
                        "directory; current license status must be verified "
                        "through the Texas public license search"
                    ),
                    "listing_status": "public_record",
                    "npi_status": "not_applicable",
                    "license_status": "not_verified",
                    "source_status": f"license={license_number};ccn={ccn}"[:100],
                    "updated_at": utc_now(),
                    "last_seen_batch": batch_id,
                    "is_active": True,
                }
                imported += 1

            if imported == 0:
                raise ValueError(
                    "HHSC ambulatory surgical centers workbook "
                    "contained no records."
                )

            print(
                f"HHSC Ambulatory Surgical Centers: "
                f"parsed {imported:,} workbook rows"
            )
        finally:
            workbook.close()
        return
        
    if title == "Birthing Centers":
        workbook_path = (
            Path(__file__).resolve().parent.parent
            / "birthing-center-directory.xlsx"
        )

        if not workbook_path.is_file():
            raise FileNotFoundError(
                f"HHSC birthing centers workbook not found: {workbook_path}"
            )

        workbook = load_workbook(
            workbook_path, read_only=True, data_only=True
        )
        try:
            sheet = workbook[workbook.sheetnames[0]]
            rows = sheet.iter_rows(values_only=True)
            header_map = None

            for row_index, values in enumerate(rows):
                normalized = [
                    re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
                    for value in values
                ]
                required = {
                    "name", "licensenumber", "address",
                    "city", "state", "zip", "phone"
                }
                if required.issubset(set(normalized)):
                    header_map = {
                        header: index
                        for index, header in enumerate(normalized)
                        if header
                    }
                    break
                if row_index >= 12:
                    break

            if header_map is None:
                raise ValueError(
                    "Could not identify required headers in the HHSC "
                    "birthing centers workbook."
                )

            def value_at(values, column):
                index = header_map.get(column)
                if index is None or index >= len(values):
                    return ""
                value = values[index]
                if value is None:
                    return ""
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                if hasattr(value, "strftime"):
                    return value.strftime("%Y-%m-%d")
                return str(value).strip()

            source_name = "Texas HHSC - Birthing Centers"
            imported = 0

            for values in rows:
                name = value_at(values, "name")
                if not name:
                    continue

                license_number = value_at(values, "licensenumber")
                expiration = value_at(values, "expirationdate")
                address = value_at(values, "address")
                city = value_at(values, "city")
                state = value_at(values, "state") or "TX"
                postal = value_at(values, "zip")
                phone = value_at(values, "phone")
                services = value_at(values, "services")

                identity = "|".join((
                    license_number,
                    name.casefold(),
                    address.casefold(),
                    city.casefold(),
                    postal,
                ))
                fingerprint = hashlib.sha256(
                    identity.encode("utf-8")
                ).hexdigest()[:18]

                yield {
                    "id": f"hhsc-birthing-{fingerprint}",
                    "npi": "",
                    "entity_type": "facility",
                    "name": name[:180],
                    "category": "Birthing Center",
                    "primary_taxonomy": "",
                    "city": city[:90],
                    "state": state[:2].upper(),
                    "postal_code": postal[:12],
                    "address": address[:250],
                    "phone": phone[:40],
                    "website": "",
                    "source_url": page_url,
                    "source_name": source_name,
                    "status": (
                        "Listed in Texas HHSC Birthing Centers directory; "
                        "current license status must be verified through "
                        "the Texas public license search"
                    ),
                    "listing_status": "public_record",
                    "npi_status": "not_applicable",
                    "license_status": "not_verified",
                    "source_status": (
                        f"license={license_number};"
                        f"expires={expiration};services={services}"
                    )[:100],
                    "updated_at": utc_now(),
                    "last_seen_batch": batch_id,
                    "is_active": True,
                }
                imported += 1

            if imported == 0:
                raise ValueError(
                    "HHSC birthing centers workbook contained no records."
                )

            print(
                f"HHSC Birthing Centers: "
                f"parsed {imported:,} workbook rows"
            )
        finally:
            workbook.close()
        return
        
    if title == "Freestanding Emergency Medical Care Facilities":
        workbook_path = (
            Path(__file__).resolve().parent.parent
            / "femc-directory.xlsx"
        )

        if not workbook_path.is_file():
            raise FileNotFoundError(
                f"HHSC FEMC workbook not found: {workbook_path}"
            )

        workbook = load_workbook(
            workbook_path, read_only=True, data_only=True
        )
        try:
            sheet = workbook[workbook.sheetnames[0]]
            rows = sheet.iter_rows(values_only=True)
            header_map = None

            for row_index, values in enumerate(rows):
                normalized = [
                    re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
                    for value in values
                ]
                required = {
                    "name", "licensenumber", "address",
                    "city", "state", "zip", "phone"
                }
                if required.issubset(set(normalized)):
                    header_map = {
                        header: index
                        for index, header in enumerate(normalized)
                        if header
                    }
                    break
                if row_index >= 12:
                    break

            if header_map is None:
                raise ValueError(
                    "Could not identify required headers in the HHSC "
                    "FEMC workbook."
                )

            def value_at(values, column):
                index = header_map.get(column)
                if index is None or index >= len(values):
                    return ""
                value = values[index]
                if value is None:
                    return ""
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                if hasattr(value, "strftime"):
                    return value.strftime("%Y-%m-%d")
                return str(value).strip()

            source_name = (
                "Texas HHSC - Freestanding Emergency Medical Care Facilities"
            )
            imported = 0

            for values in rows:
                name = value_at(values, "name")
                if not name:
                    continue

                license_number = value_at(values, "licensenumber")
                expiration = value_at(values, "expirationdate")
                address = value_at(values, "address")
                city = value_at(values, "city")
                state = value_at(values, "state") or "TX"
                postal = value_at(values, "zip")
                county = value_at(values, "county")
                phone = value_at(values, "phone")
                profit = value_at(values, "profit")
                accreditation = value_at(values, "accreditation")
                stations = value_at(
                    values, "emergencytreatmentstations"
                )

                identity = "|".join((
                    license_number,
                    name.casefold(),
                    address.casefold(),
                    city.casefold(),
                    postal,
                ))
                fingerprint = hashlib.sha256(
                    identity.encode("utf-8")
                ).hexdigest()[:18]

                yield {
                    "id": f"hhsc-femc-{fingerprint}",
                    "npi": "",
                    "entity_type": "facility",
                    "name": name[:180],
                    "category": (
                        "Freestanding Emergency Medical Care Facility"
                    ),
                    "primary_taxonomy": "",
                    "city": city[:90],
                    "state": state[:2].upper(),
                    "postal_code": postal[:12],
                    "address": address[:250],
                    "phone": phone[:40],
                    "website": "",
                    "source_url": page_url,
                    "source_name": source_name,
                    "status": (
                        "Listed in Texas HHSC Freestanding Emergency "
                        "Medical Care Facilities directory; current "
                        "license status must be verified through the "
                        "Texas public license search"
                    ),
                    "listing_status": "public_record",
                    "npi_status": "not_applicable",
                    "license_status": "not_verified",
                    "source_status": (
                        f"license={license_number};"
                        f"expires={expiration};"
                        f"county={county};"
                        f"profit={profit};"
                        f"accreditation={accreditation};"
                        f"stations={stations}"
                    )[:100],
                    "updated_at": utc_now(),
                    "last_seen_batch": batch_id,
                    "is_active": True,
                }
                imported += 1

            if imported == 0:
                raise ValueError(
                    "HHSC FEMC workbook contained no records."
                )

            print(
                f"HHSC Freestanding Emergency Medical Care Facilities: "
                f"parsed {imported:,} workbook rows"
            )
        finally:
            workbook.close()
        return

    if title == "General and Special Hospitals":
        file_url = (
            "https://www.hhs.texas.gov/sites/default/files/documents/"
            "general-special-hospital-list.xlsx"
        )

        workbook_path = (
            Path(__file__).resolve().parent.parent
            / "general-special-hospital-list (1).xlsx"
        )

        if not workbook_path.is_file():
            raise FileNotFoundError(
                f"HHSC hospital workbook not found: {workbook_path}"
            )

        workbook = load_workbook(
            workbook_path, read_only=True, data_only=True
        )
        try:
            sheet = workbook[workbook.sheetnames[0]]
            rows = sheet.iter_rows(values_only=True)
            header_map = None

            # HHSC's workbook may have a report-date / license-status notice
            # before the actual header row. Find the row by its known columns.
            for row_index, values in enumerate(rows):
                normalized = [
                    re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
                    for value in values
                ]
                if {"name", "licensenumber", "address", "city", "zip", "phone"}.issubset(set(normalized)):
                    header_map = {}
                    for index, header in enumerate(normalized):
                        if header and header not in header_map:
                            header_map[header] = index
                    break
                if row_index >= 12:
                    break

            if header_map is None:
                raise ValueError(
                    "Could not identify NAME, LICENSE_NUMBER, ADDRESS, CITY, ZIP and PHONE headers in the HHSC hospital workbook."
                )

            def value_at(values, column: str) -> str:
                index = header_map.get(column)
                if index is None or index >= len(values):
                    return ""
                value = values[index]
                if value is None:
                    return ""
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                return str(value).strip()

            source_name = "Texas HHSC - General and Special Hospitals"
            imported = 0
            for values in rows:
                name = value_at(values, "name")
                if not name:
                    continue

                license_number = value_at(values, "licensenumber")
                ccn = value_at(values, "ccnnumber")
                address = value_at(values, "address")
                city = value_at(values, "city")
                state = value_at(values, "state") or "TX"
                postal = value_at(values, "zip")
                phone = value_at(values, "phone")
                facility_type = value_at(values, "typeofacility")

                # Include the physical address in the identity. A single
                # license can legitimately cover multiple hospital locations.
                identity = "|".join((
                    license_number,
                    name.casefold(),
                    address.casefold(),
                    city.casefold(),
                    postal,
                ))
                fingerprint = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:18]

                yield {
                    "id": f"hhsc-hospitals-{fingerprint}",
                    "npi": "",
                    "entity_type": "facility",
                    "name": name[:180],
                    "category": facility_type[:120] or "General and Special Hospital",
                    "primary_taxonomy": "",
                    "city": city[:90],
                    "state": state[:2].upper(),
                    "postal_code": postal[:12],
                    "address": address[:250],
                    "phone": phone[:40],
                    "website": "",
                    "source_url": file_url,
                    "source_name": source_name,
                    "status": (
                        "Listed in Texas HHSC General and Special Hospitals directory; "
                        "current license status must be verified through the Texas public license search"
                    ),
                    "listing_status": "public_record",
                    "npi_status": "not_applicable",
                    "license_status": "not_verified",
                    "source_status": f"license={license_number};ccn={ccn}"[:100],
                    "updated_at": utc_now(),
                    "last_seen_batch": batch_id,
                    "is_active": True,
                }
                imported += 1

            if imported == 0:
                raise ValueError("HHSC hospital workbook contained no hospital records.")
            print(f"HHSC General and Special Hospitals: parsed {imported:,} workbook rows")
        finally:
            workbook.close()
        return

    response = session.get(page_url, timeout=(20, 90))
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    links = []
    for anchor in soup.select("a[href]"):
        href = urljoin(page_url, anchor.get("href", ""))
        text = anchor.get_text(" ", strip=True).casefold()
        descriptor = f"{text} {href.casefold()}"
        if re.search(r"\b(closure|closures|closed|terminations?)\b", descriptor):
            print(f"SKIP HHSC closure/status workbook pending explicit status mapping: {href}", file=sys.stderr)
            continue
        if safe_https(href) and (href.casefold().endswith(".xlsx") or href.casefold().endswith(".xls")) and ("directory" in text or "excel" in text or "directory" in href.casefold()):
            links.append(href)
    for file_url in dict.fromkeys(links):
        if not file_url.casefold().endswith(".xlsx"):
            print(f"SKIP HHSC legacy .xls workbook (not parsed by openpyxl): {file_url}", file=sys.stderr)
            continue
        workbook = None
        try:
            download = session.get(file_url, timeout=(20, 90))
            download.raise_for_status()
            workbook = load_workbook(io.BytesIO(download.content), read_only=True, data_only=True)
            sheet = workbook[workbook.sheetnames[0]]
            iterator = sheet.iter_rows(values_only=True)
            header_values = None
            for row_index, values in enumerate(iterator):
                normalized = [re.sub(r"[^a-z0-9]", "", str(v or "").casefold()) for v in values]
                if any("facilityname" in h or "providername" in h or h in {"name", "facility"} for h in normalized) and any("city" in h or "address" in h for h in normalized):
                    header_values = normalized
                    break
                if row_index >= 12:
                    break
            if header_values is None:
                print(f"WARN unable to identify HHSC spreadsheet columns: {file_url}", file=sys.stderr)
                workbook.close()
                continue

            def col(predicate):
                return next((i for i, h in enumerate(header_values) if predicate(h)), None)

            name_col = col(lambda h: h in {"facilityname", "providername", "name", "facility"} or ("facilityname" in h and "owner" not in h))
            addr_col = col(lambda h: "address" in h and "mail" not in h and "owner" not in h)
            city_col = col(lambda h: h == "city" or h.endswith("cityname"))
            zip_col = col(lambda h: h in {"zip", "zipcode", "postalcode", "zip5"})
            phone_col = col(lambda h: "phone" in h or "telephone" in h)
            license_col = col(lambda h: "licensenumber" in h or h in {"license", "facilitylicense"})
            website_col = col(lambda h: h in {"website", "url", "webaddress"})
            status_col = col(lambda h: h in {"status", "licensestatus", "facilitystatus"})
            if name_col is None:
                workbook.close()
                continue

            source_name = f"Texas HHSC - {title}"
            for values in iterator:
                if name_col >= len(values) or not values[name_col]:
                    continue
                name = str(values[name_col]).strip()
                address = str(values[addr_col]).strip() if addr_col is not None and addr_col < len(values) and values[addr_col] else ""
                city = str(values[city_col]).strip() if city_col is not None and city_col < len(values) and values[city_col] else ""
                postal = str(values[zip_col]).strip() if zip_col is not None and zip_col < len(values) and values[zip_col] else ""
                phone = str(values[phone_col]).strip() if phone_col is not None and phone_col < len(values) and values[phone_col] else ""
                website = str(values[website_col]).strip() if website_col is not None and website_col < len(values) and values[website_col] else ""
                source_status = str(values[status_col]).strip() if status_col is not None and status_col < len(values) and values[status_col] else ""
                fingerprint = hashlib.sha256(f"{slug(title)}|{name.casefold()}|{address.casefold()}|{city.casefold()}".encode()).hexdigest()[:18]
                explicitly_inactive = any(word in source_status.casefold() for word in ("closed", "revoked", "expired", "inactive", "terminated"))
                yield {
                    "id": f"hhsc-{slug(title)}-{fingerprint}", "npi": "", "entity_type": "facility", "name": name[:180],
                    "category": title, "primary_taxonomy": "", "city": city[:90], "state": "TX", "postal_code": postal[:12],
                    "address": address[:250], "phone": phone[:40], "website": safe_https(website), "source_url": page_url,
                    "source_name": source_name,
                    "status": f"Listed in Texas HHSC {title} directory; confirm current license{(': ' + source_status) if source_status else ''}",
                    "listing_status": "explicitly_inactive_in_source" if explicitly_inactive else "public_record",
                    "npi_status": "not_applicable", "license_status": "source_listed_status_unknown" if not source_status else source_status[:50],
                    "source_status": source_status[:100], "updated_at": utc_now(), "last_seen_batch": batch_id,
                    "is_active": not explicitly_inactive,
                }
            workbook.close()
        except Exception as exc:
            if workbook is not None:
                workbook.close()
            raise RuntimeError(f"HHSC workbook parse failed for {title}: {exc}") from exc


def import_hrsa_health_centers(db: "SupabaseRest", session: requests.Session) -> int:
    batch = f"hrsa-texas-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    fields = "OBJECTID,SITE_NM,SITE_ADDRESS,SITE_ZIP_CD,SITE_CITY,SITE_STATE_ABBR,HCC_TYP_DESC"
    offset = 0
    total = 0
    page_size = 1500
    while True:
        response = session.get(HRSA_LAYER_QUERY, params={
            "where": "SITE_STATE_ABBR='TX'", "outFields": fields,
            "returnGeometry": "false", "orderByFields": "OBJECTID ASC",
            "resultOffset": offset, "resultRecordCount": page_size, "f": "json",
        }, timeout=(20, 120))
        response.raise_for_status()
        payload = response.json()
        if payload.get("error"):
            raise RuntimeError(f"HRSA GIS query returned an error: {payload['error']}")
        features = payload.get("features")
        if not isinstance(features, list):
            raise ValueError("HRSA GIS response did not contain a feature list.")
        rows = []
        for feature in features:
            attrs = feature.get("attributes") or {}
            state = str(attrs.get("SITE_STATE_ABBR") or "").upper()
            name = str(attrs.get("SITE_NM") or "").strip()
            if state != "TX" or not name:
                continue
            source_id = str(attrs.get("OBJECTID") or "").strip()
            if not source_id:
                stable = "|".join(str(attrs.get(k) or "") for k in ("SITE_NM", "SITE_ADDRESS", "SITE_CITY", "SITE_ZIP_CD"))
                source_id = hashlib.sha256(stable.casefold().encode()).hexdigest()[:18]
            rows.append({
                "id": f"hrsa-site-{source_id}", "npi": "", "entity_type": "facility",
                "name": name[:180], "category": str(attrs.get("HCC_TYP_DESC") or "HRSA-supported health center")[:120],
                "primary_taxonomy": "", "city": str(attrs.get("SITE_CITY") or "")[:90], "state": "TX",
                "postal_code": str(attrs.get("SITE_ZIP_CD") or "")[:12],
                "address": str(attrs.get("SITE_ADDRESS") or "")[:250], "phone": "", "website": "",
                "source_url": "https://findahealthcenter.hrsa.gov/", "source_name": "HRSA Health Center Service Delivery Sites",
                "status": "Listed in HRSA health center service delivery data; confirm current operations and services",
                "listing_status": "public_record", "npi_status": "not_applicable", "license_status": "not_checked",
                "source_status": "listed_in_hrsa_health_center_sites", "updated_at": utc_now(),
                "last_seen_batch": batch, "is_active": True,
            })
        if rows:
            db.upsert("clinics", rows)
            total += len(rows)
        print(f"HRSA Texas sites page offset {offset}: {len(features)} source rows; {len(rows)} imported")
        if len(features) < page_size or payload.get("exceededTransferLimit") is False:
            break
        offset += len(features)
    if total:
        db.rpc("finalize_named_source_import", {"p_source_name": "HRSA Health Center Service Delivery Sites", "p_batch_id": batch})
        log_sync(db, "HRSA Health Center Service Delivery Sites", batch, "succeeded", total)
    else:
        log_sync(db, "HRSA Health Center Service Delivery Sites", batch, "partial", 0, error="No Texas HRSA sites returned; existing records retained.")
        raise RuntimeError("HRSA query returned zero Texas sites; stale records were not modified.")
    print(f"HRSA Texas health center sites: upserted {total:,}; batch={batch}")
    return total


def import_dshs_local_health_departments(db: "SupabaseRest", session: requests.Session) -> int:
    response = session.get(DSHS_LOCAL_HEALTH_PAGE, timeout=(20, 120))
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    lines = [" ".join(str(x).split()) for x in soup.stripped_strings]
    name_pattern = re.compile(r"(public health|health department|health district|health clinic|health center|health services|community health|dshs)", re.I)
    exclude_pattern = re.compile(r"(environmental health|food safety|code enforcement|sanitation|septic|on-site sewage)", re.I)
    address_pattern = re.compile(r"^(.+?),\s*(?:TX|Texas)\s+(\d{5})(?:-\d{4})?$", re.I)
    phone_pattern = re.compile(r"(?:\+?1[ .-]?)?(?:\(?\d{3}\)?[ .-]?)\d{3}[ .-]?\d{4}(?:\s*(?:x|ext\.?)[ ]?\d+)?", re.I)
    batch = f"dshs-local-health-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    anchors = [a for a in soup.select("a[href]") if name_pattern.search(a.get_text(" ", strip=True)) and not exclude_pattern.search(a.get_text(" ", strip=True))]
    rows, seen = [], set()
    for anchor in anchors:
        name = " ".join(anchor.get_text(" ", strip=True).split())
        if not name or exclude_pattern.search(name):
            continue
        indices = [i for i, line in enumerate(lines) if line == name]
        address, postal, phone = "", "", ""
        for idx in indices:
            candidate_phone = ""
            for line in lines[idx + 1: idx + 8]:
                if line.casefold() in {"hours of operation", "services offered at this location:"}:
                    break
                match = address_pattern.match(line)
                if match and not address:
                    address, postal = match.group(1).strip(), match.group(2)
                    continue
                match_phone = phone_pattern.search(line)
                if match_phone and not candidate_phone:
                    candidate_phone = match_phone.group(0)
            if address:
                phone = candidate_phone
                break
        if not address:
            continue
        parts = address.rsplit(",", 1)
        city = parts[-1].strip() if len(parts) == 2 else ""
        street = parts[0].strip() if len(parts) == 2 else address
        key = f"{name.casefold()}|{address.casefold()}"
        if key in seen:
            continue
        seen.add(key)
        target_url = safe_https(urljoin(DSHS_LOCAL_HEALTH_PAGE, anchor.get("href", "")))
        fingerprint = hashlib.sha256(key.encode()).hexdigest()[:18]
        rows.append({
            "id": f"dshs-local-{fingerprint}", "npi": "", "entity_type": "facility",
            "name": name[:180], "category": "Local Public Health Department", "primary_taxonomy": "",
            "city": city[:90], "state": "TX", "postal_code": postal, "address": street[:250],
            "phone": phone[:40], "website": target_url, "source_url": DSHS_LOCAL_HEALTH_PAGE,
            "source_name": "Texas DSHS Local Health Departments", "status": "Listed on the Texas DSHS local health department page; confirm medical services and hours",
            "listing_status": "public_record", "npi_status": "not_applicable", "license_status": "not_checked",
            "source_status": "listed_on_dshs_local_health_department_page", "updated_at": utc_now(),
            "last_seen_batch": batch, "is_active": True,
        })
    if not rows:
        log_sync(db, "Texas DSHS Local Health Departments", batch, "partial", 0, error="No parseable medical/public-health department cards detected; existing records retained.")
        raise RuntimeError("DSHS page returned no parseable local public health department records.")
    db.upsert("clinics", rows)
    db.rpc("finalize_named_source_import", {"p_source_name": "Texas DSHS Local Health Departments", "p_batch_id": batch})
    log_sync(db, "Texas DSHS Local Health Departments", batch, "succeeded", len(rows))
    print(f"Texas DSHS public-health department entries: upserted {len(rows):,}; batch={batch}")
    return len(rows)


class SupabaseRest:
    def __init__(self, url: str, key: str, session: requests.Session):
        self.url = url.rstrip("/")
        self.key = key
        self.use_secret_key_header_only = key.startswith("sb_secret_")
        self.session = session
        if not safe_https(self.url):
            raise ValueError("SUPABASE_URL must be an HTTPS project URL.")

    def request(self, path: str, method: str = "POST", payload=None, params=None, prefer=None):
        headers = {"apikey": self.key, "Accept": "application/json"}
        if not self.use_secret_key_header_only:
            headers["Authorization"] = f"Bearer {self.key}"
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if prefer:
            headers["Prefer"] = prefer
        url = f"{self.url}/rest/v1/{path}"
        for attempt in range(4):
            response = self.session.request(method, url, json=payload, params=params, headers=headers, timeout=(20, 120))
            if response.status_code < 500 and response.status_code != 429:
                if not response.ok:
                    raise RuntimeError(f"Supabase {method} {path} failed ({response.status_code}): {response.text[:800]}")
                return response
            if attempt == 3:
                response.raise_for_status()
            time.sleep(2 ** attempt)
        raise RuntimeError("Supabase request failed after retries.")

    def upsert(self, table: str, rows: List[Dict], conflict: str = "id") -> None:
        unique_rows = {}
        for row in rows:
            key = tuple(row.get(column.strip()) for column in conflict.split(","))
            unique_rows[key] = row
        rows = list(unique_rows.values())
        for start in range(0, len(rows), 250):
            chunk = rows[start:start + 250]
            self.request(
                table, "POST", chunk,
                params={"on_conflict": conflict},
                prefer="resolution=merge-duplicates,return=minimal"
            )

    def rpc(self, name: str, payload: Dict):
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if not self.use_secret_key_header_only:
            headers["Authorization"] = f"Bearer {self.key}"
        response = self.session.post(f"{self.url}/rest/v1/rpc/{name}", json=payload, headers=headers, timeout=(20, 120))
        if not response.ok:
            raise RuntimeError(f"Supabase RPC {name} failed ({response.status_code}): {response.text[:800]}")
        return response.json() if response.text else None


def log_sync(db: SupabaseRest, source: str, batch: str, status: str, processed: int, changed: int = 0, error: str = ""):
    row = {"source_name": source, "batch_id": batch, "status": status, "started_at": utc_now(), "finished_at": utc_now(), "records_processed": processed, "records_changed": changed, "error_summary": error[:1000] or None, "metadata": {"importer": "scripts/import_directory.py"}}
    db.request("directory_sync_runs", "POST", [row], prefer="return=minimal")


def deactivate_existing_nppes_records(db: "SupabaseRest", npis: Iterable[str], batch_id: str) -> int:
    chunk: List[str] = []
    changed = 0
    seen = set()
    for raw_npi in npis:
        npi = str(raw_npi or "").strip()
        if not re.fullmatch(r"\d{10}", npi) or npi in seen:
            continue
        seen.add(npi)
        chunk.append(npi)
        if len(chunk) >= 1000:
            changed += int(db.rpc("deactivate_nppes_providers", {"p_npis": chunk, "p_batch_id": batch_id}) or 0)
            chunk.clear()
    if chunk:
        changed += int(db.rpc("deactivate_nppes_providers", {"p_npis": chunk, "p_batch_id": batch_id}) or 0)
    return changed


def import_nppes(db: SupabaseRest, session: requests.Session, mode: str) -> int:
    files = discover_cms_files(session)
    archive_url = files["monthly"] if mode == "monthly" else files["weekly"]
    if not archive_url:
        raise RuntimeError(f"CMS did not list the required {mode} NPPES ZIP file.")
    batch = f"nppes-{mode}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    path = download_to_temp(session, archive_url)
    total = 0
    secondary_total = 0
    chunk: List[Dict] = []
    try:
        texas_secondary_npis = collect_texas_secondary_npis(path)
        provider_by_npi: Dict[str, Dict] = {}
        for row in iter_csv_zip(path, ("npidata_pfile_", "npidata")):
            normalized = normalize_nppes_row(row, batch, allow_out_of_state=True)
            if not normalized:
                continue
            npi = normalized["npi"]
            if npi in texas_secondary_npis:
                provider_by_npi[npi] = normalized.copy()
            if normalized.get("state") != "TX":
                if mode == "weekly":
                    normalized["is_active"] = False
                    normalized["listing_status"] = "out_of_state"
                    normalized["status"] = "Primary practice address is outside Texas in the latest NPPES update; secondary Texas offices are listed separately when present"
                    chunk.append(normalized)
            else:
                chunk.append(normalized)
            if len(chunk) >= 250:
                db.upsert("clinics", chunk)
                total += len(chunk)
                chunk.clear()
        if chunk:
            db.upsert("clinics", chunk)
            total += len(chunk)
            chunk.clear()

        secondary_chunk: List[Dict] = []
        for secondary in iter_secondary_location_rows(path, provider_by_npi, batch):
            secondary_chunk.append(secondary)
            if len(secondary_chunk) >= 250:
                db.upsert("clinics", secondary_chunk)
                secondary_total += len(secondary_chunk)
                secondary_chunk.clear()
        if secondary_chunk:
            db.upsert("clinics", secondary_chunk)
            secondary_total += len(secondary_chunk)

        if mode == "monthly":
            if total < MIN_MONTHLY_TEXAS_NPPES_RECORDS:
                message = (
                    f"Only {total:,} primary Texas NPPES records were parsed; "
                    f"expected at least {MIN_MONTHLY_TEXAS_NPPES_RECORDS:,}. "
                    "The full snapshot was not reconciled and existing listings were retained."
                )
                log_sync(db, "CMS NPPES", batch, "partial", total, error=message)
                raise RuntimeError(message)
            db.rpc("finalize_nppes_import", {"p_batch_id": batch})
            if secondary_total:
                db.rpc("finalize_named_source_import", {"p_source_name": SECONDARY_LOCATION_SOURCE, "p_batch_id": batch})
            else:
                log_sync(db, SECONDARY_LOCATION_SOURCE, batch, "partial", 0,
                         error="No secondary Texas practice locations parsed; previous records were retained for review.")
            if files.get("deactivation"):
                deactivation_path = download_to_temp(session, files["deactivation"])
                try:
                    deactivation_npis = (
                        first(row, "NPI", "NPI Number", "NPI_NUMBER")
                        for row in iter_csv_zip(deactivation_path, ("npidata_deactivation", "deactivation", "npi"))
                    )
                    deactivated_count = deactivate_existing_nppes_records(db, deactivation_npis, batch)
                    log_sync(db, "CMS NPPES Deactivations", batch, "succeeded", deactivated_count)
                    print(f"CMS NPPES deactivation notices: updated {deactivated_count:,} known Texas records")
                finally:
                    deactivation_path.unlink(missing_ok=True)
    finally:
        path.unlink(missing_ok=True)
    log_sync(db, "CMS NPPES", batch, "succeeded", total)
    if secondary_total:
        log_sync(db, SECONDARY_LOCATION_SOURCE, batch, "succeeded", secondary_total)
    print(f"CMS NPPES {mode}: upserted {total:,} primary Texas provider records; {secondary_total:,} secondary Texas locations; batch={batch}")
    return total + secondary_total



def import_hhsc(db: SupabaseRest, session: requests.Session) -> int:
    total = 0
    failures = []

    for title, page_url in HHSC_SOURCES:
        batch = f"hhsc-{slug(title)}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        source_name = f"Texas HHSC - {title}"
        chunk = []
        count = 0

        try:
            for row in iter_hhsc_source(session, title, page_url, batch):
                chunk.append(row)
                if len(chunk) >= 250:
                    db.upsert("clinics", chunk)
                    count += len(chunk)
                    chunk.clear()

            if chunk:
                db.upsert("clinics", chunk)
                count += len(chunk)

            if count:
                db.rpc("finalize_hhsc_source_import", {
                    "p_source_name": source_name,
                    "p_batch_id": batch
                })
                log_sync(db, source_name, batch, "succeeded", count)
                total += count
                print(f"{source_name}: upserted {count:,} records")
            else:
                message = "No parseable workbook records detected; existing records retained."
                failures.append(f"{title}: {message}")
                print(f"ERROR {source_name}: {message}", file=sys.stderr)
                log_sync(db, source_name, batch, "partial", 0, error=message)

        except Exception as exc:
            failures.append(f"{title}: {exc}")
            print(f"ERROR {source_name}: {exc}", file=sys.stderr)
            try:
                log_sync(db, source_name, batch, "failed", count, error=str(exc))
            except Exception as log_exc:
                print(f"ERROR unable to write source failure log: {log_exc}", file=sys.stderr)

    if failures:
        raise RuntimeError(
            "One or more HHSC directory sources failed: " + "; ".join(failures)
        )

    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["weekly", "monthly", "hhsc", "hrsa", "dshs", "all"], default="weekly")
    args = parser.parse_args()
    supabase_url = os.environ.get("SUPABASE_URL", "").strip()
    supabase_key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not supabase_url or not supabase_key:
        parser.error("Set SUPABASE_URL and SUPABASE_SECRET_KEY in the environment (legacy SUPABASE_SERVICE_ROLE_KEY is also supported temporarily).")
    session = requests.Session()
    session.headers.update(HEADERS)
    db = SupabaseRest(supabase_url, supabase_key, session)
    if args.mode in {"monthly", "all"}:
        import_nppes(db, session, "monthly")
    if args.mode in {"weekly", "all"}:
        import_nppes(db, session, "weekly")
    if args.mode in {"hhsc", "weekly", "monthly", "all"}:
        import_hhsc(db, session)
    if args.mode in {"hrsa", "weekly", "monthly", "all"}:
        import_hrsa_health_centers(db, session)
    if args.mode in {"dshs", "weekly", "monthly", "all"}:
        import_dshs_local_health_departments(db, session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
