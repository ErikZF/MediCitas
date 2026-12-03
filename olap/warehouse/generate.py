"""Generate the synthetic warehouse contract fixture using only the standard library."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID


def identifier(number):
    return str(UUID(int=number))


def generate():
    entities = {name: [] for name in ("appointment", "clinic", "service", "specialty", "professional")}
    statuses = ("booked", "attended", "no_show", "cancelled", "rescheduled", "attended")
    for number in range(1, 4):
        clinic = identifier(number)
        professional = identifier(100 + number)
        specialty = identifier(200 + number)
        service = identifier(300 + number)
        entities["clinic"].append(dict(clinic_id=clinic, identifier=f"DEMO-{number}",
                                       name=f"Synthetic clinic {number}", time_zone="America/Costa_Rica", is_active=True))
        entities["specialty"].append(dict(specialty_id=specialty, name=f"Synthetic specialty {number}"))
        entities["service"].append(dict(clinic_id=clinic, service_id=service, specialty_id=specialty,
                                        name=f"Synthetic service {number}", duration_minutes=30, is_active=True))
        for valid_from, valid_to, specialties in (
            ("2026-01-01T00:00:00Z", "2026-11-15T00:00:00Z", [specialty]),
            ("2026-11-15T00:00:00Z", None, [specialty, identifier(200 + number % 3 + 1)]),
        ):
            entities["professional"].append(dict(clinic_id=clinic, professional_id=professional,
                                                 full_name=f"Synthetic professional {number}", is_active=True,
                                                 specialty_ids=specialties, valid_from=valid_from, valid_to=valid_to))
        for month in (11, 12):
            for index, status in enumerate(statuses):
                starts = datetime(2026, month, 20 + index, 15, tzinfo=timezone.utc)
                created = starts - timedelta(hours=24 * (index + 1))
                appointment = number * 10000 + month * 100 + index
                entities["appointment"].append(dict(
                    clinic_id=clinic, appointment_id=identifier(appointment),
                    professional_id=professional, service_id=service,
                    starts_at=starts.isoformat().replace("+00:00", "Z"),
                    ends_at=(starts + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
                    duration_minutes=30, status=status,
                    rescheduled_from_id=identifier(appointment - 1) if index == 5 else None,
                    created_at=created.isoformat().replace("+00:00", "Z"),
                    status_changed_at=starts.isoformat().replace("+00:00", "Z"),
                    updated_at=starts.isoformat().replace("+00:00", "Z"), version=2,
                ))
    # Exercise both sides of the SCD2 boundary without changing the scheduled month.
    entities["appointment"][0]["created_at"] = "2026-11-14T15:00:00Z"
    return entities


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    entities = generate()
    # Keep the complete output deterministic, like database/seed/generate.mjs.
    outputs = {f"{name}.jsonl": "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
               for name, rows in entities.items()}
    manifest = dict(schema_version=1, batch_id="synthetic-control-v1", synthetic=True,
                    record_counts={name: len(rows) for name, rows in entities.items()})
    outputs["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    outputs["_SUCCESS"] = ""
    # Expected results are calculated by hand from each six-row clinic/month group.
    expected = dict(fact_count=36, professional_versions=6, clinic_month_groups=6,
                    counts=dict(booked=1, attended=2, no_show=1, cancelled=1, rescheduled=1),
                    absence_rate=1 / 3, cancellation_rate=1 / 5,
                    lead_hours_default=76.8, lead_hours_clinic_1_november=100.8)
    outputs["expected.json"] = json.dumps(expected, indent=2, sort_keys=True) + "\n"
    # A separate future-quality fixture keeps the minimal valid batch loadable.
    first = entities["appointment"][0]
    quality = [first, first, {**first, "version": 1, "status": "booked"},
               {**first, "appointment_id": identifier(999999), "duration_minutes": -1}]
    outputs["quality-cases.json"] = json.dumps(quality, indent=2, sort_keys=True) + "\n"
    if args.check:
        for filename, content in outputs.items():
            if (args.output / filename).read_text(encoding="utf-8") != content:
                raise ValueError(f"Fixture out of date: {filename}")
    else:
        if args.output.exists() and any(args.output.iterdir()):
            raise ValueError("Use a new empty output directory to avoid replacing a completed batch")
        args.output.mkdir(parents=True, exist_ok=True)
        for filename, content in outputs.items():
            (args.output / filename).write_text(content, encoding="utf-8")
    print("Synthetic fixture verified: 36 appointments, 3 clinics, 2 periods, 6 professional versions")


if __name__ == "__main__":
    main()
