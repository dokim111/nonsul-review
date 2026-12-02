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
    for row in rows:
        if row["answer_id"] in seen:
            raise ValueError("duplicate independent answer id")
        seen.add(row["answer_id"])
        gold = row["levels"]
        if not isinstance(gold, dict) or not gold:
            raise ValueError("human criterion labels required")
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
    return {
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
