"""Conservative Iran tanker cohort from archived official CSV records."""

from __future__ import annotations

import csv
import io
import re


def valid_imo(value):
    text = str(value)
    return bool(re.fullmatch(r"\d{7}", text)) and sum(
        int(n) * w for n, w in zip(text[:6], range(7, 1, -1), strict=True)
    ) % 10 == int(text[-1])


def ofac_cohort(text):
    rows = list(csv.reader(io.StringIO(text)))
    iran_entities = {
        r[1].strip().upper().rstrip("."): r
        for r in rows
        if len(r) >= 12 and r[2].strip().lower() != "vessel" and ("IRAN" in r[3] or "IFSR" in r[3])
    }
    selected, excluded = [], []
    for r in rows:
        if len(r) < 12 or r[2].strip().lower() != "vessel" or "tanker" not in r[6].lower():
            continue
        programs = r[3]
        basis = "Iran-related OFAC program" if "IRAN" in programs or "IFSR" in programs else None
        linked = []
        if not basis and "SDGT" in programs:
            if re.search(r"\bIran\b", r[9], re.I):
                basis = "SDGT plus OFAC vessel flag Iran"
            else:
                linked_names = {
                    name.strip().upper().rstrip(".")
                    for name in re.findall(r"Linked To:\s*([^;]+)", r[11], re.I)
                }
                owner = r[10].strip().upper().rstrip(".")
                linked = [
                    record[0]
                    for name, record in iran_entities.items()
                    if name and (name == owner or name in linked_names)
                ]
                if linked:
                    basis = "SDGT plus OFAC-linked Iran-program entity"
        imos = re.findall(r"\bIMO\s+(\d{7})\b", r[11])
        if basis and len(set(imos)) == 1 and valid_imo(imos[0]):
            selected.append(
                {
                    "imo": int(imos[0]),
                    "source_name": r[1],
                    "record_id": r[0],
                    "programs": programs,
                    "vessel_type": r[6],
                    "iran_nexus": basis,
                    "linked_record_ids": linked,
                }
            )
        else:
            excluded.append(
                {
                    "record_id": r[0],
                    "name": r[1],
                    "programs": programs,
                    "imos": imos,
                    "reason": "Iran nexus not established in CSV"
                    if not basis
                    else "missing, ambiguous or invalid IMO",
                }
            )
    return selected, excluded


def uk_cohort(text):
    lines = text.lstrip("\ufeff").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Last Updated,"))
    selected, excluded = {}, []
    for row in csv.DictReader(lines[start:]):
        if "tanker" not in row.get("Type of ship", "").lower():
            continue
        imos = re.findall(r"\b\d{7}\b", row.get("IMO number", ""))
        nexus = " ".join(
            row.get(k, "") for k in ("Regime Name", "UK Statement of Reasons", "Other Information")
        )
        if (
            re.search(r"\bIran(?:ian)?\b", nexus, re.I)
            and len(set(imos)) == 1
            and valid_imo(imos[0])
        ):
            key = (int(imos[0]), row["Unique ID"])
            selected[key] = {
                "imo": key[0],
                "record_id": row["Unique ID"],
                "source_name": " ".join(row.get(f"Name {i}", "") for i in range(1, 7)).strip(),
                "iran_nexus": nexus,
                "vessel_type": row["Type of ship"],
            }
        else:
            excluded.append(
                {
                    "record_id": row.get("Unique ID"),
                    "reason": "No explicit Iran nexus or valid unique IMO",
                }
            )
    return list(selected.values()), excluded
