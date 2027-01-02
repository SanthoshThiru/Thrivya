"""THRIVYA Phase 6.12: generate an automated weak-supervision JD skill dataset.

This replaces manual row-by-row label entry as the default dataset-preparation path.
It combines three documented labeling functions:
  1. KeerthanShetty source silver label (weight 0.40)
  2. ESCO canonical/alias phrase evidence in the JD (weight 0.35)
  3. Jobspiq market-skill phrase evidence in the JD (weight 0.25)

A label is retained only when at least two labeling functions fire and the
weighted vote reaches the configured threshold. The output remains WEAK/SILVER
and is never described as human ground truth.

Run from ai-service:
    python scripts/phase6_12_generate_weak_supervision_dataset.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset_silver"
DEFAULT_ESCO = AI_ROOT / "data" / "processed" / "esco_skills.csv"
DEFAULT_JOBSPIQ = AI_ROOT / "data" / "processed" / "jobspiq_skill_demand.csv"
DEFAULT_OUTPUT_DIR = AI_ROOT / "data" / "processed" / "phase6_12_jd_skill_dataset_weak_supervision"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_12_weak_supervision_quality.json"
DEFAULT_LABEL_REPORT = AI_ROOT / "reports" / "phase6_12_weak_supervision_label_metrics.csv"

LF_WEIGHTS = {"source_silver": 0.40, "esco_phrase": 0.35, "jobspiq_phrase": 0.25}
DEFAULT_MIN_VOTES = 2
DEFAULT_MIN_SCORE = 0.60


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_phrase(value: str) -> str:
    """Normalize text while retaining meaningful technology punctuation."""
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9+#.]+", " ", value)
    return " ".join(value.split())


def phrase_pattern(phrase: str) -> re.Pattern[str] | None:
    normalized = normalize_phrase(phrase)
    # Very short labels (e.g. R) create excessive incidental matches.
    if len(normalized) < 2:
        return None
    tokens = normalized.split()
    body = r"\s+".join(re.escape(token) for token in tokens)
    return re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])", re.IGNORECASE)


def read_jsonl_splits(data_dir: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    manifest_path = data_dir / "dataset_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Phase 6.8 dataset manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    label_type = str(manifest.get("label_type", "")).casefold()
    if "silver" not in label_type or "not human-verified" not in label_type:
        raise ValueError("Phase 6.8 source must explicitly identify weak/silver, non-human-verified labels")
    splits: dict[str, list[dict[str, Any]]] = {}
    all_ids: set[str] = set()
    for split in ("train", "validation", "test"):
        path = data_dir / f"{split}.jsonl"
        if not path.is_file():
            raise FileNotFoundError(f"Required split missing: {path}")
        rows: list[dict[str, Any]] = []
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON") from exc
            rid = str(row.get("record_id", "")).strip()
            title = str(row.get("title", "")).strip()
            text = str(row.get("text", "")).strip()
            skills = row.get("skills")
            if not rid or not title or not text:
                raise ValueError(f"{path.name}:{line_no}: record_id, title and text are required")
            if rid in all_ids:
                raise ValueError(f"Duplicate record_id across splits: {rid}")
            if not isinstance(skills, list) or any(not isinstance(x, str) or not x.strip() for x in skills):
                raise ValueError(f"{path.name}:{line_no}: skills must be an array of non-empty strings")
            if str(row.get("label_quality", "")).upper() != "WEAK_SILVER_LABEL":
                raise ValueError(f"{path.name}:{line_no}: unexpected source label provenance")
            all_ids.add(rid)
            rows.append({
                "record_id": rid, "title": title, "source": str(row.get("source", "")).strip(),
                "text": text, "source_skills": list(dict.fromkeys(" ".join(x.split()) for x in skills)),
            })
        if not rows:
            raise ValueError(f"Split is empty: {path}")
        splits[split] = rows
    return splits, manifest


def build_taxonomy_lookup(known_labels: set[str], esco_path: Path) -> dict[str, set[str]]:
    if not esco_path.is_file():
        raise FileNotFoundError(f"ESCO skill catalogue not found: {esco_path}")
    normalized_labels: dict[str, set[str]] = defaultdict(set)
    for label in known_labels:
        normalized_labels[normalize_phrase(label)].add(label)
    lookup: dict[str, set[str]] = defaultdict(set)
    with esco_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"canonical_label", "aliases"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("ESCO file requires canonical_label and aliases columns")
        for row in reader:
            variants = [row.get("canonical_label", "")] + (row.get("aliases", "") or "").split("|")
            matched: set[str] = set()
            for variant in variants:
                key = normalize_phrase(variant)
                matched.update(normalized_labels.get(key, set()))
            if not matched:
                continue
            for variant in variants:
                key = normalize_phrase(variant)
                if key and len(key) >= 2 and len(key.split()) <= 8:
                    lookup[key].update(matched)
    return dict(lookup)


def build_jobspiq_lookup(known_labels: set[str], jobspiq_path: Path) -> dict[str, set[str]]:
    if not jobspiq_path.is_file():
        raise FileNotFoundError(f"Jobspiq skill-demand file not found: {jobspiq_path}")
    normalized_labels: dict[str, set[str]] = defaultdict(set)
    for label in known_labels:
        normalized_labels[normalize_phrase(label)].add(label)
    lookup: dict[str, set[str]] = defaultdict(set)
    with jobspiq_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "skill" not in (reader.fieldnames or []):
            raise ValueError("Jobspiq file requires a skill column")
        for row in reader:
            skill = row.get("skill", "")
            key = normalize_phrase(skill)
            if key and len(key) >= 2 and len(key.split()) <= 8:
                lookup[key].update(normalized_labels.get(key, set()))
    return dict(lookup)


_PHRASE_INDEX_CACHE: dict[int, tuple[dict[tuple[str, ...], set[str]], int]] = {}


def find_matches(text: str, lookup: dict[str, set[str]]) -> set[str]:
    cache_key = id(lookup)
    cached = _PHRASE_INDEX_CACHE.get(cache_key)
    if cached is None:
        phrase_tokens: dict[tuple[str, ...], set[str]] = {}
        max_words = 1
        for phrase, labels in lookup.items():
            parts = tuple(phrase.split())
            if not parts or len(phrase) < 2 or len(parts) > 8:
                continue
            phrase_tokens.setdefault(parts, set()).update(labels)
            max_words = max(max_words, len(parts))
        cached = (phrase_tokens, max_words)
        _PHRASE_INDEX_CACHE[cache_key] = cached
    phrase_tokens, max_words = cached
    tokens = normalize_phrase(text).split()
    found: set[str] = set()
    # Token n-gram lookup avoids a regex scan for every taxonomy phrase.
    for size in range(1, min(max_words, len(tokens)) + 1):
        for start in range(0, len(tokens) - size + 1):
            found.update(phrase_tokens.get(tuple(tokens[start:start + size]), set()))
    return found


def label_record(
    row: dict[str, Any],
    esco_lookup: dict[str, set[str]],
    jobspiq_lookup: dict[str, set[str]],
    min_votes: int = DEFAULT_MIN_VOTES,
    min_score: float = DEFAULT_MIN_SCORE,
) -> dict[str, Any]:
    source = set(row["source_skills"])
    esco = find_matches(row["text"], esco_lookup)
    jobspiq = find_matches(row["text"], jobspiq_lookup)
    candidates = source | esco | jobspiq
    accepted: list[str] = []
    evidence: dict[str, dict[str, Any]] = {}
    for label in sorted(candidates, key=str.casefold):
        votes = {
            "source_silver": label in source,
            "esco_phrase": label in esco,
            "jobspiq_phrase": label in jobspiq,
        }
        active = [name for name, fired in votes.items() if fired]
        score = sum(LF_WEIGHTS[name] for name in active)
        keep = len(active) >= min_votes and score >= min_score
        evidence[label] = {
            "votes": votes,
            "vote_count": len(active),
            "weighted_score": round(score, 4),
            "accepted": keep,
        }
        if keep:
            accepted.append(label)
    return {
        "record_id": row["record_id"],
        "title": row["title"],
        "source": row["source"],
        "text": row["text"],
        "skills": accepted,
        "label_quality": "WEAK_SUPERVISION_CONSENSUS_NOT_HUMAN_VERIFIED",
        "label_evidence": {label: evidence[label] for label in accepted},
        "candidate_label_count": len(candidates),
        "accepted_label_count": len(accepted),
        "lf_fired": {
            "source_silver": bool(source),
            "esco_phrase": bool(esco),
            "jobspiq_phrase": bool(jobspiq),
        },
        "lf_label_sets": {
            "source_silver": sorted(source, key=str.casefold),
            "esco_phrase": sorted(esco, key=str.casefold),
            "jobspiq_phrase": sorted(jobspiq, key=str.casefold),
        },
    }


def generate_dataset(
    data_dir: Path = DEFAULT_DATA_DIR,
    esco_path: Path = DEFAULT_ESCO,
    jobspiq_path: Path = DEFAULT_JOBSPIQ,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    report_path: Path = DEFAULT_REPORT,
    label_report_path: Path = DEFAULT_LABEL_REPORT,
    min_votes: int = DEFAULT_MIN_VOTES,
    min_score: float = DEFAULT_MIN_SCORE,
    overwrite: bool = False,
) -> dict[str, Any]:
    if min_votes < 2 or min_votes > 3:
        raise ValueError("min_votes must be between 2 and 3 for multi-source consensus")
    if not 0.0 < min_score <= 1.0:
        raise ValueError("min_score must be greater than 0 and at most 1")
    expected_outputs = [
        output_dir / "train.jsonl", output_dir / "validation.jsonl",
        output_dir / "test.jsonl", output_dir / "dataset_manifest.json",
        report_path, label_report_path,
    ]
    existing = [str(p) for p in expected_outputs if p.exists()]
    if existing and not overwrite:
        raise FileExistsError("Phase 6.12 outputs already exist; back them up and use --overwrite intentionally: " + ", ".join(existing))

    splits, source_manifest = read_jsonl_splits(data_dir)
    all_rows = [row for split in ("train", "validation", "test") for row in splits[split]]
    known_labels = {skill for row in all_rows for skill in row["source_skills"]}
    esco_lookup = build_taxonomy_lookup(known_labels, esco_path)
    jobspiq_lookup = build_jobspiq_lookup(known_labels, jobspiq_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    label_counter: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    lf_record_coverage: Counter[str] = Counter()
    lf_label_coverage: Counter[str] = Counter()
    total_candidates = total_accepted = records_with_labels = 0
    split_stats: dict[str, Any] = {}
    all_labeled: list[dict[str, Any]] = []

    for split, rows in splits.items():
        labeled = [label_record(row, esco_lookup, jobspiq_lookup, min_votes, min_score) for row in rows]
        path = output_dir / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as handle:
            for item in labeled:
                # Keep training schema concise but preserve per-label provenance.
                out = {k: item[k] for k in ("record_id", "title", "source", "text", "skills", "label_quality", "label_evidence")}
                handle.write(json.dumps(out, ensure_ascii=False) + "\n")
        split_stats[split] = {
            "record_count": len(labeled),
            "records_with_consensus_labels": sum(bool(x["skills"]) for x in labeled),
            "records_without_consensus_labels": sum(not x["skills"] for x in labeled),
            "accepted_label_mentions": sum(len(x["skills"]) for x in labeled),
            "mean_labels_per_record": round(sum(len(x["skills"]) for x in labeled) / len(labeled), 4),
        }
        for item in labeled:
            all_labeled.append(item)
            total_candidates += item["candidate_label_count"]
            total_accepted += item["accepted_label_count"]
            records_with_labels += bool(item["skills"])
            for label in item["skills"]:
                label_counter[label] += 1
            for lf, fired in item["lf_fired"].items():
                if fired:
                    lf_record_coverage[lf] += 1
            for lf, labels in item["lf_label_sets"].items():
                lf_label_coverage[lf] += len(labels)
            for src in item["lf_label_sets"]["source_silver"]:
                source_counts[src] += 1

    label_rows = []
    for label, count in sorted(label_counter.items(), key=lambda x: (-x[1], x[0].casefold())):
        label_rows.append({"skill": label, "consensus_record_count": count})
    label_report_path.parent.mkdir(parents=True, exist_ok=True)
    with label_report_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["skill", "consensus_record_count"])
        writer.writeheader()
        writer.writerows(label_rows)

    total_records = len(all_labeled)
    lf_metrics = {}
    for lf in LF_WEIGHTS:
        lf_metrics[lf] = {
            "weight": LF_WEIGHTS[lf],
            "records_with_any_label": lf_record_coverage[lf],
            "record_coverage": round(lf_record_coverage[lf] / total_records, 6) if total_records else 0.0,
            "candidate_label_mentions": lf_label_coverage[lf],
        }

    pairwise = {}
    for left, right in (("source_silver", "esco_phrase"), ("source_silver", "jobspiq_phrase"), ("esco_phrase", "jobspiq_phrase")):
        both = only_left = only_right = 0
        for item in all_labeled:
            a = set(item["lf_label_sets"][left])
            b = set(item["lf_label_sets"][right])
            both += len(a & b)
            only_left += len(a - b)
            only_right += len(b - a)
        union = both + only_left + only_right
        pairwise[f"{left}__{right}"] = {
            "shared_label_mentions": both,
            "left_only_label_mentions": only_left,
            "right_only_label_mentions": only_right,
            "jaccard_label_agreement": round(both / union, 6) if union else 0.0,
        }

    manifest = {
        "phase": "6.12",
        "status": "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED",
        "dataset_name": "THRIVYA JD skill multi-source weak-supervision consensus dataset",
        "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
        "source_dataset_manifest": str(data_dir / "dataset_manifest.json"),
        "source_dataset_manifest_sha256": sha256_file(data_dir / "dataset_manifest.json"),
        "source_test_and_train_data_are_preserved": True,
        "record_count": total_records,
        "split_counts": split_stats,
        "source_files": {
            "phase6_8_dataset_dir": str(data_dir),
            "esco_skills": str(esco_path),
            "esco_sha256": sha256_file(esco_path),
            "jobspiq_skill_demand": str(jobspiq_path),
            "jobspiq_sha256": sha256_file(jobspiq_path),
        },
        "algorithm": {
            "type": "deterministic multi-source weak-supervision weighted voting",
            "labeling_functions": {
                "source_silver": "Original KeerthanShetty generated skill label",
                "esco_phrase": "Exact normalized phrase evidence from ESCO canonical labels and aliases appearing in JD text",
                "jobspiq_phrase": "Exact normalized Jobspiq skill phrase appearing in JD text",
            },
            "weights": LF_WEIGHTS,
            "minimum_distinct_labeling_functions": min_votes,
            "minimum_weighted_vote_score": min_score,
            "matching": "Exact phrase match after case folding and punctuation/whitespace normalization; no fuzzy or semantic matching",
            "short_phrase_policy": "Phrases shorter than two normalized characters are excluded to reduce incidental matches",
            "threshold_rationale": "Require at least two distinct sources and weighted support >= configured threshold; no single source can independently create a retained label.",
        },
        "quality_metrics": {
            "records_with_consensus_labels": int(records_with_labels),
            "record_coverage": round(records_with_labels / total_records, 6) if total_records else 0.0,
            "records_without_consensus_labels": total_records - int(records_with_labels),
            "candidate_label_mentions": total_candidates,
            "accepted_consensus_label_mentions": total_accepted,
            "candidate_acceptance_rate": round(total_accepted / total_candidates, 6) if total_candidates else 0.0,
            "unique_consensus_labels": len(label_counter),
            "mean_consensus_labels_per_record": round(total_accepted / total_records, 4) if total_records else 0.0,
            "labeling_function_coverage": lf_metrics,
            "pairwise_label_agreement": pairwise,
        },
        "outputs": {
            "dataset_dir": str(output_dir),
            "label_metrics_csv": str(label_report_path),
            "quality_report_json": str(report_path),
        },
        "limitations": [
            "This is automated weak supervision, not human ground truth.",
            "The source silver labels are generated labels and may contain omissions or incorrect requirements.",
            "Exact phrase presence does not prove a skill is mandatory; negation and contextual role semantics are not fully resolved.",
            "ESCO and Jobspiq coverage is limited to exact mapped labels in the source skill vocabulary.",
            "Metrics in this report describe coverage, consensus and agreement, not label precision or real-world extraction accuracy.",
        ],
        "deployment": {"model_trained": False, "model_activated": False, "database_modified": False, "taxonomy_modified": False},
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--esco", type=Path, default=DEFAULT_ESCO)
    parser.add_argument("--jobspiq", type=Path, default=DEFAULT_JOBSPIQ)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--label-report", type=Path, default=DEFAULT_LABEL_REPORT)
    parser.add_argument("--min-votes", type=int, default=DEFAULT_MIN_VOTES)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = generate_dataset(
            data_dir=args.data_dir, esco_path=args.esco, jobspiq_path=args.jobspiq,
            output_dir=args.output_dir, report_path=args.report,
            label_report_path=args.label_report, min_votes=args.min_votes,
            min_score=args.min_score, overwrite=args.overwrite,
        )
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"PHASE 6.12 BLOCKED: {exc}", file=sys.stderr)
        return 2
    q = report["quality_metrics"]
    print("THRIVYA Phase 6.12 automated weak-supervision dataset generation")
    print(f"Records: {report['record_count']}")
    print(f"Consensus labels: {q['accepted_consensus_label_mentions']}")
    print(f"Unique skills: {q['unique_consensus_labels']}")
    print(f"Record coverage: {q['record_coverage']:.2%}")
    print(f"Candidate acceptance rate: {q['candidate_acceptance_rate']:.2%}")
    print(f"Status: {report['status']}")
    print(f"Dataset: {report['outputs']['dataset_dir']}")
    print(f"Quality report: {report['outputs']['quality_report_json']}")
    print(f"Label metrics: {report['outputs']['label_metrics_csv']}")
    print("Labels are algorithmically generated weak supervision, NOT human ground truth.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
