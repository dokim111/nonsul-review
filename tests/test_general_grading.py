"""No live accounts or calls. Test the real CLI, HTTP wire format and evidence contracts."""

import contextlib
import copy
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from nonsul_review.grading import cli
from nonsul_review.grading.calibration import apply, fit
from nonsul_review.grading.common import blocks, digest, load, write
from nonsul_review.grading.documents import compile_rubric, import_table, legacy_rubric, transcribe
from nonsul_review.grading.evaluation import evaluate
from nonsul_review.grading.providers import GEN, ServiceError, decision, generate
from nonsul_review.grading.scoring import choice, finalize, grade
from nonsul_review.grading.snapshots import snapshot

EX = Path(__file__).resolve().parents[1] / "examples" / "grading"
RUB = import_table(EX / "problem.md", EX / "teacher-table.md", 10)
A1 = (EX / "A01.md").read_text(encoding="utf-8")
A2 = (EX / "A02.md").read_text(encoding="utf-8")


def distribution(labels, selected):
    return {k: 0.91 if k == selected else 0.09 / (len(labels) - 1) for k in labels}


def service(state, questions):
    results = {}
    wrong = "000=10$" in " ".join(state["answer_blocks"].values())
    for name, question in questions.items():
        classes = question["criteria"]
        if name.startswith("grade"):
            selected = "none" if wrong and name == "grade_2" else "full"
        else:
            selected = "b001" if "b001" in classes else "whole"
        results[name] = {
            "type": "choice",
            "choice": selected,
            "probabilities": distribution(classes, selected),
        }
    return {"answers": results, "model": "test-checkpoint", "usage": {}}


def prediction(answer=A1, **options):
    return grade(
        RUB, answer, "laya", "multilingual", lambda p, m, s, q: (service(s, q), 0), **options
    )


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def run_cli(self, args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            code = cli.main([str(v) for v in args])
        self.assertEqual(code, expected, stream.getvalue())
        return stream.getvalue()

    def test_fixture_demo_and_no_overwrite(self):
        self.run_cli(["demo", "--out", self.d])
        out = load(self.d / "example.score.json")
        self.assertEqual((out["total"], out["is_demo"]), (6, True))
        self.run_cli(["demo", "--out", self.d], 2)

    def test_direct_import_preserves_levels(self):
        self.run_cli(
            [
                "import-md",
                "--problem",
                EX / "problem.md",
                "--teacher-rubric",
                EX / "teacher-table.md",
                "--maximum",
                10,
                "--out",
                self.d / "r.json",
            ]
        )
        self.assertEqual(load(self.d / "r.json"), RUB)
        with self.assertRaises(ValueError):
            import_table(EX / "problem.md", EX / "teacher-table.md", 9)

    def test_legacy_partial_explicit(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("optional PyYAML")
        original = {
            "id": "EX",
            "prompt": "Describe.",
            "model_answer": "OK",
            "rubric": [
                {"id": "R1", "step": "A", "criteria": "Does A", "partial": "part of A", "points": 3}
            ],
        }
        p = self.d / "old.yaml"
        p.write_text(yaml.safe_dump(original))
        with self.assertRaises(ValueError):
            legacy_rubric(p, {})
        self.assertEqual(legacy_rubric(p, {"R1": 1})["items"][0]["levels"]["partial"]["points"], 1)

    def test_compiler_citations_and_conflicts(self):
        def model(_p, _task, data):
            self.assertNotIn("answer_blocks", data)
            self.assertEqual([m["id"] for m in data["materials"]], ["L1", "T"])
            r = copy.deepcopy(RUB)
            for item in r["items"]:
                item["citations"] = [
                    {"source": "L1", "quote": data["materials"][0]["text"].splitlines()[0]}
                ]
            return {**r, "conflicts": [], "reference": "100개"}, {}

        args = (
            EX / "problem.md",
            [EX / "lecture.md"],
            EX / "rubric.md",
            EX / "guidelines.md",
            10,
            "openai",
        )
        self.assertEqual(compile_rubric(*args, generate_fn=model)["maximum"], 10)
        with self.assertRaisesRegex(ValueError, "conflict"):
            compile_rubric(*args, generate_fn=lambda *a: ({"conflicts": ["배점 충돌"]}, {}))

        def fake_quote(*args):
            r, meta = model(*args)
            r["items"][0]["citations"] = [{"source": "L1", "quote": "unavailable passage"}]
            return r, meta

        with self.assertRaisesRegex(ValueError, "quote"):
            compile_rubric(*args, generate_fn=fake_quote)
        with self.assertRaisesRegex(ValueError, "cutoff"):
            compile_rubric(
                *args, evidence=[{"published": "2030-01-01"}], as_of="2026-01-01", generate_fn=model
            )

    def test_unsigned_proposal_blank_and_override(self):
        result = prediction("")
        self.assertIsNone(result["total"])
        self.assertEqual(result["possible_range"], [0, 10])
        with self.assertRaisesRegex(ValueError, "hash"):
            finalize(RUB, result, {"items": {}}, "교사")
        with self.assertRaisesRegex(ValueError, "unresolved"):
            finalize(RUB, result, {"proposal_hash": digest(result), "items": {}}, "교사")
        changes = {it["id"]: {"level": "none", "reason": "원본 백지 확인"} for it in RUB["items"]}
        reviewed = finalize(
            RUB, result, {"proposal_hash": digest(result), "items": changes}, "교사"
        )
        self.assertEqual((reviewed["status"], reviewed["total"]), ("expert_final", 0))
        self.assertIsNone(result["total"])

    def test_ocr_partial_range_and_threshold(self):
        answer = A1 + "\n\n[[판독불가]]"
        self.assertIsNone(prediction(answer)["total"])
        restricted = prediction(answer, impacts={"b004": ["R3"]})
        self.assertEqual(restricted["possible_range"], [6, 10])
        self.assertEqual([x["id"] for x in restricted["items"] if x["points"] is None], ["R3"])
        self.assertIsNone(prediction(threshold=0.99)["total"])
        with self.assertRaises(ValueError):
            prediction(answer, impacts={"b001": ["R2"]})

    def test_transcription_map_multiline_and_bbox(self):
        f = self.d / "hand.png"
        f.write_bytes(b"test image")

        def vision(provider, task, data, image):
            return {
                "blocks": [
                    {"text": "첫 줄\n둘째 줄", "bbox": [0, 0, 1, 0.4]},
                    {"text": "[[백지 확인 필요]]", "bbox": [0, 0.5, 1, 0.9]},
                ]
            }, {}

        md, sidecar = transcribe(f, "openai", vision)
        self.assertEqual(sidecar["blocks"][1]["md_lines"], [4, 4])
        self.assertIn("[[판독불가", md)
        self.assertEqual(sidecar["md_sha256"], digest(md.encode()))
        with self.assertRaisesRegex(ValueError, "box"):
            transcribe(
                f,
                "openai",
                lambda *a, **kw: ({"blocks": [{"text": "a", "bbox": [0, 0, 4, 3]}]}, {}),
            )
        self.run_cli(["transcribe", "--input", EX / "A01.md", "--out", self.d / "digital"])
        self.assertNotIn(
            "split", str(blocks((self.d / "digital/answer.md").read_text(encoding="utf-8")))
        )

    def test_wrong_distributions_and_truncation(self):
        for bad in ({"none": 1.2, "full": -0.2}, {"none": 0.8, "full": 0.8}, {"none": 1}, {}):
            with self.assertRaises(ValueError):
                choice({"choice": "none", "probabilities": bad}, {"none", "full"})

        def incomplete(p, m, s, q):
            data = service(s, q)
            del data["answers"]["grade_0"]
            data["usage"] = {"truncated_questions": ["grade_2"]}
            return data, 0

        g = grade(RUB, A1, "laya", "multilingual", incomplete)
        self.assertIsNone(g["items"][0]["points"])
        self.assertIn("truncated_input", g["items"][2]["review_reasons"])
        self.assertEqual(g["items"][3]["points"], 2)

    def test_provider_wire_formats(self):
        questions = {
            "grade_0": {
                "type": "choice",
                "instructions": "읽어라",
                "criteria": {"full": "충족", "none": "미충족"},
            }
        }
        for provider, route in (
            ("openai", "/v1/decisions"),
            ("gemini", "/v1beta/decisions"),
            ("jev", "/v1/systemone"),
            ("laya", "/v1/systemone"),
        ):
            with self.subTest(provider=provider):

                def transport(p, url, req):
                    self.assertEqual((p, url), (provider, route))
                    if p == "openai":
                        self.assertEqual(req["questions"][0]["choices"][0]["value"], "full")
                        self.assertEqual(json.loads(req["input"]), {"x": 4})
                    elif p == "gemini":
                        self.assertIn("criteria", req["questions"]["grade_0"])
                        self.assertEqual(json.loads(req["input"]), {"x": 4})
                    else:
                        self.assertEqual(req["state"], {"x": 4})
                    return {"sample": 1}, 0

                self.assertEqual(
                    decision(provider, "m", {"x": 4}, questions, transport)[0], {"sample": 1}
                )
        result = choice(
            {
                "choice": "full",
                "probabilities": [
                    {"value": "full", "probability": 0.8},
                    {"value": "none", "probability": 0.2},
                ],
            },
            {"full", "none"},
        )
        self.assertEqual(result[1]["full"], 0.8)

    def test_generator_wire_formats_and_invalid_output(self):
        responses = {
            "openai": {"output": [{"content": [{"type": "output_text", "text": '{"ok":true}'}]}]},
            "gemini": {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"thought": True, "text": "noise"}, {"text": '{"ok":true}'}]
                        }
                    }
                ]
            },
            "anthropic": {"content": [{"type": "text", "text": '{"ok":true}'}]},
        }
        for provider in GEN:
            with self.subTest(provider=provider):

                def transport(p, url, req):
                    self.assertIn("YWJj", json.dumps(req))
                    self.assertEqual(p, provider)
                    return responses[p], 0

                obj, meta = generate(
                    provider, "Read", {}, image=("image/png", b"abc"), transport=transport
                )
                self.assertEqual((obj, meta["requested_model"]), ({"ok": True}, GEN[provider]))
        with self.assertRaises(ServiceError):
            generate("openai", "Read", {}, transport=lambda *args: ({}, 0))

    def test_snapshot_checks_date_and_source_bytes(self):
        def fetch(url):
            return b"<p>Verified public fact</p><script>private</script>", "text/html", "utf-8", url

        record = {
            "url": "https://example.org",
            "published": "2025-04-12",
            "excerpt": "Verified public fact",
        }
        snap = snapshot([record], "2025-04-20", fetch)
        self.assertEqual(len(snap[0]["document_sha256"]), 64)
        with self.assertRaises(ValueError):
            snapshot([record], "2025-04-01", fetch)
        with self.assertRaises(ValueError):
            snapshot([{**record, "excerpt": "private"}], "2025-04-20", fetch)

    def test_http_batch_cache_resume_and_feedback(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.server.path_seen = self.path
                packet = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(packet)
                reply = json.dumps(service(packet["state"], packet["questions"])).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(reply)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        r = self.d / "rubric.json"
        write(r, RUB)
        args = [
            "grade",
            "--rubric",
            r,
            "--answers",
            EX / "A01.md",
            EX / "A02.md",
            "--judge",
            "laya",
            "--out",
            self.d / "run",
        ]
        with patch.dict(os.environ, {"LAYA_BASE_URL": f"http://127.0.0.1:{server.server_port}"}):
            self.run_cli(args)
            self.run_cli(args)
            self.assertEqual(len(calls), 2)
            self.assertEqual(server.path_seen, "/v1/systemone")
            self.assertNotIn("split:", json.dumps(calls))
            self.run_cli(args + ["--threshold", ".2"], 2)
        score = self.d / "run/A01.score.json"
        self.assertEqual(
            (load(score)["total"], load(self.d / "run/A02.score.json")["total"]), (6, 10)
        )
        args = [
            "feedback",
            "--rubric",
            r,
            "--answer",
            EX / "A01.md",
            "--score",
            score,
            "--out",
            self.d / "feedback.json",
        ]
        c = {
            "criterion_id": "R1",
            "block_id": "b001",
            "quote": "남는 금액",
            "text": "근거가 명확합니다.",
        }
        with patch.object(
            cli, "generate", return_value=({"comments": [{**c, "quote": "invented"}]}, {})
        ):
            self.run_cli(args, 2)
        with patch.object(cli, "generate", return_value=({"comments": [c]}, {})):
            self.run_cli(args)
        self.assertEqual(load(self.d / "feedback.json")["fixed_total"], 6)
        self.assertEqual(load(score)["status"], "proposed")

    def test_evaluation_and_disjoint_calibration(self):
        g = prediction()
        write(self.d / "g.json", g)
        levels = {it["id"]: it["level"] for it in g["items"]}
        row = {"answer_id": "one", "levels": levels, "total": 6, "score_file": "g.json"}
        data = self.d / "manifest.json"
        write(data, [row, {**row, "answer_id": "two", "score_file": None}])
        ev = evaluate(data)
        self.assertEqual((ev["coverage"], ev["agreement_among_scored"]), (0.5, 1))
        table = fit(data, min_support=1)
        with self.assertRaisesRegex(ValueError, "reused"):
            apply(table, g)
        held = prediction(A2)
        calibrated = apply(table, held)
        self.assertEqual(calibrated["calibrated_total_agreement"], 1)
        self.assertEqual(calibrated["total_calibration_bin_n"], 1)
        self.assertIsNone(apply(fit(data, min_support=20), held)["calibrated_total_agreement"])
        with self.assertRaisesRegex(ValueError, "configuration"):
            apply(table, {**held, "requested_model": "other"})

    def test_problem_only_run_reuses_rubric_and_observes_changes(self):
        generated = copy.deepcopy(RUB)
        with (
            patch.object(cli, "compiler", return_value=generated) as compiler,
            patch.object(
                cli, "decision", side_effect=lambda p, m, s, q: (service(s, q), 0)
            ) as judge,
        ):
            args = [
                "run",
                "--problem",
                EX / "problem.md",
                "--answers",
                EX / "A01.md",
                EX / "A02.md",
                "--out",
                self.d / "run",
            ]
            self.run_cli(args)
            self.run_cli(args)
            self.assertEqual((compiler.call_count, judge.call_count), (1, 2))
            self.run_cli(args + ["--maximum", "20"], 2)
        g = load(self.d / "run/A01.score.json")
        self.assertEqual((g["total"], g["lowest_item_probability"]), (6, 0.91))
        self.assertIsNone(g["calibrated_total_agreement"])

    def test_provider_error_can_resume(self):
        path = self.d / "rubric.json"
        write(path, RUB)
        args = [
            "grade",
            "--rubric",
            path,
            "--answers",
            EX / "A01.md",
            EX / "A02.md",
            "--out",
            self.d / "batch",
        ]

        def fail_second(p, m, s, q):
            if "000=10$" not in " ".join(s["answer_blocks"].values()):
                raise ServiceError("simulated interruption")
            return service(s, q), 0

        with patch.object(cli, "decision", side_effect=fail_second):
            self.run_cli(args, 2)
        self.assertTrue((self.d / "batch/A01.score.json").exists())
        self.assertFalse((self.d / "batch/A02.score.json").exists())
        with patch.object(
            cli, "decision", side_effect=lambda p, m, s, q: (service(s, q), 0)
        ) as resumed:
            self.run_cli(args)
            self.assertEqual(resumed.call_count, 1)


if __name__ == "__main__":
    unittest.main()
