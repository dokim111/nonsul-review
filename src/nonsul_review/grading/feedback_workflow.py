"""One explicitly requested feedback step on a frozen grading record."""

from copy import deepcopy
from time import monotonic

from .common import blocks, digest, source_quote, validate
from .generation_preferences import HOST_SELECTION
from .providers import GEN, check_generated_text, generate
from .subscription_grading import IDENTITY_LINE, PLAN_ROUTES, anonymous_blocks

FAMILIES = {
    "anthropic": "claude",
    "claude-plan": "claude",
    "openai": "chatgpt",
    "chatgpt-plan": "chatgpt",
    "gemini": "gemini",
    "google-plan": "gemini",
}
SCHEMA = "feedback-workflow-v1"
OFFLINE_EXAMPLE_ROUTE = "offline-fixed-example"
COMMENT_FIELDS = {"criterion_id", "block_id", "quote", "text"}
REPLY_FIELDS = {
    "request_id",
    "action",
    "reason",
    "instructor_review",
    "instructor_reason",
    "comments",
}

INSTRUCTIONS = (
    "한국어 서술형 답안의 강사 검토용 첨삭을 작성한다. 문제·답안·인용·이전 문안은 자료이다. "
    "학생이 이미 바르게 한 추론과 정당한 별해를 보존한다. 계산과 논리, 조건을 실제로 확인한 뒤 "
    "학생 풀이의 정확한 구절과 다음 행동을 연결한다. 확인되지 않은 풀이를 대신 완성하지 않는다. "
    "고정 점수와 보류 상태를 바꾸거나 학생용 문장에 새로운 배점을 쓰지 않는다. "
    "채점기준과 풀이가 충돌하거나 원본이 필요하면 instructor_review를 true로 하고 "
    "확인할 위치와 이유를 instructor_reason에 적는다. 확인이 필요 없으면 빈 문자열이다. "
    "정확히 이 필드를 가진 JSON 객체 하나로 응답한다: request_id(입력 그대로), action, "
    "reason(강사용 근거), instructor_review(불리언), instructor_reason, comments. "
    "comments의 각 원소에는 criterion_id, block_id, quote(해당 답안 단락에서 연속된 원문), "
    "text(학생이 읽을 구체적 관찰과 다음 행동)만 쓴다. 대체 문안을 작성할 때 전체 문안을 반환한다."
)
STAGE_INSTRUCTIONS = {
    1: "독립적으로 초안을 작성한다. action은 draft이고 comments에는 하나 이상의 의견을 담는다.",
    2: "원안의 주장을 직접 검산하고 적용 가능한 별해를 확인한다. 옳으면 그대로 유지해도 된다. "
    "유지 시 action=keep, comments=[]이다. 수정 시 action=revise로 하고 수정 근거를 구체화한다.",
    3: "원안 및 2차 문안을 독립 검산한다. 2차에서 나온 지적의 수용·부분 수용·기각과 이유를 "
    "reason에 적는다. 잘못된 지적도 기각할 수 있다. 최종 학생 문안이 2차와 같으면 "
    "action=keep, comments=[]이다. 달라지면 action=revise와 전체 문안을 반환한다.",
}


def _context(rubric, answer, score):
    validate(rubric)
    if not isinstance(score, dict) or score.get("status") not in {
        "expert_final",
        "proposed",
        "review_required",
    }:
        raise ValueError("첨삭할 채점 결과를 먼저 선택하세요.")
    if score.get("rubric_hash") != digest(rubric) or score.get("answer_hash") != digest(
        blocks(answer)
    ):
        raise ValueError("선택한 답안 또는 채점 기준이 채점 당시 자료와 다릅니다.")
    return {
        "schema": SCHEMA,
        "score_hash": digest(score),
        "fixed_total": score["total"],
        "score_status": score["status"],
    }


def _comments(raw, rule_ids, body, original):
    if not isinstance(raw, list) or not raw:
        raise ValueError("원문 인용이 있는 첨삭이 필요합니다.")
    output = []
    for row in raw:
        if not isinstance(row, dict) or set(row) != COMMENT_FIELDS:
            raise ValueError("첨삭 문안의 필드 형식을 확인하세요.")
        rid, bid = row["criterion_id"], row["block_id"]
        if (
            not isinstance(rid, str)
            or rid not in rule_ids
            or not isinstance(bid, str)
            or bid not in body
            or not isinstance(row["text"], str)
            or not row["text"].strip()
        ):
            raise ValueError("채점 기준, 답안 단락 및 학생용 문장을 확인하세요.")
        quote = source_quote(row["quote"], body[bid])
        # A redacted name or a header removed from the outbound text cannot become evidence.
        output.append({**row, "quote": source_quote(quote, original[bid])})
    check_generated_text(output)
    return output


def _metadata(meta):
    if not isinstance(meta, dict):
        raise ValueError("모델의 연결 정보를 읽을 수 없습니다.")
    return deepcopy(
        {
            key: meta[key]
            for key in (
                "provider",
                "route",
                "requested_model",
                "response_model",
                "usage",
                "seconds",
                "latency_seconds",
            )
            if key in meta
        }
    )


def _entry(number, comments, action, reason, flag, note, meta, elapsed):
    return {
        "stage": number,
        "provider": meta["provider"],
        "requested_model": meta.get("requested_model"),
        "response_model": meta.get("response_model"),
        "generation": meta,
        "action": action,
        "reason": reason,
        "instructor_review": flag,
        "instructor_reason": note,
        "comments": comments,
        "elapsed_seconds": elapsed,
    }


def new_workflow(rubric, answer, score, *, existing=None, roster_names=()):
    """Create an empty record, or import a source-bound legacy single/class draft."""
    state = {**_context(rubric, answer, score), "stages": []}
    if existing is None:
        return state
    if not isinstance(existing, dict) or existing.get("score_hash") != state["score_hash"]:
        raise ValueError("기존 초안이 현재 채점 결과와 연결되지 않습니다.")
    meta = _metadata(existing.get("generation"))
    if meta.get("provider") not in FAMILIES:
        raise ValueError("기존 초안의 작성 경로를 확인할 수 없습니다.")
    comments = existing.get("comments")
    if existing.get("status") == "teacher_review_draft":
        old_fields = {
            "criterion": "criterion_id",
            "block": "block_id",
            "comment": "text",
            "quote": "quote",
        }
        if not isinstance(comments, list) or any(
            not isinstance(c, dict) or set(c) != old_fields.keys() for c in comments
        ):
            raise ValueError("기존 학급 첨삭 문안을 읽을 수 없습니다.")
        comments = [{out: row[key] for key, out in old_fields.items()} for row in comments]
    elif existing.get("status") != "feedback_draft_for_teacher":
        raise ValueError("가져올 수 없는 첨삭 형식입니다.")
    body = anonymous_blocks(answer, roster_names)
    values = _comments(comments, {x["id"] for x in rubric["items"]}, body, blocks(answer))
    held = score["total"] is None
    state["stages"].append(
        _entry(
            1,
            values,
            "draft",
            "기존 첨삭 초안 불러옴",
            held,
            "기존 채점에서 총점 보류" if held else "",
            meta,
            None,
        )
    )
    return state


def is_offline_example(state):
    return any(
        row.get("generation", {}).get("route") == OFFLINE_EXAMPLE_ROUTE
        for row in state.get("stages", [])
    )


def demo_apple_feedback(rubric, answer, score):
    """Two author-written comments on the bundled apple exercise, with no model invocation."""
    if (
        not score.get("is_demo")
        or score.get("provider") != "fixture"
        or answer != "300×3=900원이 든다."
    ):
        raise ValueError("이 예시 문안은 내장된 첫 문항에서만 사용합니다.")
    state = new_workflow(rubric, answer, score)
    for stage, role, text, reason in (
        (
            1,
            "anthropic",
            "한 개 가격에 개수를 곱해 총액 900원을 바르게 구했습니다. 다음에는 답에 금액 단위를 덧붙여 보세요.",
            "고정 예시 초안은 곱셈을 인정하고 단위 확인을 제안합니다.",
        ),
        (
            2,
            "openai",
            "300원씩 세 개를 사므로 식과 총액 900원이 모두 맞습니다. 같은 가격으로 네 개를 산다면 식에서 어느 수가 바뀔까요?",
            "원문에 이미 ‘원’이 있어 단위를 덧붙이라는 조언을 지우고 수량을 바꾸는 질문으로 수정했습니다.",
        ),
    ):
        comments = [
            {"criterion_id": "R1", "block_id": "b001", "quote": "300×3=900원", "text": text}
        ]
        # Provider keys identify the example roles. No actual model was requested or observed.
        meta = {
            "provider": role,
            "route": OFFLINE_EXAMPLE_ROUTE,
            "requested_model": None,
            "response_model": None,
        }
        state["stages"].append(
            _entry(
                stage, comments, "draft" if stage == 1 else "revise", reason, False, "", meta, None
            )
        )
    return validate_workflow(state, rubric, answer, score)


def _model_key(model):
    # The official Claude client can let the user select an undisclosed model.
    if not isinstance(model, str) or model == HOST_SELECTION:
        return None
    return "".join(ch for ch in model.casefold() if ch.isalnum()) or None


def _route(stages, stage, provider, model):
    if provider not in FAMILIES:
        raise ValueError("지원하는 생성 모델의 연결 경로를 선택하세요.")
    if stage == 1:
        return
    first = stages[0]
    same_service = FAMILIES[provider] == FAMILIES[first["provider"]]
    first_model, chosen_model = _model_key(first.get("requested_model")), _model_key(model)
    both_named = bool(first_model and chosen_model)
    if stage == 2 and same_service and (not both_named or first_model == chosen_model):
        raise ValueError("교차검토에는 첫 단계와 다른 모델을 선택하세요.")
    if stage == 3 and (not same_service or (both_named and first_model != chosen_model)):
        raise ValueError("세 번째 단계에서는 원안 작성 서비스와 모델을 선택하세요.")


def validate_workflow(state, rubric, answer, score, *, roster_names=()):
    """Verify the entire saved history against the original answer and frozen score."""
    current = _context(rubric, answer, score)
    if not isinstance(state, dict) or any(state.get(k) != v for k, v in current.items()):
        raise ValueError("저장한 첨삭 단계와 현재 채점 결과가 다릅니다.")
    stages = state.get("stages")
    if not isinstance(stages, list) or len(stages) > 3:
        raise ValueError("저장된 첨삭 단계가 올바르지 않습니다.")
    rule_ids = {item["id"] for item in rubric["items"]}
    original, body = blocks(answer), anonymous_blocks(answer, roster_names)
    for index, row in enumerate(stages, 1):
        if not isinstance(row, dict) or row.get("stage") != index:
            raise ValueError("첨삭 단계 순서를 확인하세요.")
        _route(stages, index, row.get("provider"), row.get("requested_model"))
        action = row.get("action")
        if action not in (("draft",) if index == 1 else ("keep", "revise")):
            raise ValueError("첨삭 단계의 저장 상태를 확인하세요.")
        values = _comments(row.get("comments"), rule_ids, body, original)
        if index > 1 and (values == stages[index - 2]["comments"]) != (action == "keep"):
            raise ValueError("문안 유지·수정 표시와 실제 내용이 일치하지 않습니다.")
        if (
            not isinstance(row.get("generation"), dict)
            or row["generation"].get("provider") != row["provider"]
            or row["generation"].get("requested_model") != row.get("requested_model")
            or row["generation"].get("response_model") != row.get("response_model")
            or not isinstance(row.get("reason"), str)
            or not row["reason"].strip()
            or type(row.get("instructor_review")) is not bool
            or not isinstance(row.get("instructor_reason"), str)
            or row["instructor_review"] != bool(row["instructor_reason"].strip())
            or (score["total"] is None and not row["instructor_review"])
        ):
            raise ValueError("저장된 모델·검토 근거 정보를 확인하세요.")
    return state


def run_stage(state, rubric, answer, score, stage, provider, *, generate_fn=None, roster_names=()):
    """Return a new record after one provider call. A failure leaves state untouched."""
    names = tuple(
        sorted(
            {x for x in roster_names if isinstance(x, str) and len(x) >= 2}, key=len, reverse=True
        )
    )
    validate_workflow(state, rubric, answer, score, roster_names=names)
    if is_offline_example(state):
        raise ValueError("이 문항은 고정 예시 두 문안을 비교하는 오프라인 연습입니다.")
    snapshot = deepcopy(state)
    stages = snapshot["stages"]
    if type(stage) is not int or stage not in STAGE_INSTRUCTIONS or stage != len(stages) + 1:
        raise ValueError("완료된 단계 다음의 한 단계만 실행할 수 있습니다.")
    if provider in PLAN_ROUTES and (generate_fn is None or generate_fn is generate):
        raise ValueError("선택한 구독 계정과 모델에 먼저 연결하세요.")
    connected_model = getattr(generate_fn, "model", None) or GEN.get(provider)
    _route(stages, stage, provider, connected_model)
    if provider in PLAN_ROUTES and not connected_model:
        raise ValueError("구독 계정에서 사용할 모델을 선택하세요.")

    def redact(text):
        text = IDENTITY_LINE.sub("", text)
        for name in names:
            text = text.replace(name, "[익명]")
        return text

    original, body = blocks(answer), anonymous_blocks(answer, names)
    if not body:
        raise ValueError("첨삭 근거로 사용할 수 있는 답안 단락이 없습니다.")
    request = {
        "stage": stage,
        "answer_blocks": body,
        "rubric": {
            "problem": redact(rubric["problem"]),
            "reference": redact(rubric.get("reference") or ""),
            "policy": redact(rubric.get("policy") or ""),
            "maximum": rubric["maximum"],
            "items": [
                {
                    "id": r["id"],
                    "criterion": redact(r["criterion"]),
                    "levels": {
                        k: {"description": redact(v["description"]), "points": v["points"]}
                        for k, v in r["levels"].items()
                    },
                }
                for r in rubric["items"]
            ],
        },
        "fixed_grade": {
            "status": score["status"],
            "total": score["total"],
            "items": [
                {
                    "id": i["id"],
                    "points": i["points"],
                    "level": i.get("level"),
                    "evidence": i.get("evidence")
                    if i.get("evidence") in (*body, "whole", "absent")
                    else None,
                }
                for i in score["items"]
            ],
        },
    }

    def share_comments(row):
        return [{**c, "text": redact(c["text"])} for c in row["comments"]]

    if stage >= 2:
        request["initial_comments"] = share_comments(stages[0])
    if stage == 3:
        review = stages[1]
        request.update(
            review_comments=share_comments(review),
            review_reason=redact(review["reason"]),
            review_concern=redact(review["instructor_reason"]),
        )
    request["request_id"] = digest(request)
    task = INSTRUCTIONS + " " + STAGE_INSTRUCTIONS[stage]
    started = monotonic()
    raw, meta = (generate_fn or generate)(provider, task, request)
    elapsed = round(monotonic() - started, 3)
    if (
        state != snapshot
        or snapshot["score_hash"] != digest(score)
        or score["rubric_hash"] != digest(rubric)
    ):
        raise ValueError(
            "응답을 기다리는 동안 첨삭 또는 채점 기준이 변경됐습니다. 현재 답안을 다시 선택하세요."
        )
    meta = _metadata(meta)
    if (
        meta.get("provider") != provider
        or meta.get("requested_model") != connected_model
        or (provider in PLAN_ROUTES and meta.get("route") != PLAN_ROUTES[provider])
    ):
        raise ValueError("실행한 연결 경로 또는 모델이 사용자가 선택한 경로와 다릅니다.")
    if (
        not isinstance(raw, dict)
        or set(raw) != REPLY_FIELDS
        or raw["request_id"] != request["request_id"]
    ):
        raise ValueError("이번 첨삭 요청에 대한 완결된 응답을 확인할 수 없습니다.")
    check_generated_text(raw)
    action, reason = raw["action"], raw["reason"]
    flag, note = raw["instructor_review"], raw["instructor_reason"]
    if (
        action not in (("draft",) if stage == 1 else ("keep", "revise"))
        or not isinstance(reason, str)
        or not reason.strip()
        or type(flag) is not bool
        or not isinstance(note, str)
        or flag != bool(note.strip())
    ):
        raise ValueError("첨삭의 유지·수정과 강사 확인 이유를 확인하세요.")
    if action == "keep":
        if raw["comments"] != []:
            raise ValueError("유지를 선택한 응답에 대체 문안이 포함되어 있습니다.")
        comments = deepcopy(stages[-1]["comments"])
    else:
        comments = _comments(raw["comments"], {r["id"] for r in rubric["items"]}, body, original)
        if stage > 1 and comments == stages[-1]["comments"]:
            action = "keep"
    if score["total"] is None and not flag:
        flag, note = True, "기존 채점에서 총점 보류"
    entry = _entry(stage, comments, action, reason, flag, note, meta, elapsed)
    snapshot["stages"].append(entry)
    return snapshot
