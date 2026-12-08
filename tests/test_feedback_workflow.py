"""Exercise the actual workflow state and wire contract with local provider doubles."""

from copy import deepcopy
from json import dumps, loads

import pytest

from nonsul_review.grading.common import blocks, digest
from nonsul_review.grading.example import replay_example
from nonsul_review.grading.feedback_workflow import new_workflow, run_stage, validate_workflow
from nonsul_review.grading.providers import GEN
from nonsul_review.grading.subscription_grading import PLAN_ROUTES


class LocalGenerator:
    def __init__(self, provider, model=None):
        self.model = model or GEN.get(provider, "host-selected")
        self.receipt = {"provider": provider, "requested_model": self.model, "response_model": None}
        if provider in PLAN_ROUTES:
            self.receipt["route"] = PLAN_ROUTES[provider]
        self.receipt["api_key"] = "private token should never be saved"
        self.calls = []
        self.filter = lambda reply: None
        self.action = None
        self.comment = "식을 다시 쓰고 단위를 확인해 보세요."

    def __call__(self, provider, task, packet):
        self.calls.append(deepcopy(packet))
        action = self.action or ("draft" if packet["stage"] == 1 else "keep")
        bid, text = next(iter(packet["answer_blocks"].items()))
        reply = {
            "request_id": packet["request_id"],
            "action": action,
            "reason": "식과 조건을 검토함",
            "instructor_review": False,
            "instructor_reason": "",
            "comments": []
            if action == "keep"
            else [
                {
                    "criterion_id": "R1",
                    "block_id": bid,
                    "quote": text[:6],
                    "text": self.comment,
                }
            ],
        }
        self.filter(reply)
        return reply, self.receipt


def invoke(state, inputs, model, provider, **options):
    return run_stage(
        state, *inputs, len(state["stages"]) + 1, provider, generate_fn=model, **options
    )


def test_full_chain_round_trip_persists_source_and_hold():
    rubric, answer, score = replay_example()
    score["total"], score["status"], score["items"][0]["points"] = None, "review_required", None
    frozen = deepcopy(score)
    inputs = rubric, answer, score
    opus = LocalGenerator("claude-plan")
    sol = LocalGenerator("openai", "custom-openai-model")
    start = new_workflow(*inputs)
    draft = invoke(start, inputs, opus, "claude-plan")
    sol.action, sol.comment = "revise", "두 식의 분모를 비교해 보세요."
    review = invoke(draft, inputs, sol, "openai")
    final = invoke(loads(dumps(review)), inputs, opus, "claude-plan")
    assert score == frozen
    assert [len(x["stages"]) for x in (start, draft, review, final)] == [0, 1, 2, 3]
    assert [s["action"] for s in final["stages"]] == ["draft", "revise", "keep"]
    assert [s["provider"] for s in final["stages"]] == ["claude-plan", "openai", "claude-plan"]
    assert all(s["instructor_review"] and s["instructor_reason"] for s in final["stages"])
    assert final["score_status"] == "review_required" and final["fixed_total"] is None
    assert "private token" not in dumps(final)
    assert final["stages"][0]["comments"] == draft["stages"][0]["comments"]
    assert final["stages"][1]["comments"] == final["stages"][2]["comments"]
    assert "initial_comments" not in opus.calls[0]
    assert "review_comments" not in sol.calls[0]
    assert opus.calls[1]["initial_comments"] == draft["stages"][0]["comments"]
    assert opus.calls[1]["review_comments"] == review["stages"][1]["comments"]
    validate_workflow(final, *inputs)
    with pytest.raises(ValueError):
        invoke(final, inputs, opus, "claude-plan")
    assert len(opus.calls) == 2


@pytest.mark.parametrize(
    "tamper",
    [
        lambda r: r.update(request_id="other submission"),
        lambda r: r["comments"][0].update(quote="missing evidence"),
        lambda r: r.update(fixed_total=999),
        lambda r: r.update(instructor_review=True),
        lambda r: r["comments"][0].update(block_id="b999"),
    ],
)
def test_invalid_output_costs_one_request_and_leaves_last_state_unchanged(tamper):
    inputs = replay_example()
    state = new_workflow(*inputs)
    draft = invoke(state, inputs, LocalGenerator("anthropic"), "anthropic")
    original = deepcopy(draft)
    sol = LocalGenerator("openai")
    sol.action, sol.filter = "revise", tamper
    with pytest.raises(ValueError):
        invoke(draft, inputs, sol, "openai")
    assert len(sol.calls) == 1 and draft == original
    sol.action, sol.filter = "keep", lambda r: None
    assert invoke(draft, inputs, sol, "openai")["stages"][1]["action"] == "keep"
    assert len(sol.calls) == 2


def test_preflight_blocks_unconnected_plans_skipped_steps_and_stale_context():
    inputs = replay_example()
    state = new_workflow(*inputs)
    sol = LocalGenerator("openai")
    with pytest.raises(ValueError):
        run_stage(state, *inputs, 1, "claude-plan")
    with pytest.raises(ValueError):
        run_stage(state, *inputs, 2, "openai", generate_fn=sol)
    with pytest.raises(ValueError):
        run_stage(state, inputs[0], inputs[1] + "!", inputs[2], 1, "openai", generate_fn=sol)
    state = invoke(state, inputs, LocalGenerator("anthropic"), "anthropic")
    with pytest.raises(ValueError):
        invoke(state, inputs, LocalGenerator("claude-plan", GEN["anthropic"]), "claude-plan")
    changed = dict(inputs[2], total=9.75)
    with pytest.raises(ValueError):
        invoke(state, (inputs[0], inputs[1], changed), sol, "openai")
    assert not sol.calls
    state = invoke(state, inputs, sol, "openai")
    third = invoke(state, inputs, sol, "openai")
    assert third["stages"][2]["requested_model"] == sol.model
    assert len(sol.calls) == 2


@pytest.mark.parametrize("single", [False, True])
def test_existing_single_and_class_drafts_can_be_reviewed_without_rebuying(single):
    rubric, answer, score = replay_example()
    quote = next(iter(blocks(answer).values()))[:6]
    meta = {"provider": "anthropic", "requested_model": "claude-opus-5-5", "response_model": None}
    old = {"score_hash": digest(score), "generation": meta}
    if single:
        old.update(
            status="feedback_draft_for_teacher",
            comments=[
                {
                    "criterion_id": "R1",
                    "block_id": "b001",
                    "quote": quote,
                    "text": "식의 단위를 확인하세요.",
                }
            ],
        )
    else:
        old.update(
            status="teacher_review_draft",
            comments=[
                {
                    "criterion": "R1",
                    "block": "b001",
                    "quote": quote,
                    "comment": "식의 단위를 확인하세요.",
                }
            ],
        )
    state = new_workflow(rubric, answer, score, existing=old)
    assert len(state["stages"]) == 1 and state["stages"][0]["elapsed_seconds"] is None
    assert state["stages"][0]["comments"][0]["criterion_id"] == "R1"
    wrong = dict(old, score_hash="other score")
    with pytest.raises(ValueError):
        new_workflow(rubric, answer, score, existing=wrong)
    sol = LocalGenerator("openai")
    result = invoke(state, (rubric, answer, score), sol, "openai")
    assert result["stages"][1]["action"] == "keep" and len(sol.calls) == 1


def test_payload_strips_roster_and_private_grading_record_even_on_api():
    rubric, answer, score = replay_example()
    answer = "학생명: 김가명\n\n기여 금액은 12000원이다.\n\n김가명 작성"
    rubric["policy"] = "김가명의 경우에도 근거를 확인한다."
    score.update(
        rubric_hash=digest(rubric),
        answer_hash=digest(blocks(answer)),
        reviewer="이비밀",
        raw_response={"data": "never-send-private"},
    )
    score["items"][0]["reviewer_reason"] = "never-send-reason"
    model = LocalGenerator("anthropic")
    state = new_workflow(rubric, answer, score)
    invoke(state, (rubric, answer, score), model, "anthropic", roster_names=["김가명"])
    outgoing = dumps(model.calls[0], ensure_ascii=False)
    assert all(x not in outgoing for x in ("김가명", "이비밀", "never-send", "b001"))
    assert model.calls[0]["fixed_grade"]["total"] == score["total"]


def test_wrong_provider_receipt_fails_and_keeps_no_content():
    inputs = replay_example()
    model = LocalGenerator("claude-plan")
    model.receipt["route"] = "api"
    state = new_workflow(*inputs)
    with pytest.raises(ValueError):
        invoke(state, inputs, model, "claude-plan")
    assert not state["stages"]


@pytest.mark.parametrize("third_model", ["first", "second", "third"])
def test_cross_review_then_select_any_third_model_on_one_api(third_model):
    inputs = replay_example()
    a = LocalGenerator("openai", "first")
    b = LocalGenerator("openai", "second")
    first = invoke(new_workflow(*inputs), inputs, a, "openai")
    with pytest.raises(ValueError, match="다른 모델"):
        invoke(first, inputs, a, "openai")
    second = invoke(first, inputs, b, "openai")
    final = invoke(second, inputs, LocalGenerator("openai", third_model), "openai")
    loaded = loads(dumps(final))
    validate_workflow(loaded, *inputs)
    assert [r["requested_model"] for r in loaded["stages"]] == ["first", "second", third_model]
    assert loaded["fixed_total"] == inputs[2]["total"]


@pytest.mark.parametrize(
    "provider,raw",
    [
        (
            "openai",
            {
                "status": "incomplete",
                "output": [{"content": [{"type": "output_text", "text": "{}"}]}],
            },
        ),
        (
            "openai",
            {
                "status": "completed",
                "output": [
                    {"content": [{"type": "refusal"}, {"type": "output_text", "text": "{}"}]}
                ],
            },
        ),
        (
            "anthropic",
            {
                "stop_reason": "max_tokens",
                "content": [{"type": "tool_use", "name": "submit_result", "input": {}}],
            },
        ),
        ("anthropic", {"stop_reason": "refusal", "content": [{"type": "text", "text": "{}"}]}),
        (
            "gemini",
            {
                "candidates": [
                    {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{}"}]}}
                ]
            },
        ),
        ("gemini", {"promptFeedback": {"blockReason": "SAFETY"}}),
    ],
)
def test_interrupted_provider_result_never_becomes_a_completed_comment(provider, raw):
    from nonsul_review.grading.providers import ServiceError, generate, verified_generation

    posted = []

    def one_call(p, task, data):
        def transport(*args):
            posted.append(args)
            return raw, 1.0

        return generate(p, task, data, transport=transport)

    with pytest.raises(ServiceError):
        verified_generation(one_call, provider, "첨삭", {}, lambda response: None)
    assert len(posted) == 1


def test_grade_modified_during_call_is_not_accepted_for_new_score():
    inputs = replay_example()
    first = new_workflow(*inputs)
    call = LocalGenerator("anthropic")
    call.filter = lambda reply: inputs[2].update(total=None, status="review_required")
    with pytest.raises(ValueError, match="기다리는 동안"):
        invoke(first, inputs, call, "anthropic")
    assert not first["stages"] and len(call.calls) == 1
