"""A fixed, explicitly labelled replay. Never assigns fixture judgments to new answers."""

import json
from importlib.resources import files
from pathlib import Path

from .common import digest, write
from .scoring import grade


def replay_example():
    root = files("nonsul_review.grading").joinpath("fixtures")
    rubric = json.loads(root.joinpath("rubric.json").read_text(encoding="utf8"))
    answer = root.joinpath("answer.md").read_text(encoding="utf8")
    fixture = json.loads(root.joinpath("response.json").read_text(encoding="utf8"))

    def replay(provider, model, state, questions):
        if digest(state) != fixture["state_hash"] or digest(questions) != fixture["questions_hash"]:
            raise ValueError("demo input no longer matches recorded fixture")
        return fixture["response"], 0

    result = grade(rubric, answer, "fixture", "illustrative-handwritten", replay)
    result["is_demo"] = True
    return rubric, answer, result


def demo(folder):
    _, _, result = replay_example()
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    write(path / "example.score.json", result)
    print(
        f"offline fixture: {result['total']:g}/{result['maximum']:g}, {path / 'example.score.json'}"
    )
