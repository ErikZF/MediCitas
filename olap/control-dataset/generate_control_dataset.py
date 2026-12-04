"""Generate a deterministic OLAP control dataset with edge cases and SQL-independent expected CSVs.

Edge cases covered:
  1. Time zones: UTC instants crossing day/month boundaries backward (America/Costa_Rica UTC-6)
     and forward (Europe/Madrid UTC+1).
  2. Duplicated data: exact duplicate rows and out-of-order multi-version updates.
  3. Data quality errors: negative duration, unknown status, duration mismatch, created_at > starts_at.
  4. SCD Type 2: professional specialty change with appointments created before and after valid_from.
  5. Rescheduled appointments (CA2): bidirectional linking and Cancellation Rate excluding rescheduled.

Uses ONLY the Python standard library (zero Spark, zero SQL) so expected CSVs are 100% independent.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ALLOWED_STATUSES = {"booked", "attended", "no_show", "cancelled", "rescheduled"}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _appt(
    clinic_id: str,
    appointment_id: str,
    professional_id: str,
    service_id: str,
    status: str,
    starts_at: str,
    duration_minutes: int,
    created_at: str,
    *,
    ends_at: str | None = None,
    rescheduled_from_id: str | None = None,
    version: int = 1,
    change_seq: int = 1,
) -> dict[str, Any]:
    s_dt = _parse_iso(starts_at)
    e_str = ends_at or _iso(s_dt + timedelta(minutes=max(duration_minutes, 0)))
    return {
        "clinic_id": clinic_id,
        "appointment_id": appointment_id,
        "professional_id": professional_id,
        "service_id": service_id,
        "status": status,
        "starts_at": starts_at,
        "ends_at": e_str,
        "duration_minutes": duration_minutes,
        "rescheduled_from_id": rescheduled_from_id,
        "created_at": created_at,
        "status_changed_at": created_at,
        "updated_at": created_at,
        "version": version,
        "change_seq": change_seq,
    }


def build_raw_entities() -> dict[str, list[dict[str, Any]]]:
    clinics = [
        {"clinic_id": "c-cr", "identifier": "CTRL-CR", "name": "Control Costa Rica", "time_zone": "America/Costa_Rica", "is_active": True},
        {"clinic_id": "c-es", "identifier": "CTRL-ES", "name": "Control Madrid", "time_zone": "Europe/Madrid", "is_active": True},
    ]
    specialties = [
        {"specialty_id": "sp-gen", "name": "General Medicine"},
        {"specialty_id": "sp-card", "name": "Cardiology"},
    ]
    services = [
        {"clinic_id": "c-cr", "service_id": "sv-cr-1", "specialty_id": "sp-gen", "name": "Consult CR", "duration_minutes": 30, "is_active": True},
        {"clinic_id": "c-es", "service_id": "sv-es-1", "specialty_id": "sp-gen", "name": "Consult ES", "duration_minutes": 30, "is_active": True},
    ]
    professionals = [
        # SCD2: p-cr-1 gains Cardiology on 2026-11-15T00:00:00Z
        {
            "clinic_id": "c-cr", "professional_id": "p-cr-1", "full_name": "Dr. Control CR",
            "is_active": True, "specialty_ids": ["sp-gen"],
            "valid_from": "2026-01-01T00:00:00Z", "valid_to": "2026-11-15T00:00:00Z",
        },
        {
            "clinic_id": "c-cr", "professional_id": "p-cr-1", "full_name": "Dr. Control CR",
            "is_active": True, "specialty_ids": ["sp-gen", "sp-card"],
            "valid_from": "2026-11-15T00:00:00Z", "valid_to": None,
        },
        {
            "clinic_id": "c-es", "professional_id": "p-es-1", "full_name": "Dr. Control ES",
            "is_active": True, "specialty_ids": ["sp-gen"],
            "valid_from": "2026-01-01T00:00:00Z", "valid_to": None,
        },
    ]

    appointments = [
        # 1. Time zone crossing backward: 2026-12-01T02:00:00Z -> 2026-11-30 20:00 America/Costa_Rica (2026-11)
        _appt("c-cr", "appt-tz-cr", "p-cr-1", "sv-cr-1", "attended", "2026-12-01T02:00:00Z", 30, "2026-11-28T14:00:00Z", version=1, change_seq=1),
        # 2. Time zone crossing forward: 2026-11-30T23:30:00Z -> 2026-12-01 00:30 Europe/Madrid (2026-12)
        _appt("c-es", "appt-tz-es", "p-es-1", "sv-es-1", "attended", "2026-11-30T23:30:00Z", 30, "2026-11-29T10:00:00Z", version=1, change_seq=2),
        # 3. Exact duplicate row (appears twice identically)
        _appt("c-cr", "appt-dup-exact", "p-cr-1", "sv-cr-1", "booked", "2026-11-20T16:00:00Z", 30, "2026-11-18T16:00:00Z", version=1, change_seq=3),
        _appt("c-cr", "appt-dup-exact", "p-cr-1", "sv-cr-1", "booked", "2026-11-20T16:00:00Z", 30, "2026-11-18T16:00:00Z", version=1, change_seq=3),
        # 4. Out-of-order multi-version duplicate (v2 arrives before v1 -> must keep v2 'attended')
        _appt("c-cr", "appt-dup-ver", "p-cr-1", "sv-cr-1", "attended", "2026-11-21T16:00:00Z", 30, "2026-11-19T16:00:00Z", version=2, change_seq=5),
        _appt("c-cr", "appt-dup-ver", "p-cr-1", "sv-cr-1", "booked", "2026-11-21T16:00:00Z", 30, "2026-11-19T16:00:00Z", version=1, change_seq=4),
        # 5. SCD2 before & after specialty change on 2026-11-15T00:00:00Z
        _appt("c-cr", "appt-scd2-v1", "p-cr-1", "sv-cr-1", "no_show", "2026-11-14T15:00:00Z", 30, "2026-11-10T12:00:00Z", version=1, change_seq=6),
        _appt("c-cr", "appt-scd2-v2", "p-cr-1", "sv-cr-1", "cancelled", "2026-11-22T15:00:00Z", 30, "2026-11-16T12:00:00Z", version=2, change_seq=7),
        # 6. Rescheduled pair (CA2): orig is rescheduled -> new is booked
        _appt("c-cr", "appt-resched-orig", "p-cr-1", "sv-cr-1", "rescheduled", "2026-11-23T15:00:00Z", 30, "2026-11-17T12:00:00Z", version=2, change_seq=8),
        _appt("c-cr", "appt-resched-new", "p-cr-1", "sv-cr-1", "booked", "2026-11-24T15:00:00Z", 30, "2026-11-18T12:00:00Z", rescheduled_from_id="appt-resched-orig", version=1, change_seq=9),
        # 7. Error rows (must be rejected and excluded from facts & KPIs)
        _appt("c-cr", "appt-err-neg-duration", "p-cr-1", "sv-cr-1", "booked", "2026-11-25T15:00:00Z", -30, "2026-11-20T12:00:00Z", version=1, change_seq=10),
        _appt("c-cr", "appt-err-bad-status", "p-cr-1", "sv-cr-1", "ghost_status", "2026-11-25T16:00:00Z", 30, "2026-11-20T12:00:00Z", version=1, change_seq=11),
        _appt("c-cr", "appt-err-duration-math", "p-cr-1", "sv-cr-1", "booked", "2026-11-25T17:00:00Z", 30, "2026-11-20T12:00:00Z", ends_at="2026-11-25T18:00:00Z", version=1, change_seq=12),
        _appt("c-cr", "appt-err-created-after-start", "p-cr-1", "sv-cr-1", "booked", "2026-11-25T18:00:00Z", 30, "2026-11-26T12:00:00Z", version=1, change_seq=13),
    ]

    return {
        "clinic": clinics,
        "specialty": specialties,
        "service": services,
        "professional": professionals,
        "appointment": appointments,
    }


def compute_independent_expectations(
    entities: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Compute expected facts, KPIs, and rejected rows purely in Python without SQL or Spark."""
    clinics_by_id = {c["clinic_id"]: c for c in entities["clinic"]}
    profs_by_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for p in entities["professional"]:
        profs_by_key[(p["clinic_id"], p["professional_id"])].append(p)

    # Step 1: Deduplicate by (clinic_id, appointment_id), keeping highest (version, change_seq)
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in entities["appointment"]:
        k = (row["clinic_id"], row["appointment_id"])
        prev = deduped.get(k)
        if prev is None or (row["version"], row["change_seq"]) > (prev["version"], prev["change_seq"]):
            deduped[k] = row

    # Step 2: Validate quality rules
    valid_appts: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for row in sorted(deduped.values(), key=lambda r: r["appointment_id"]):
        s_dt = _parse_iso(row["starts_at"])
        e_dt = _parse_iso(row["ends_at"])
        c_dt = _parse_iso(row["created_at"])
        if row["status"] not in ALLOWED_STATUSES:
            rejected.append({"appointment_id": row["appointment_id"], "reason": "invalid_status"})
            continue
        if row["duration_minutes"] <= 0 or row["duration_minutes"] > 1440:
            rejected.append({"appointment_id": row["appointment_id"], "reason": "invalid_duration"})
            continue
        if int((e_dt - s_dt).total_seconds()) != row["duration_minutes"] * 60:
            rejected.append({"appointment_id": row["appointment_id"], "reason": "duration_mismatch"})
            continue
        if c_dt > s_dt:
            rejected.append({"appointment_id": row["appointment_id"], "reason": "created_after_start"})
            continue
        valid_appts.append(row)

    # Step 3: Bidirectional reschedule map
    rescheduled_to: dict[tuple[str, str], str] = {}
    for row in valid_appts:
        if row["rescheduled_from_id"]:
            rescheduled_to[(row["clinic_id"], row["rescheduled_from_id"])] = row["appointment_id"]

    # Step 4: Resolve local timezones & SCD2 professional version
    expected_facts: list[dict[str, Any]] = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for row in valid_appts:
        tz = ZoneInfo(clinics_by_id[row["clinic_id"]]["time_zone"])
        s_dt = _parse_iso(row["starts_at"])
        c_dt = _parse_iso(row["created_at"])
        local_sched = s_dt.astimezone(tz)
        sched_date_key = int(local_sched.strftime("%Y%m%d"))
        sched_month = local_sched.strftime("%Y-%m")
        lead_hours = (s_dt - c_dt).total_seconds() / 3600.0

        matched_specs: list[str] | None = None
        for pv in profs_by_key[(row["clinic_id"], row["professional_id"])]:
            vf = _parse_iso(pv["valid_from"])
            vt = _parse_iso(pv["valid_to"]) if pv["valid_to"] else None
            if c_dt >= vf and (vt is None or c_dt < vt):
                matched_specs = sorted(pv["specialty_ids"])
                break
        assert matched_specs is not None, f"No SCD2 match for {row['appointment_id']}"

        fact = {
            "clinic_id": row["clinic_id"],
            "appointment_id": row["appointment_id"],
            "status": row["status"],
            "source_version": row["version"],
            "scheduled_date_key": sched_date_key,
            "scheduled_month": sched_month,
            "rescheduled_from_id": row["rescheduled_from_id"] or "",
            "rescheduled_to_id": rescheduled_to.get((row["clinic_id"], row["appointment_id"]), ""),
            "professional_specialty_ids": "|".join(matched_specs),
            "lead_hours": f"{lead_hours:.6f}",
        }
        expected_facts.append(fact)
        groups[(row["clinic_id"], sched_month)].append(fact)

    expected_facts.sort(key=lambda r: (r["clinic_id"], r["appointment_id"]))

    # Step 5: Compute independent KPIs per (clinic_id, scheduled_month)
    expected_kpis: list[dict[str, Any]] = []
    for (clinic_id, sched_month), items in sorted(groups.items()):
        counts = defaultdict(int)
        for item in items:
            counts[item["status"]] += 1
        eff_denom = counts["booked"] + counts["attended"] + counts["no_show"] + counts["cancelled"]
        abs_denom = counts["attended"] + counts["no_show"]
        cancel_rate = f"{counts['cancelled'] / eff_denom:.6f}" if eff_denom > 0 else ""
        absence_rate = f"{counts['no_show'] / abs_denom:.6f}" if abs_denom > 0 else ""
        expected_kpis.append({
            "clinic_id": clinic_id,
            "scheduled_month": sched_month,
            "total_appointments": len(items),
            "booked_count": counts["booked"],
            "attended_count": counts["attended"],
            "no_show_count": counts["no_show"],
            "cancelled_count": counts["cancelled"],
            "rescheduled_count": counts["rescheduled"],
            "effective_denominator": eff_denom,
            "cancellation_rate": cancel_rate,
            "absence_rate": absence_rate,
        })

    return expected_facts, expected_kpis, rejected


def _render_csv(rows: list[dict[str, Any]], fieldnames: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def render_outputs() -> dict[str, str]:
    entities = build_raw_entities()
    expected_facts, expected_kpis, expected_rejected = compute_independent_expectations(entities)

    files: dict[str, str] = {}
    for name, rows in entities.items():
        files[f"raw/{name}.jsonl"] = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)

    files["expected/expected_facts.csv"] = _render_csv(
        expected_facts,
        [
            "clinic_id", "appointment_id", "status", "source_version",
            "scheduled_date_key", "scheduled_month", "rescheduled_from_id",
            "rescheduled_to_id", "professional_specialty_ids", "lead_hours",
        ],
    )
    files["expected/expected_kpis.csv"] = _render_csv(
        expected_kpis,
        [
            "clinic_id", "scheduled_month", "total_appointments",
            "booked_count", "attended_count", "no_show_count",
            "cancelled_count", "rescheduled_count", "effective_denominator",
            "cancellation_rate", "absence_rate",
        ],
    )
    files["expected/expected_rejected.csv"] = _render_csv(
        expected_rejected,
        ["appointment_id", "reason"],
    )
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="Output directory for raw/ and expected/ files",
    )
    parser.add_argument("--check", action="store_true", help="Verify existing files match deterministic output")
    args = parser.parse_args()

    outputs = render_outputs()
    if args.check:
        for rel_path, expected_content in outputs.items():
            target = args.output / rel_path
            if not target.is_file() or target.read_text(encoding="utf-8") != expected_content:
                raise ValueError(f"Control dataset file out of date or missing: {rel_path}")
        print(f"PASS control dataset files match deterministic generator ({len(outputs)} files)")
        return

    for rel_path, content in outputs.items():
        target = args.output / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    print(f"Generated control dataset in {args.output} ({len(outputs)} files)")


if __name__ == "__main__":
    main()
