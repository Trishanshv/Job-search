"""Measure local fit evidence and ranking on a privately held, labelled job sample."""

import argparse
import json
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter

from job_search.fit import MODELS, FitError, OllamaClient, validate_report
from job_search.matching import assess


def _precision_top(rows, limit=10):
    top = rows[:limit]
    return sum(row["label"] == "eligible" for row in top) / len(top) if top else 0


def evaluate(client, model, sample):
    model_id = client.digest(model)
    elapsed, rows = [], []
    field_total = field_hits = valid = peak_model_vram = 0
    order = {"match": 0, "review": 1, "exclude": 2}
    for item in sample["jobs"]:
        job, expected = item["job"], item.get("expected", {})
        row = {"label": item["label"], "rules": assess(job, sample["preferences"]).status, "overlap": -1}
        field_total += len(expected)
        start = perf_counter()
        try:
            report = validate_report(client.analyze(model, job, sample["facts"]), job, sample["facts"])
            valid += 1
            row["overlap"] = len(report["matches"])
            field_hits += sum(any(word.casefold() in (report[field]["value"] + " " + report[field]["evidence"]).casefold()
                                  for word in alternatives) for field, alternatives in expected.items())
        except FitError as error:
            row["error"] = str(error)
        elapsed.append(perf_counter() - start)
        try:
            resident = client._request("/api/ps").get("models", [])
            peak_model_vram = max(peak_model_vram, *(int(info["size_vram"]) for info in resident
                                                   if info.get("name") == model), 0)
        except (FitError, KeyError, TypeError, ValueError, AttributeError):
            pass
        rows.append(row)
        print(f"{model} {len(rows):02}/{len(sample['jobs'])}: {elapsed[-1]:.1f}s"
              + (f" — {row['error']}" if "error" in row else ""), flush=True)
    if client.digest(model) != model_id:
        raise FitError("The model digest changed during the benchmark.")
    eligible = [row for row in rows if row["label"] == "eligible"]
    baseline = sorted(rows, key=lambda row: order[row["rules"]])
    reranked = sorted(rows, key=lambda row: (order[row["rules"]], -row["overlap"]))
    return {
        "model": model, "digest": model_id, "sample_count": len(rows),
        "eligible_count": len(eligible), "valid_count": valid,
        "grounded_target_hits": field_hits, "grounded_targets": field_total,
        "rules_eligible_recall_with_review": sum(row["rules"] != "exclude" for row in eligible) / len(eligible),
        "rules_eligible_recall_matches_only": sum(row["rules"] == "match" for row in eligible) / len(eligible),
        "rules_precision_at_10": _precision_top(baseline), "profile_rank_precision_at_10": _precision_top(reranked),
        "median_seconds": round(median(elapsed), 2),
        "p90_seconds": round(quantiles(elapsed, n=10, method="inclusive")[8], 2),
        "max_reported_model_vram_mib": round(peak_model_vram / (1024 * 1024)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path, help="Local, labelled sample JSON")
    parser.add_argument("--model", action="append", choices=MODELS)
    parser.add_argument("--output", required=True, type=Path, help="Write aggregate metrics JSON")
    args = parser.parse_args()
    sample = json.loads(args.sample.read_text(encoding="utf-8"))
    if len(sample["jobs"]) < 2 or not any(item["label"] == "eligible" for item in sample["jobs"]):
        parser.error("Include at least two labelled postings and at least one eligible posting.")
    client = OllamaClient()
    results = []
    for model in args.model or MODELS:
        results.append(evaluate(client, model, sample))
        args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
