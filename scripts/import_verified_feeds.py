#!/usr/bin/env python3
"""Import human-verified insurance network and booking-link CSVs.

This script does not scrape insurance portals or invent network status. The CSV
must contain the exact plan, a HTTPS evidence URL, and an ISO verification date.
"""
import argparse
import csv
import os
import re
from datetime import datetime, timezone
from pathlib import Path
import requests
from urllib.parse import urlparse


def is_https(value: str) -> bool:
    parsed = urlparse(value or "")
    return parsed.scheme == "https" and bool(parsed.netloc)


def read_rows(path: str):
    with open(path, newline="", encoding="utf-8-sig") as file:
        yield from csv.DictReader(file)


def validate_date(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("verified_at must include a timezone, for example 2026-12-29T12:00:00Z")
    return parsed.astimezone(timezone.utc).isoformat()


def rest_upsert(table: str, rows: list[dict], url: str, key: str, conflict: str):
    for start in range(0, len(rows), 200):
        response = requests.post(
            f"{url.rstrip('/')}/rest/v1/{table}",
            params={"on_conflict": conflict},
            json=rows[start:start + 200],
            headers=({"apikey": key, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}
                     if key.startswith("sb_secret_") else
                     {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}),
            timeout=90,
        )
        if not response.ok:
            raise RuntimeError(f"{table} import failed ({response.status_code}): {response.text[:700]}")


def import_insurance(path: str, url: str, key: str):
    allowed = {"in_network", "out_of_network", "unknown"}
    rows = []
    for line, raw in enumerate(read_rows(path), 2):
        clinic_id = raw.get("clinic_id", "").strip()
        payer = raw.get("payer_name", "").strip()
        plan = raw.get("plan_name", "").strip()
        status = raw.get("network_status", "").strip()
        source = raw.get("verification_source_url", "").strip()
        verified = validate_date(raw.get("verified_at", "").strip())
        if not clinic_id or not payer or not plan or status not in allowed or not is_https(source):
            raise ValueError(f"Invalid insurance row at CSV line {line}: clinic_id, payer_name, plan_name, valid network_status and HTTPS verification_source_url are required.")
        rows.append({"clinic_id": clinic_id, "payer_name": payer[:120], "plan_name": plan[:160], "network_status": status, "verification_source_url": source, "verified_at": verified, "verification_method": raw.get("verification_method", "manual_source_review")[:80], "is_active": True})
    rest_upsert("clinic_insurance_networks", rows, url, key, "clinic_id,payer_name,plan_name")
    print(f"Imported {len(rows)} verified insurance plan records.")


def import_appointments(path: str, url: str, key: str):
    rows = []
    for line, raw in enumerate(read_rows(path), 2):
        clinic_id = raw.get("clinic_id", "").strip()
        booking = raw.get("booking_url", "").strip()
        source = raw.get("source_url", "").strip()
        verified = validate_date(raw.get("verified_at", "").strip())
        if not clinic_id or not is_https(booking) or not is_https(source):
            raise ValueError(f"Invalid appointment row at CSV line {line}: clinic_id, HTTPS booking_url, HTTPS source_url and timezone-aware verified_at are required.")
        rows.append({"clinic_id": clinic_id, "booking_url": booking, "source_url": source, "provider_name": (raw.get("provider_name") or "Practice website")[:120], "verified_at": verified, "is_active": True})
    rest_upsert("clinic_appointment_links", rows, url, key, "clinic_id,booking_url")
    print(f"Imported {len(rows)} verified external booking links.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--insurance-csv")
    parser.add_argument("--appointments-csv")
    args = parser.parse_args()
    if not args.insurance_csv and not args.appointments_csv:
        parser.error("Provide --insurance-csv and/or --appointments-csv")
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not is_https(url) or not key:
        parser.error("Set SUPABASE_URL (HTTPS) and SUPABASE_SECRET_KEY in environment (legacy SUPABASE_SERVICE_ROLE_KEY is also supported temporarily).")
    if args.insurance_csv:
        import_insurance(args.insurance_csv, url, key)
    if args.appointments_csv:
        import_appointments(args.appointments_csv, url, key)

if __name__ == "__main__":
    main()
