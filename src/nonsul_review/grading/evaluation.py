"""Report denominators, abstentions, model agreement and conditional score error."""

from pathlib import Path

from .common import load, num


def evaluate(manifest):
    p = Path(manifest)
    rows = load(p)
    if not isinstance(rows, list) or not rows:
        raise ValueError("evaluation manifest must be a nonempty list")
    item_n = accepted = correct = complete = 0
    errors = []
    brier = []
    seen = set()
    stratified = {}
    ordered_levels = ("none", "partial", "full")
    use_ordered_levels = all(
        isinstance(row.get("levels"), dict)
        and all(level in ordered_levels for level in row["levels"].values())
        for row in rows
    )
    confusion = {level: dict.fromkeys(ordered_levels, 0) for level in ordered_levels}
    gold_counts = dict.fromkeys(ordered_levels, 0)
    for row in rows:
        if row["answer_id"] in seen:
            raise ValueError("duplicate independent answer id")
        seen.add(row["answer_id"])
        gold = row["levels"]
        if not isinstance(gold, dict) or not gold:
            raise ValueError("human criterion labels required")
        if use_ordered_levels:
            for level in gold.values():
                gold_counts[level] += 1
        item_n += len(gold)
        if row.get("score_file") is None:
            continue
        result = load(p.parent / row["score_file"])
        if result["status"] == "expert_final" or result.get("is_demo"):
            raise ValueError("use real, pre-review model proposals for accuracy")
        ids = {it["id"] for it in result["items"]}
        if ids != set(gold):
            raise ValueError("gold and predicted rubric IDs do not match")
        if row.get("rubric_hash") and row["rubric_hash"] != result["rubric_hash"]:
            raise ValueError("gold rubric hash mismatch")
        if result["total"] is not None:
            if not 0 <= num(row["total"]) <= num(result["maximum"]):
                raise ValueError("invalid gold total")
            complete += 1
            errors.append(abs(result["total"] - row["total"]) / result["maximum"])
        for it in result["items"]:
            if it["points"] is None:
                continue
            if use_ordered_levels:
                predicted = it["level"]
                if predicted in ordered_levels:
                    confusion[gold[it["id"]]][predicted] += 1
                else:
                    use_ordered_levels = False
            accepted += 1
            hit = int(it["level"] == gold[it["id"]])
            correct += hit
            prob = it["raw_probability"]
            if prob is not None:
                brier.append((prob - hit) ** 2)
                bucket = min(int(prob * 5), 4)
                stat = stratified.setdefault(str(bucket), {"items": 0, "agree": 0, "sum_raw": 0})
                stat["items"] += 1
                stat["agree"] += hit
                stat["sum_raw"] += prob
    metrics = {
        "answers": len(seen),
        "fully_scored": complete,
        "criteria": item_n,
        "scored_criteria": accepted,
        "coverage": accepted / item_n,
        "agreement_among_scored": correct / accepted if accepted else None,
        "scored_and_agree_over_all": correct / item_n,
        "normalized_total_MAE_among_complete": sum(errors) / len(errors) if errors else None,
        "selected_level_Brier_among_scored": sum(brier) / len(brier) if brier else None,
        "raw_probability_bins_width_0.2": stratified,
    }

    if use_ordered_levels:
        too_low = sum(
            confusion[actual][pred]
            for index, actual in enumerate(ordered_levels)
            for pred in ordered_levels[:index]
        )
        too_high = sum(
            confusion[actual][pred]
            for index, actual in enumerate(ordered_levels)
            for pred in ordered_levels[index + 1 :]
        )
        metrics["ordinal_diagnostics"] = {
            "order": list(ordered_levels),
            "reference_counts_all": gold_counts,
            "confusion_scored_rows_reference": confusion,
            "withheld_or_missing_by_reference": {
                ref: gold_counts[ref] - sum(confusion[ref].values()) for ref in ordered_levels
            },
            "always_full_correct_among_scored": sum(confusion["full"].values()),
            "always_full_correct_all": gold_counts["full"],
            "undergraded": too_low,
            "overgraded": too_high,
        }
    return metrics
