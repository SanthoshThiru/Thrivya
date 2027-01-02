"""Phase 6.8: prepare an approved JD skill dataset with a readiness gate.

This is a dataset-preparation step, not model training.

Run from ai-service:
    python scripts/phase6_8_prepare_supervised_skill_dataset.py

Only APPROVED human annotations are eligible. The script will not fabricate
labels or create train/validation/test files until configurable pilot-readiness
thresholds are met.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = AI_ROOT / "reports" / "phase6_4_jd_annotations.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_8_dataset_readiness.json"
DEFAULT_OUTPUT_DIR = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset"
REQUIRED_COLUMNS = {
    "record_id", "source", "title", "job_description",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials",
}


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def display_path(path: Path) -> str:
    """Prefer portable project-relative paths in generated reports/manifests."""
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(AI_ROOT.resolve()))
    except ValueError:
        return str(resolved)


def parse_skills(raw: str, record_id: str) -> list[str]:
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{record_id}: human-reviewed skills must be valid JSON") from exc
    if not isinstance(value, list):
        raise ValueError(f"{record_id}: human-reviewed skills must be a JSON array")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{record_id}: skills must be non-empty strings")
        skill = normalize_text(item)
        key = skill.casefold()
        if key not in seen:
            seen.add(key)
            result.append(skill)
    return result


def load_approved_annotations(path: Path) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
    if not path.is_file():
        raise FileNotFoundError(f"Annotation CSV not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"Annotation CSV missing columns: {sorted(missing)}")
        rows = list(reader)

    approved: list[dict[str, Any]] = []
    errors: list[str] = []
    statuses: Counter[str] = Counter()
    seen_ids: set[str] = set()

    for line_number, row in enumerate(rows, start=2):
        record_id = normalize_text(row.get("record_id", ""))
        status = normalize_text(row.get("review_status", "")).upper()
        statuses[status or "BLANK"] += 1

        if not record_id:
            errors.append(f"CSV line {line_number}: blank record_id")
            continue
        if record_id in seen_ids:
            errors.append(f"CSV line {line_number}: duplicate record_id {record_id}")
            continue
        seen_ids.add(record_id)

        if status != "APPROVED":
            continue
        if not normalize_text(row.get("reviewer_id_or_initials", "")):
            errors.append(f"{record_id}: APPROVED row requires reviewer initials")
            continue

        text = normalize_text(row.get("job_description", ""))
        if not text:
            errors.append(f"{record_id}: APPROVED row has an empty job_description")
            continue

        try:
            skills = parse_skills(row.get("human_reviewed_required_skills_json", ""), record_id)
        except ValueError as exc:
            errors.append(str(exc))
            continue

        approved.append({
            "record_id": record_id,
            "title": normalize_text(row.get("title", "")),
            "source": normalize_text(row.get("source", "")),
            "text": text,
            "skills": skills,
        })

    return approved, errors, dict(sorted(statuses.items()))


def split_grouped_records(
    records: list[dict[str, Any]], seed: int
) -> dict[str, list[dict[str, Any]]]:
    """Create deterministic 70/15/15 splits while keeping duplicate text together."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        fingerprint = hashlib.sha256(record["text"].casefold().encode("utf-8")).hexdigest()
        groups[fingerprint].append(record)

    keys = list(groups)
    rng = random.Random(seed)
    rng.shuffle(keys)
    keys.sort(key=lambda key: len(groups[key]), reverse=True)

    total = len(records)
    targets = {
        "train": round(total * 0.70),
        "validation": round(total * 0.15),
        "test": total - round(total * 0.70) - round(total * 0.15),
    }
    split_records: dict[str, list[dict[str, Any]]] = {
        "train": [], "validation": [], "test": []
    }

    # Assign each whole text group to the split with the largest remaining
    # target capacity. Ties follow the stable split order above.
    for key in keys:
        chosen = max(
            ("train", "validation", "test"),
            key=lambda name: targets[name] - len(split_records[name]),
        )
        split_records[chosen].extend(groups[key])

    return split_records


def prepare_dataset(
    input_path: Path,
    report_path: Path,
    output_dir: Path,
    minimum_approved: int = 50,
    minimum_distinct_skills: int = 5,
    minimum_unique_documents: int = 20,
    seed: int = 42,
    overwrite: bool = False,
) -> dict[str, Any]:
    if minimum_approved < 3:
        raise ValueError("minimum_approved must be at least 3")
    if minimum_distinct_skills < 1 or minimum_unique_documents < 3:
        raise ValueError("minimum distinct skills must be >=1 and unique documents >=3")

    records, errors, status_counts = load_approved_annotations(input_path)
    skill_counts: Counter[str] = Counter()
    skill_display: dict[str, str] = {}
    for record in records:
        for skill in record["skills"]:
            key = skill.casefold()
            skill_counts[key] += 1
            skill_display.setdefault(key, skill)

    unique_texts = {
        hashlib.sha256(record["text"].casefold().encode("utf-8")).hexdigest()
        for record in records
    }
    blockers: list[str] = []
    if errors:
        blockers.append("ANNOTATION_VALIDATION_ERRORS")
    if len(records) < minimum_approved:
        blockers.append("INSUFFICIENT_APPROVED_ANNOTATIONS")
    if len(skill_counts) < minimum_distinct_skills:
        blockers.append("INSUFFICIENT_DISTINCT_SKILLS")
    if len(unique_texts) < minimum_unique_documents:
        blockers.append("INSUFFICIENT_UNIQUE_JOB_DESCRIPTIONS")

    ready = not blockers
    split_counts: dict[str, int] = {}
    output_files: dict[str, str] = {}

    if ready:
        existing = [output_dir / f"{name}.jsonl" for name in ("train", "validation", "test")]
        existing += [output_dir / "dataset_manifest.json"]
        if any(path.exists() for path in existing) and not overwrite:
            raise FileExistsError(
                f"Dataset output already exists under {output_dir}. "
                "Use --overwrite only after backing up the existing dataset."
            )

        split_records = split_grouped_records(records, seed)
        if any(not split_records[name] for name in ("train", "validation", "test")):
            ready = False
            blockers.append("SPLIT_CONTAINS_EMPTY_PARTITION")
        else:
            output_dir.mkdir(parents=True, exist_ok=True)
            for split_name, split_rows in split_records.items():
                destination = output_dir / f"{split_name}.jsonl"
                with destination.open("w", encoding="utf-8", newline="\n") as handle:
                    for row in split_rows:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                split_counts[split_name] = len(split_rows)
                output_files[split_name] = display_path(destination)

            manifest = {
                "dataset_name": "THRIVYA human-reviewed JD skill dataset",
                "phase": "6.8",
                "seed": seed,
                "split_strategy": "deterministic 70/15/15 target; exact duplicate job-description text kept in one split",
                "label_type": "human-reviewed document-level required-skill multi-label annotations",
                "record_count": len(records),
                "distinct_skill_count": len(skill_counts),
                "unique_document_count": len(unique_texts),
                "split_counts": split_counts,
                "skill_frequency": {
                    skill_display[key]: count
                    for key, count in sorted(skill_counts.items(), key=lambda item: (-item[1], item[0]))
                },
                "limitations": [
                    "This is document-level multi-label data, not token-level NER span annotation.",
                    "A successful readiness gate does not establish statistical sufficiency or production quality.",
                    "Review label consistency and preserve a separately collected external test set before deployment.",
                    "Exact duplicate text is grouped; near-duplicate and source-level leakage still require additional review.",
                ],
            }
            manifest_path = output_dir / "dataset_manifest.json"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            output_files["manifest"] = str(manifest_path)

    report = {
        "report_name": "THRIVYA Phase 6.8 supervised JD dataset readiness",
        "phase": "6.8",
        "status": "DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING" if ready else "BLOCKED_PENDING_HUMAN_DATA_OR_VALIDATION",
        "input_file": display_path(input_path),
        "approved_annotation_rows": len(records),
        "review_status_counts": status_counts,
        "unique_job_descriptions": len(unique_texts),
        "distinct_skill_labels": len(skill_counts),
        "minimums": {
            "approved_annotations": minimum_approved,
            "distinct_skills": minimum_distinct_skills,
            "unique_job_descriptions": minimum_unique_documents,
        },
        "blockers": blockers,
        "validation_errors": errors,
        "split_counts": split_counts,
        "output_files": output_files,
        "skill_frequency": {
            skill_display[key]: count
            for key, count in sorted(skill_counts.items(), key=lambda item: (-item[1], item[0]))
        },
        "safety": {
            "human_labels_generated": False,
            "model_trained": False,
            "model_activated": False,
            "database_mutated": False,
            "taxonomy_mappings_changed": False,
        },
        "next_step": (
            "Inspect the generated split files and manifest. Then implement and evaluate "
            "a document-level multi-label baseline; do not describe this as NER."
            if ready else
            "Continue human review in the Phase 6.4 annotation CSV, fix validation errors, "
            "and rerun this readiness gate. No training dataset was exported."
        ),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report



DEFAULT_SILVER_INPUT = AI_ROOT / "data" / "processed" / "keerthanshetty_jd_examples_validated.jsonl"
DEFAULT_SILVER_OUTPUT_DIR = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset_silver"
DEFAULT_ESCO_SKILLS = AI_ROOT / "data" / "processed" / "esco_skills.csv"

def load_esco_alias_lookup(path: Path) -> dict[str, str]:
    """Build conservative exact canonical-label/alias lookup from the local ESCO export."""
    lookup: dict[str, str] = {}
    if not path.is_file():
        return lookup
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"canonical_label", "aliases"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError(f"ESCO skills file must contain columns: {sorted(required)}")
        for row in reader:
            canonical = normalize_text(row.get("canonical_label", ""))
            if not canonical:
                continue
            lookup.setdefault(canonical.casefold(), canonical)
            for alias in (row.get("aliases") or "").split("|"):
                alias = normalize_text(alias)
                if alias:
                    lookup.setdefault(alias.casefold(), canonical)
    return lookup


def load_silver_records(path: Path, esco_path: Path = DEFAULT_ESCO_SKILLS) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Load validated KeerthanShetty weak/silver labels without calling them gold labels."""
    if not path.is_file():
        raise FileNotFoundError(f"Validated silver-label JSONL not found: {path}")

    records: list[dict[str, Any]] = []
    errors: list[str] = []
    source_counts: Counter[str] = Counter()
    quality_counts: Counter[str] = Counter()
    esco_lookup = load_esco_alias_lookup(esco_path)
    mapped_mentions = 0
    unmapped_mentions = 0
    mapped_unique: set[str] = set()
    unmapped_unique: set[str] = set()
    seen_ids: set[str] = set()

    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"line {line_number}: invalid JSON ({exc.msg})")
                continue
            if not isinstance(row, dict):
                errors.append(f"line {line_number}: record must be a JSON object")
                continue

            text = normalize_text(row.get("job_description", ""))
            if not text:
                errors.append(f"line {line_number}: empty job_description")
                continue
            try:
                skills = parse_skills(row.get("required_skills_json", ""), f"line-{line_number}")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not skills:
                errors.append(f"line {line_number}: required_skills_json contains no skills")
                continue

            source = normalize_text(row.get("source", "UNKNOWN")) or "UNKNOWN"
            quality = normalize_text(row.get("label_quality", "WEAK_SILVER_LABEL")).upper()
            if quality not in {"WEAK_SILVER_LABEL", "SILVER", "WEAK"}:
                errors.append(f"line {line_number}: unexpected label_quality {quality!r}")
                continue

            record_id = f"keerthanshetty-{line_number:05d}"
            if record_id in seen_ids:
                errors.append(f"line {line_number}: duplicate generated record id {record_id}")
                continue
            seen_ids.add(record_id)
            esco_mapped: list[str] = []
            unmapped: list[str] = []
            for skill in skills:
                canonical = esco_lookup.get(skill.casefold())
                if canonical:
                    mapped_mentions += 1
                    mapped_unique.add(skill.casefold())
                    if canonical.casefold() not in {item.casefold() for item in esco_mapped}:
                        esco_mapped.append(canonical)
                else:
                    unmapped_mentions += 1
                    unmapped_unique.add(skill.casefold())
                    unmapped.append(skill)

            source_counts[source] += 1
            quality_counts[quality] += 1
            records.append({
                "record_id": record_id,
                "title": normalize_text(row.get("title", "")),
                "source": source,
                "text": text,
                "skills": skills,
                "esco_mapped_skills": esco_mapped,
                "unmapped_source_skills": unmapped,
                "label_quality": "WEAK_SILVER_LABEL",
                "label_provenance": "KeerthanShetty dataset generated labels; not human-verified",
            })

    return records, errors, {
        "source_counts": dict(sorted(source_counts.items())),
        "label_quality_counts": dict(sorted(quality_counts.items())),
        "esco_mapping": {
            "esco_file": display_path(esco_path),
            "esco_file_available": esco_path.is_file(),
            "mapped_skill_mentions": mapped_mentions,
            "unmapped_skill_mentions": unmapped_mentions,
            "unique_source_labels_with_exact_esco_match": len(mapped_unique),
            "unique_source_labels_without_exact_esco_match": len(unmapped_unique),
            "matching_policy": "exact case-insensitive canonical-label or alias match only; unmatched labels are preserved, not fuzzy-mapped",
        },
    }


def prepare_silver_dataset(
    input_path: Path,
    report_path: Path,
    output_dir: Path,
    minimum_records: int = 50,
    minimum_distinct_skills: int = 5,
    minimum_unique_documents: int = 20,
    seed: int = 42,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Prepare experimental splits from existing weak/silver labels."""
    records, errors, provenance_counts = load_silver_records(input_path)
    skill_counts: Counter[str] = Counter()
    skill_display: dict[str, str] = {}
    for record in records:
        for skill in record["skills"]:
            key = skill.casefold()
            skill_counts[key] += 1
            skill_display.setdefault(key, skill)

    unique_texts = {
        hashlib.sha256(record["text"].casefold().encode("utf-8")).hexdigest()
        for record in records
    }
    blockers: list[str] = []
    if errors:
        blockers.append("SILVER_DATA_VALIDATION_ERRORS")
    if len(records) < minimum_records:
        blockers.append("INSUFFICIENT_SILVER_RECORDS")
    if len(skill_counts) < minimum_distinct_skills:
        blockers.append("INSUFFICIENT_DISTINCT_SKILLS")
    if len(unique_texts) < minimum_unique_documents:
        blockers.append("INSUFFICIENT_UNIQUE_JOB_DESCRIPTIONS")

    split_counts: dict[str, int] = {}
    output_files: dict[str, str] = {}
    ready = not blockers
    if ready:
        expected = [output_dir / f"{name}.jsonl" for name in ("train", "validation", "test")]
        expected.append(output_dir / "dataset_manifest.json")
        if any(item.exists() for item in expected) and not overwrite:
            raise FileExistsError(
                f"Silver dataset output already exists under {output_dir}. "
                "Use --overwrite only after backing up the existing dataset."
            )
        splits = split_grouped_records(records, seed)
        if any(not splits[name] for name in ("train", "validation", "test")):
            ready = False
            blockers.append("SPLIT_CONTAINS_EMPTY_PARTITION")
        else:
            output_dir.mkdir(parents=True, exist_ok=True)
            for split_name, split_rows in splits.items():
                destination = output_dir / f"{split_name}.jsonl"
                with destination.open("w", encoding="utf-8", newline="\n") as handle:
                    for row in split_rows:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                split_counts[split_name] = len(split_rows)
                output_files[split_name] = display_path(destination)

            manifest = {
                "dataset_name": "THRIVYA experimental JD skill silver-label dataset",
                "phase": "6.8-revised-silver-label-track",
                "seed": seed,
                "label_type": "weak/silver document-level multi-label labels; NOT human-verified ground truth",
                "source_dataset": "KeerthanShetty resume-skill-extractor-dataset",
                "input_file": display_path(input_path),
                "record_count": len(records),
                "unique_document_count": len(unique_texts),
                "distinct_skill_count": len(skill_counts),
                "split_strategy": "deterministic 70/15/15 target; exact duplicate job-description text kept in one split",
                "split_counts": split_counts,
                "source_counts": provenance_counts["source_counts"],
                "label_quality_counts": provenance_counts["label_quality_counts"],
                "esco_mapping": provenance_counts["esco_mapping"],
                "skill_frequency": {skill_display[key]: count for key, count in sorted(skill_counts.items(), key=lambda item: (-item[1], item[0]))},
                "limitations": [
                    "Labels originate from the dataset's generated/weak annotations and are not human-verified.",
                    "Metrics trained/evaluated on these labels measure agreement with silver labels, not real-world correctness.",
                    "This is document-level multi-label classification data, not token-level NER span annotation.",
                    "Exact duplicate job-description text is grouped; near-duplicate and source-level leakage are not guaranteed absent.",
                    "Rare labels may need minimum-frequency filtering or grouping during model training.",
                    "Do not use this dataset alone to claim hiring outcomes, candidate quality, or production readiness.",
                ],
            }
            manifest_path = output_dir / "dataset_manifest.json"
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            output_files["manifest"] = str(manifest_path)

    report = {
        "report_name": "THRIVYA Phase 6.8 revised silver-label dataset readiness",
        "phase": "6.8",
        "track": "WEAK_SILVER_LABEL_EXPERIMENTAL",
        "status": "SILVER_DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING" if ready else "BLOCKED_SILVER_DATA_VALIDATION",
        "input_file": display_path(input_path),
        "valid_silver_rows": len(records),
        "unique_job_descriptions": len(unique_texts),
        "distinct_skill_labels": len(skill_counts),
        "minimums": {"silver_records": minimum_records, "distinct_skills": minimum_distinct_skills, "unique_documents": minimum_unique_documents},
        "source_counts": provenance_counts["source_counts"],
        "label_quality_counts": provenance_counts["label_quality_counts"],
        "esco_mapping": provenance_counts["esco_mapping"],
        "blockers": blockers,
        "validation_errors": errors,
        "split_counts": split_counts,
        "output_files": output_files,
        "skill_frequency": {skill_display[key]: count for key, count in sorted(skill_counts.items(), key=lambda item: (-item[1], item[0]))},
        "safety": {"human_labels_generated": False, "labels_are_human_verified": False, "model_trained": False, "model_activated": False, "database_mutated": False, "taxonomy_mappings_changed": False},
        "next_step": "Train an experimental document-level multi-label baseline and report silver-label agreement only; keep human-ground-truth evaluation explicitly unavailable." if ready else "Resolve malformed or insufficient source records before training.",
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--label-source", choices=("silver", "human"), default="silver",
        help="silver uses existing KeerthanShetty generated labels (default); human uses approved annotations.",
    )
    parser.add_argument("--input", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--minimum-records", type=int, default=50)
    parser.add_argument("--minimum-approved", type=int, default=50)
    parser.add_argument("--minimum-distinct-skills", type=int, default=5)
    parser.add_argument("--minimum-unique-documents", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    if args.label_source == "silver":
        input_path = args.input or DEFAULT_SILVER_INPUT
        output_dir = args.output_dir or DEFAULT_SILVER_OUTPUT_DIR
        report = prepare_silver_dataset(
            input_path, args.report, output_dir,
            minimum_records=args.minimum_records,
            minimum_distinct_skills=args.minimum_distinct_skills,
            minimum_unique_documents=args.minimum_unique_documents,
            seed=args.seed, overwrite=args.overwrite,
        )
        print("THRIVYA Phase 6.8 revised silver-label dataset readiness")
        print(f"Valid silver-label rows: {report['valid_silver_rows']}")
        print(f"Unique job descriptions: {report['unique_job_descriptions']}")
        print(f"Distinct skill labels: {report['distinct_skill_labels']}")
        print(f"Status: {report['status']}")
        if report["blockers"]:
            print("Blockers: " + ", ".join(report["blockers"]))
        if report["split_counts"]:
            print(f"Split counts: {report['split_counts']}")
        print(f"Readiness report: {args.report.resolve()}")
        print("Labels remain weak/silver; no human labels, model, database, or taxonomy were created or modified.")
        return 0 if report["status"] == "SILVER_DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING" else 2

    input_path = args.input or DEFAULT_INPUT
    output_dir = args.output_dir or DEFAULT_OUTPUT_DIR
    report = prepare_dataset(
        input_path, args.report, output_dir,
        minimum_approved=args.minimum_approved,
        minimum_distinct_skills=args.minimum_distinct_skills,
        minimum_unique_documents=args.minimum_unique_documents,
        seed=args.seed, overwrite=args.overwrite,
    )
    print("THRIVYA Phase 6.8 human-reviewed dataset readiness")
    print(f"Approved annotation rows: {report['approved_annotation_rows']}")
    print(f"Unique job descriptions: {report['unique_job_descriptions']}")
    print(f"Distinct skill labels: {report['distinct_skill_labels']}")
    print(f"Status: {report['status']}")
    if report["blockers"]:
        print("Blockers: " + ", ".join(report["blockers"]))
    if report["split_counts"]:
        print(f"Split counts: {report['split_counts']}")
    print(f"Readiness report: {args.report.resolve()}")
    print("No model was trained or activated; no database or taxonomy was modified.")
    return 0 if report["status"] == "DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING" else 2


if ___phase68_script__ if False else False:
    pass


if __name__ == "__main__":
    raise SystemExit(main())
