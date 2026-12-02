"""Empirical reliability bins fitted on human-labelled answers, distinct from test data."""

from pathlib import Path

from .common import digest, load, num
from .scoring import REVIEW


def settings(result):
    routing = result.get("routing") or {}
    return {
        "provider": result["provider"],
        "requested_model": result["requested_model"],
        "response_model": result.get("response_model"),
        "laya_repo": routing.get("repo"),
        "raw_threshold": result.get("raw_threshold", 0),
        "protocol": "choice-evidence-v1",
    }


def bucket(p):
    return str(min(4, int(float(num(p)) * 5)))


def _record(table, p, correct):
    row = table.setdefault(bucket(p), {"n": 0, "correct": 0})
    row["n"] += 1
    row["correct"] += int(correct)


def fit(manifest, tolerance=0.1, min_support=20):
    if not 0 <= num(tolerance) <= 1 or min_support < 1:
        raise ValueError("invalid normalized tolerance or minimum support")
    base = Path(manifest)
    rows = load(base)
    seen = set()
    items = {}
    totals = {}
    config = None
    for row in rows:
        if row.get("score_file") is None:
            continue
        result = load(base.parent / row["score_file"])
        if result["status"] == "expert_final" or result.get("is_demo"):
            raise ValueError("fit requires original model predictions and separate expert labels")
        key = result["answer_hash"]
        if key in seen:
            raise ValueError("duplicate calibration answer")
        seen.add(key)
        if config is None:
            config = settings(result)
        elif config != settings(result):
            raise ValueError("fit one judge configuration at a time")
        if set(row["levels"]) != {it["id"] for it in result["items"]}:
            raise ValueError("gold labels missing or extra")
        if row.get("rubric_hash") and row["rubric_hash"] != result["rubric_hash"]:
            raise ValueError("gold rubric mismatch")
        if not 0 <= num(row["total"]) <= num(result["maximum"]):
            raise ValueError("invalid reference total")
        signals = []
        for item in result["items"]:
            if item["points"] is None or item["level"] == REVIEW:
                continue
            x = item["raw_probability"]
            _record(items, x, item["level"] == row["levels"][item["id"]])
            signals.append(x)
        if result["total"] is not None and signals:
            _record(
                totals,
                min(signals),
                abs(result["total"] - row["total"]) <= tolerance * result["maximum"],
            )
    if not items:
        raise ValueError("no human-labelled scored items")
    return {
        "config": config,
        "minimum_bin_support": min_support,
        "normalized_total_tolerance": tolerance,
        "item_bins": items,
        "total_bins": totals,
        "training_answer_hashes": sorted(seen),
        "description": "Observed agreement per 0.2-wide bin; total signal is lowest accepted item probability.",
    }


def apply(table, result):
    from copy import deepcopy

    if (
        result.get("is_demo")
        or result["status"] == "expert_final"
        or settings(result) != table["config"]
    ):
        raise ValueError("prediction and calibration model/configuration must match")
    if result["answer_hash"] in table["training_answer_hashes"]:
        raise ValueError("calibration answer reused for inference/evaluation")
    output = deepcopy(result)
    probs = []

    def estimate(group, p):
        stat = table[group].get(bucket(p), {"n": 0})
        return (
            stat["correct"] / stat["n"] if stat["n"] >= table["minimum_bin_support"] else None,
            stat["n"],
        )

    for item in output["items"]:
        if item["points"] is not None:
            p = item["raw_probability"]
            probs.append(p)
            item["calibrated_agreement"], item["calibration_bin_n"] = estimate("item_bins", p)
    if output["total"] is not None and probs:
        output["calibrated_total_agreement"], output["total_calibration_bin_n"] = estimate(
            "total_bins", min(probs)
        )
    output["normalized_total_tolerance"] = table["normalized_total_tolerance"]
    output["calibration_hash"] = digest(table)
    return output
