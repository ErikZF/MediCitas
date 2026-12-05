from __future__ import annotations

from dataclasses import dataclass

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (CLINIC_SCHEMA, PROFESSIONAL_SCD2_SCHEMA, SERVICE_SCHEMA,
                                                 SPECIALTY_SCHEMA)

TIME_ZONES = ("America/Costa_Rica", "Europe/Madrid", "America/Mexico_City", "America/Bogota")
STATUSES = ("booked", "attended", "attended", "attended", "no_show", "cancelled", "rescheduled")
SPECIALTIES = 4
START = "2025-01-01 08:00:00"


@dataclass(frozen=True)
class PerfParams:
    appointments: int = 200_000
    seed: int = 42
    clinics: int = 3
    professionals_per_clinic: int = 8
    services_per_clinic: int = 6
    months: int = 24


def clinic_id(index: int) -> str:
    return f"00000000-0000-4000-8000-{index + 1:012d}"


def _draw(seed: int, salt: int, modulus: int) -> Column:
    return F.pmod(F.xxhash64(F.col("id"), F.lit(seed), F.lit(salt)), F.lit(modulus))


def raw_frames(spark: SparkSession, params: PerfParams) -> dict[str, DataFrame]:
    clinics = [(clinic_id(c), f"PERF-{c + 1:02d}", f"Perf clinic {c + 1}", TIME_ZONES[c % len(TIME_ZONES)], True)
               for c in range(params.clinics)]
    specialties = [(f"sp-{s}", f"Specialty {s}") for s in range(SPECIALTIES)]
    services = [(clinic_id(c), f"sv-{c}-{s}", f"sp-{s % SPECIALTIES}", f"Service {s}", 30, True)
                for c in range(params.clinics) for s in range(params.services_per_clinic)]
    professionals = [(clinic_id(c), f"p-{c}-{p}", f"Professional {c}-{p}", True, [f"sp-{p % SPECIALTIES}"],
                      None, None)
                     for c in range(params.clinics) for p in range(params.professionals_per_clinic)]
    professionals_frame = (spark.createDataFrame(professionals, PROFESSIONAL_SCD2_SCHEMA)
                           .withColumn("valid_from", F.to_timestamp(F.lit("2020-01-01 00:00:00"))))

    clinic = _draw(params.seed, 1, params.clinics)
    starts = (F.to_timestamp(F.lit(START))
              + F.make_dt_interval(_draw(params.seed, 4, params.months * 30).cast("int"),
                                   _draw(params.seed, 5, 10).cast("int")))
    created = starts - F.make_dt_interval((_draw(params.seed, 6, 45) + 1).cast("int"))
    status = F.element_at(F.array(*map(F.lit, STATUSES)), (_draw(params.seed, 7, len(STATUSES)) + 1).cast("int"))
    appointments = spark.range(params.appointments).select(
        F.format_string("%012d", F.col("id")).alias("appointment_id"),
        F.concat(F.lit("p-"), clinic.cast("string"), F.lit("-"),
                 _draw(params.seed, 2, params.professionals_per_clinic).cast("string")).alias("professional_id"),
        F.concat(F.lit("sv-"), clinic.cast("string"), F.lit("-"),
                 _draw(params.seed, 3, params.services_per_clinic).cast("string")).alias("service_id"),
        status.alias("status"),
        starts.alias("starts_at"),
        (starts + F.make_dt_interval(F.lit(0), F.lit(0), F.lit(30))).alias("ends_at"),
        F.lit(30).alias("duration_minutes"),
        F.lit(None).cast("string").alias("rescheduled_from_id"),
        created.alias("created_at"),
        created.alias("status_changed_at"),
        created.alias("updated_at"),
        F.lit(1).cast("long").alias("version"),
        (F.col("id") + 1).alias("change_seq"),
        clinic.alias("clinic_number"),
    ).withColumn("clinic_id", F.format_string("00000000-0000-4000-8000-%012d", F.col("clinic_number") + 1))
    appointments = appointments.select(*(F.col(field.name).cast(field.dataType) for field in RAW_APPOINTMENT_SCHEMA))

    return {
        "appointment": appointments,
        "clinic": spark.createDataFrame(clinics, CLINIC_SCHEMA),
        "specialty": spark.createDataFrame(specialties, SPECIALTY_SCHEMA),
        "service": spark.createDataFrame(services, SERVICE_SCHEMA),
        "professional": professionals_frame,
    }
