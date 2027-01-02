"""Read-only Phase 6.2 audit of local O*NET/ESCO skill crosswalks and PostgreSQL.

Run from ai-service:
    python scripts/phase6_2_mapping_audit.py

This script does not insert, update, or delete database records.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = AI_ROOT / "data" / "processed"
REPORT_DIR = AI_ROOT / "reports"
CROSSWALKS = (
    ("essential", DATA_DIR / "essential_skill_crosswalk.csv"),
    ("software", DATA_DIR / "software_skill_crosswalk.csv"),
)
VALID_STATUSES = {"APPROVED", "PENDING", "REJECTED", "UNMATCHED"}
REQUIRED_COLUMNS = {
    "onet_skill", "onet_skill_key", "canonical_skill", "esco_uri",
    "mapping_method", "review_status", "dataset_version",
}


def read_crosswalk(source_name: str, path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required crosswalk not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} is missing columns: {sorted(missing)}")
        rows = []
        for row in reader:
            item = {key: (value or "").strip() for key, value in row.items()}
            item["source_file"] = path.name
            item["source_group"] = source_name
            rows.append(item)
        return rows


def audit_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    statuses = Counter(row["review_status"].upper() for row in rows)
    versions = sorted({row.get("dataset_version", "") for row in rows if row.get("dataset_version", "")})
    duplicate_keys: dict[str, list[str]] = {}
    for source_group in ("essential", "software"):
        keys = [row["onet_skill_key"] for row in rows
                if row["source_group"] == source_group and row["onet_skill_key"]]
        counts = Counter(keys)
        duplicate_keys[source_group] = sorted(key for key, count in counts.items() if count > 1)

    invalid_status_rows = [
        {"source_file": row["source_file"], "onet_skill_key": row["onet_skill_key"],
         "review_status": row["review_status"]}
        for row in rows if row["review_status"].upper() not in VALID_STATUSES
    ]
    approved_missing_details = [
        {"source_file": row["source_file"], "onet_skill": row["onet_skill"],
         "onet_skill_key": row["onet_skill_key"]}
        for row in rows
        if row["review_status"].upper() == "APPROVED"
        and (not row["canonical_skill"] or not row["esco_uri"])
    ]
    pending_rows = [
        {key: row.get(key, "") for key in (
            "source_group", "source_file", "onet_skill", "onet_skill_key",
            "canonical_skill", "esco_uri", "aliases", "mapping_method",
            "match_score", "review_status", "auto_review_reason", "dataset_version"
        )}
        for row in rows if row["review_status"].upper() == "PENDING"
    ]
    return {
        "local_rows": len(rows),
        "dataset_versions": versions,
        "status_counts": {status: statuses.get(status, 0)
                          for status in ("APPROVED", "PENDING", "REJECTED", "UNMATCHED")},
        "duplicate_skill_keys_by_source": duplicate_keys,
        "invalid_status_rows": invalid_status_rows,
        "approved_missing_canonical_or_uri": approved_missing_details,
        "pending_review_count": len(pending_rows),
        "pending_review_queue": pending_rows,
    }


def read_database_counts(dsn: str, dataset_version: str) -> dict[str, int]:
    # Import lazily so local-only tests and audits can run without a DB driver.
    import psycopg

    with psycopg.connect(dsn, connect_timeout=5) as conn:
        rows = conn.execute(
            """
            SELECT review_status, COUNT(*) AS row_count
            FROM thrivya_reference.skill_crosswalk
            WHERE dataset_version = %s
            GROUP BY review_status
            """,
            (dataset_version,),
        ).fetchall()
    counts = {status: 0 for status in ("APPROVED", "PENDING", "REJECTED", "UNMATCHED")}
    for status, row_count in rows:
        counts[str(status).upper()] = int(row_count)
    return counts


def build_report(include_database: bool = True) -> tuple[dict[str, Any], list[dict[str, str]]]:
    rows: list[dict[str, str]] = []
    for source_name, path in CROSSWALKS:
        rows.extend(read_crosswalk(source_name, path))

    local = audit_rows(rows)
    versions = local["dataset_versions"]
    if len(versions) != 1:
        raise ValueError(f"Expected exactly one shared dataset version; found {versions}")
    version = versions[0]

    database: dict[str, Any] = {"status": "SKIPPED", "reason": "Database audit disabled"}
    dsn = os.getenv("THRIVYA_PG_DSN")
    if include_database:
        if not dsn:
            database = {"status": "NOT_CONFIGURED",
                        "reason": "THRIVYA_PG_DSN is not configured in this terminal"}
        else:
            db_counts = read_database_counts(dsn, version)
            local_counts = local["status_counts"]
            database = {
                "status": "MATCH" if db_counts == local_counts else "MISMATCH",
                "dataset_version": version,
                "status_counts": db_counts,
                "local_database_counts_match": db_counts == local_counts,
                "difference_database_minus_local": {
                    status: db_counts[status] - local_counts[status]
                    for status in local_counts
                },
            }

    structural_issues = (
        any(local["duplicate_skill_keys_by_source"].values())
        or bool(local["invalid_status_rows"])
        or bool(local["approved_missing_canonical_or_uri"])
    )
    report = {
        "report_name": "THRIVYA Phase 6.2 Mapping Reconciliation",
        "phase": "6.2",
        "dataset_version": version,
        "local_crosswalk": {key: value for key, value in local.items()
                            if key != "pending_review_queue"},
        "database": database,
        "safety": {
            "database_mutated": False,
            "mappings_approved_or_rejected": False,
            "source_crosswalks_modified": False,
        },
        "structural_status": "REVIEW_REQUIRED" if structural_issues else "PASS",
    }
    return report, local["pending_review_queue"]


def write_outputs(report: dict[str, Any], queue: list[dict[str, str]],
                  report_path: Path, queue_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    columns = [
        "source_group", "source_file", "onet_skill", "onet_skill_key",
        "canonical_skill", "esco_uri", "aliases", "mapping_method",
        "match_score", "review_status", "auto_review_reason", "dataset_version"
    ]
    with queue_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(queue)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-database", action="store_true",
                        help="Audit local crosswalk files only; do not connect to PostgreSQL.")
    parser.add_argument("--report", default=str(REPORT_DIR / "phase6_2_mapping_audit.json"))
    parser.add_argument("--queue", default=str(REPORT_DIR / "phase6_2_mapping_review_queue.csv"))
    args = parser.parse_args()

    report, queue = build_report(include_database=not args.skip_database)
    report_path = Path(args.report)
    queue_path = Path(args.queue)
    if not report_path.is_absolute():
        report_path = (Path.cwd() / report_path).resolve()
    if not queue_path.is_absolute():
        queue_path = (Path.cwd() / queue_path).resolve()
    write_outputs(report, queue, report_path, queue_path)

    local = report["local_crosswalk"]
    print("THRIVYA Phase 6.2 mapping audit (read-only)")
    print(f"Dataset version: {report['dataset_version']}")
    print(f"Local crosswalk rows: {local['local_rows']:,}")
    for status, count in local["status_counts"].items():
        print(f"{status}: {count:,}")
    print(f"Pending review queue: {local['pending_review_count']:,}")
    print(f"Database comparison: {report['database']['status']}")
    if report["database"]["status"] == "MISMATCH":
        print("Database/local status counts differ; inspect the JSON report.")
    if report["database"]["status"] == "NOT_CONFIGURED":
        print("Set THRIVYA_PG_DSN or rerun with --skip-database for local-only audit.")
    print(f"Report written: {report_path}")
    print(f"Review queue written: {queue_path}")

    if report["structural_status"] != "PASS":
        return 1
    if report["database"]["status"] == "MISMATCH":
        return 2
    if report["database"]["status"] == "NOT_CONFIGURED":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
