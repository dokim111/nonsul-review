"""Exchange a fixed-rubric class with an owner's chat and validate all decisions locally."""

from __future__ import annotations

import json
import re
import secrets
from copy import deepcopy

from .common import blocks, clean_id, digest
from .exam import _class_inputs, _report, completion_holds
from .exam_workspace import check_result
from .scoring import INSTRUCTIONS, REVIEW, totals

PROVIDERS = {"chatgpt": "ChatGPT", "claude": "Claude", "gemini": "Gemini"}
REQUEST = "subscription_grading_request_v1"
REPLY = "subscription_grading_response_v1"
RULES = (
    INSTRUCTIONS + "이 요청의 모든 students와 questions를 고정 rubrics에 따라 평가하세요. "
    "각 기준의 level은 levels에 적힌 ID 중 하나 또는 판독·판정이 어려우면 review입니다. "
    "evidence에는 해당 학생·문항의 answer_blocks에서 근거 한 개의 ID를 쓰세요. 근거가 없으면 absent를 쓰세요. "
    "응답은 예시 구조의 JSON 한 개로, 모든 학생·문항·평가항목 ID를 각각 정확히 한 번씩 반환하세요. "
    "response_example의 자리표시자를 실제 ID·값으로 바꾸고, 점수와 확률은 쓰지 마세요."
)
IDENTITY_LINE = re.compile(
    r"(?im)^\s*(?:성명|이름|학생명|수험번호|학번|학급|이메일|e-?mail|student id|name)\s*[:：][^\n]*$"
)


def anonymous_blocks(text, names):
    visible = {}
    for key, value in blocks(text).items():
        # Keep block references stable even when a heading contains identifying metadata.
        value = IDENTITY_LINE.sub("", value).strip()
        for name in names:
            if len(name) >= 2:
                value = value.replace(name, "[익명]")
        if value:
            visible[key] = value
    return visible


def _make(exams, provider, model, nonce, roster_names=()):
    if provider not in PROVIDERS or not isinstance(model, str) or len(model) > 120:
        raise ValueError("구독 서비스와 모델 이름(120자 이내)을 확인하세요.")
    cache = {}
    prepared = _class_inputs(exams, "", cache)
    rubrics, students, local = {}, {}, {}
    names = sorted(set(exams) | set(roster_names), key=len, reverse=True)
    for index, (name, questions) in enumerate(prepared.items(), 1):
        sid = f"S{index:03d}"
        students[sid], local[sid] = {}, {}
        for q, _, fixed, rkey in questions:
            if not fixed:
                raise ValueError("모든 문항의 고정 배점표를 먼저 확정하고 문항을 다시 확인하세요.")
            rubric = cache["rubrics"][rkey]
            rid = digest(rubric)
            public_rule = {k: rubric[k] for k in ("problem", "maximum", "policy", "items")}
            rubrics[rid] = public_rule
            qid = clean_id(q["id"])
            students[sid][qid] = {
                "rubric_id": rid,
                "answer_blocks": anonymous_blocks(q["answer"], names),
            }
            local[sid][qid] = (name, q, rubric)
    # A run also binds the local roster and unredacted input. Only its salted digest leaves the app.
    run_id = digest(
        [
            nonce,
            provider,
            model,
            rubrics,
            students,
            [[name, digest(exams[name]["questions"])] for name in exams],
        ]
    )
    return {
        "type": REQUEST,
        "nonce": nonce,
        "run_id": run_id,
        "service": provider,
        "requested_model": model,
        "instructions": RULES,
        "rubrics": rubrics,
        "students": students,
        "response_example": {
            "type": REPLY,
            "run_id": run_id,
            "students": {
                "<학생 ID>": {
                    "<문항 ID>": {
                        "<기준 ID>": {"level": "<등급 ID>", "evidence": "<단락 ID 또는 absent>"}
                    }
                }
            },
        },
    }, local


def prepare_subscription_request(exams, provider, model="", *, roster_names=()):
    """Prepare one unlinkable exchange; retain the returned request file for later import."""
    return _make(exams, provider, model, secrets.token_hex(16), roster_names)[0]


def format_subscription_request(packet):
    return json.dumps(packet, ensure_ascii=False, indent=2, allow_nan=False)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON에 같은 키가 두 번 들어 있습니다.")
        result[key] = value
    return result


def parse_chat_json(text):
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        raise ValueError("JSON 객체가 필요합니다.")
    text = text.strip().lstrip("\ufeff")
    match = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.S | re.I)
    try:
        value = json.loads(match[1] if match else text, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("하나의 완전한 JSON 객체를 선택하거나 붙여넣으세요.") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON 객체가 필요합니다.")
    return value


def _members(obj, expected, where):
    if not isinstance(obj, dict) or set(obj) != set(expected):
        raise ValueError(f"{where}의 필드 또는 ID가 빠졌거나 추가되었습니다.")


def _score(rubric, q, decision, allowed, packet, route, actual_model):
    rules = rubric["items"]
    _members(decision, [r["id"] for r in rules], q["id"] + " 평가 항목")
    original = blocks(q["answer"])
    items = []
    for rule in rules:
        rid = rule["id"]
        selected = decision[rid]
        _members(selected, ("level", "evidence"), f"{q['id']} {rid}")
        level, evidence = selected["level"], selected["evidence"]
        if not isinstance(level, str) or (level != REVIEW and level not in rule["levels"]):
            raise ValueError(f"{q['id']} {rid}에 정의되지 않은 등급입니다.")
        if not isinstance(evidence, str) or (evidence != "absent" and evidence not in allowed):
            raise ValueError(f"{q['id']} {rid}에 없는 근거 단락 ID입니다.")
        flags = []
        if not allowed:
            flags.append("empty_or_missing_answer")
        if level == REVIEW:
            flags.append("judge_abstained")
        elif evidence == "absent" and rule["levels"][level]["points"] > 0:
            flags.append("positive_credit_without_evidence")
        if any("[[판독불가" in text or "[[unreadable" in text for text in allowed.values()):
            flags.append("uncertain_transcription")
        items.append(
            {
                "id": rid,
                "maximum": max(o["points"] for o in rule["levels"].values()),
                "level": level,
                "points": None if flags else rule["levels"][level]["points"],
                "evidence": evidence,
                "evidence_text": original.get(evidence),
                "review_reasons": flags,
                "raw_probability": None,
                "provider_confidence": None,
                "distribution": None,
                "calibrated_agreement": None,
            }
        )
    return {
        "schema_version": 1,
        "provider": "subscription_chat",
        "rubric_hash": digest(rubric),
        "answer_hash": digest(original),
        "maximum": rubric["maximum"],
        "items": items,
        **totals(items),
        "requested_model": packet["requested_model"] or None,
        "response_model": actual_model,
        "raw_threshold": None,
        "lowest_item_probability": None,
        "calibrated_total_agreement": None,
        "actual_cost": None,
        "latency_seconds": None,
        "usage": None,
        "raw_response": deepcopy(decision),
        "request_hash": packet["run_id"],
        "routing": {
            "route": "subscription_chat",
            "service": packet["service"],
            "source": route,
            "usage_verified": False,
        },
    }


PLAN_SERVICES = {"chatgpt-plan": "chatgpt", "google-plan": "gemini", "claude-plan": "claude"}
PLAN_ROUTES = {
    "chatgpt-plan": "chatgpt-subscription",
    "google-plan": "google-antigravity-subscription",
    "claude-plan": "claude-desktop-mcp",
}
QUESTION_TASK = (
    INSTRUCTIONS + "고정 루브릭의 모든 평가항목에 등급 하나와 답안 근거 단락 ID 하나를 지정하세요. "
    "판정할 수 없으면 level은 review, 근거가 없으면 evidence는 absent입니다. "
    "아래 response_example 형태로 request_id를 그대로 돌려주고 items에는 실제 항목 ID를 "
    "각각 한 번씩 넣으세요. 점수와 확률은 쓰지 마세요."
)


def grade_subscription_question(rubric, question, provider, model, generator, roster_names=()):
    """Ask the connected subscription to select levels; derive points with the importer's rules."""
    service = PLAN_SERVICES[provider]
    visible = anonymous_blocks(question["answer"], roster_names)
    packet = {
        "type": "subscription_question_grading_v1",
        "rubric": {k: rubric[k] for k in ("problem", "maximum", "items")},
        "reference": rubric.get("reference", ""),
        "source_context": rubric.get("source_context", []),
        "policy": rubric.get("policy", ""),
        "answer_blocks": visible,
    }
    run_id = digest([provider, model, packet])
    packet["request_id"] = run_id
    packet["response_example"] = {
        "request_id": run_id,
        "items": {"<평가항목 ID>": {"level": "<등급 ID>", "evidence": "<단락 ID 또는 absent>"}},
    }
    meta = {}
    if visible:
        reply, meta = generator(provider, QUESTION_TASK, packet)
        reply = parse_chat_json(reply)
        _members(reply, ("request_id", "items"), "구독 등급 제안")
        if reply["request_id"] != run_id:
            raise ValueError("구독 응답이 이 문항의 요청과 일치하지 않습니다.")
        if (
            not isinstance(meta, dict)
            or meta.get("provider") != provider
            or meta.get("requested_model") != model
            or meta.get("route") != PLAN_ROUTES[provider]
        ):
            raise ValueError("현재 연결한 구독과 응답의 실행 정보가 일치하지 않습니다.")
        selected = reply["items"]
    else:
        selected = {item["id"]: {"level": REVIEW, "evidence": "absent"} for item in rubric["items"]}
    actual = meta.get("response_model")
    if actual is not None and (not isinstance(actual, str) or len(actual) > 150):
        raise ValueError("응답 모델 표기를 확인하세요.")
    score = _score(
        rubric,
        question,
        selected,
        visible,
        {"service": service, "requested_model": model, "run_id": run_id},
        meta.get("route", "empty_answer_no_request"),
        actual,
    )
    score["latency_seconds"] = meta.get("latency_seconds")
    return score


def validate_subscription_request(exams, packet, *, roster_names=()):
    """Validate a saved request against the active roster, inputs and fixed rubrics."""
    packet = parse_chat_json(packet)
    nonce = packet.get("nonce")
    if not isinstance(nonce, str) or not re.fullmatch("[0-9a-f]{32}", nonce):
        raise ValueError("앱에서 저장한 원래 구독 채점 요청 파일이 필요합니다.")
    expected, local = _make(
        exams, packet.get("service"), packet.get("requested_model"), nonce, roster_names
    )
    if packet != expected:
        raise ValueError("현재 시험·답안·학생 배정 또는 루브릭이 저장된 요청과 다릅니다.")
    return packet, local


def import_subscription_response(
    exams, packet, response_text_or_dict, *, sdk_metadata=None, roster_names=()
):
    """Validate the full exchange before yielding ordinary, instructor-reviewable exam reports."""
    packet, local = validate_subscription_request(exams, packet, roster_names=roster_names)
    reply = parse_chat_json(response_text_or_dict)
    _members(reply, ("type", "run_id", "students"), "응답")
    if reply["type"] != REPLY or reply["run_id"] != packet["run_id"]:
        raise ValueError("응답의 유형 또는 실행 ID가 원래 요청과 다릅니다.")
    _members(reply["students"], local, "학생")
    route, model = "user_reported_chat", None
    if sdk_metadata is not None:
        if (
            packet["service"] != "chatgpt"
            or not isinstance(sdk_metadata, dict)
            or sdk_metadata.get("provider") != "chatgpt-plan"
            or sdk_metadata.get("route") != "chatgpt-subscription"
            or sdk_metadata.get("requested_model") != packet["requested_model"]
        ):
            raise ValueError("ChatGPT 구독 연결 정보가 올바르지 않습니다.")
        route = "official_chatgpt_account_client"
        model = sdk_metadata.get("response_model")
        if model is not None and (not isinstance(model, str) or len(model) > 120):
            raise ValueError("응답 모델 표기를 확인하세요.")
    results = {}
    for sid, questions in local.items():
        proposed = reply["students"][sid]
        _members(proposed, questions, sid + " 문항")
        rows = []
        for qid, (name, q, rubric) in questions.items():
            allowed = packet["students"][sid][qid]["answer_blocks"]
            score = _score(rubric, q, proposed[qid], allowed, packet, route, model)
            rows.append(
                {
                    "id": qid,
                    "answer": q["answer"],
                    "maximum": q["maximum"],
                    "problem": rubric["problem"],
                    "rubric": deepcopy(rubric),
                    "score": score,
                    "status": score["status"],
                    "error": None,
                }
            )
        name = next(iter(questions.values()))[0]
        result = _report(rows, completion_hold_reasons=completion_holds(exams[name]))
        result.update(
            grading_route="subscription_chat",
            subscription_service=packet["service"],
            subscription_source=route,
            subscription_run_id=packet["run_id"],
            subscription_request_nonce=packet["nonce"],
            subscription_student_id=sid,
            subscription_request_students=len(packet["students"]),
        )
        check_result(result, exams[name])
        results[name] = result
    return results


def pending_students(exams, results, edits, *, regrade=False):
    """Keep human finals and unconfirmed edits; resume only absent/error proposals by default."""
    names = []
    for name in exams:
        prior = results.get(name)
        if prior and prior["status"] == "expert_final":
            continue
        if regrade or (
            not edits.get(name)
            and (not prior or any(row.get("score") is None for row in prior["questions"]))
        ):
            names.append(name)
    return names


def open_subscription_grading(exam):
    from .subscription_grading_ui import open_dialog

    return open_dialog(exam)
