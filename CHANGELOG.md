# Changelog

## Python package 0.2.1

- Package the instructor review, feedback and student PDF features of desktop v0.1.10 for installation with pip. The command-line tools and the optional desktop launcher share one distribution.

## Desktop v0.1.10

- Clarify the end of a letter subscript before the next factor and space named functions in student feedback. The desktop preview and student PDF use the same notation.

## Desktop v0.1.9

- Student PDFs show instructor-confirmed marks by default. To disclose provisional totals and item scores, instructors review the affected counts and opt in for that export.
- Preserve denominator grouping and show common essay-exam notation in returned feedback, including sums, integrals, limits, binomial coefficients and conditional probabilities. Unsupported expressions retain their source notation.
- Record whether the instructor edited the adopted feedback when timing is enabled. Follow the preassigned order in timed pilots, pause reading during model waits and assess the quality of the returned work alongside active review time.

## Desktop v0.1.8

- Leave time tracking off by default. When enabled, track cumulative instructor time from the first draft through adoption. Exclude model waits, resume after inactivity or model completion, and record interruptions. An explicit reading mode tracks sustained foreground reading. Export a question-balanced route assignment sheet before a class pilot.
- Preserve and restore instructor edits when adopting a different stage. Choose the third reviewer independently using an available personal plan or an explicitly selected developer API. Select Astra or Fable when the chosen account offers it.
- Export adopted feedback for a class to individual student PDFs. Identify students and questions in individual Markdown filenames and display common math notation while retaining the source transcript.
- Use the desktop release number in the native app metadata.

## Desktop v0.1.7

- Open feedback review for a single graded answer or a student’s question in a saved class. Keep the first draft, optional cross-model review and optional third pass alongside the original scoring decision. Instructors select the text to return.
- Inspect warnings by question and rubric version with the original marking instructions and all submissions for the question. Show held, blank, failed and probability-free records separately.
- Track active instructor review time separately from model calls. Export local timing records for comparisons across review routes.
- Keep model-reported blank pages in the source-review queue until an instructor checks the original.

## Desktop v0.1.6

- Use personal ChatGPT with GPT-6.2 Sol as the first-run recommendation for exam and handwritten answer transcription, rubric drafting and optional feedback. Sol is also the recommended explicit developer API. Jev remains the default scoring API, with Gemini Decisions available as an alternative.
- Retain instructor-selected routes on reopening the class dialog and the selected model when reconnecting the same ChatGPT account in the app. If a preferred model is unavailable, the instructor selects another model before sending work.

- Show a nonblocking source-review notice when a transcription model separately reports an explicit final integer absent from the same page transcript. Store the observation for instructor review while preserving the score and original transcript.

## Desktop v0.1.5

- Open a whole-class grading run from the exam home. The same screen opens the offline example, source editor, saved results and marking-guide intake.
- Default generative work to a personal Claude Desktop session and suggest Opus 5.5. The instructor selects the model in Claude Desktop. The app records the requested model and marks the actual response model as unknown when the host does not supply it.
- Select a separate route for answer transcription and optional feedback. For example, choose GPT-6.2 Sol from a connected ChatGPT account for handwritten answer images while keeping Claude for the exam, rubric and feedback. Text-only answers are read locally. Jev and Gemini Decisions remain the recommended scoring APIs.
- Review each question’s scoring input alongside the original transcription and page numbers. The parser uses exam order and distinct evidence from each question to resolve supported handwritten markers and flags ambiguous mappings for instructor review.

## Desktop v0.1.4

- Correct fixed-page assignment when a student’s first page shifts after a missing scan. Recheck student PDFs and gradebooks from v0.1.3 for batches with missing pages. Normalize instructor-confirmed student labels, support a class roster and report ambiguous IDs.
- Prefer a personal plan on first launch. Connect ChatGPT, the official Google Antigravity ACP client, or an instructor-initiated conversation in Claude Desktop via a local MCP companion. Explicitly select developer APIs when needed.
- Whole-exam grading can use the chosen subscription to propose rubric levels with evidence. Scores are computed locally and no selection probabilities are invented. Jev and Gemini Decisions remain available for probability-based review and experiments.

## Desktop v0.1.3

- Added one-run class grading from a whole exam and one combined answer scan. Local processing and selected-account vision propose student groups and question boundaries, preserve the original pages and flag uncertain assignments.
- Run independent question workers with a bounded concurrency setting. They create a shared rubric per question, score each answer through Jev or Gemini Decisions, and optionally produce evidence-linked draft feedback using the selected generative route.
- Save class scores, rubrics, feedback drafts and page-specific exceptions. Local corrections and validated results are reused when the same class is resumed. Instructor time savings have not yet been measured.

## Desktop v0.1.2

- Start a class with a full marking guide and one combined scan, confirm the exam text and item weights, and assign pages in groups. Teaching assistants can split original pages into student PDFs locally.
- Transcribe scans and propose grades through the user’s ChatGPT plan in the local open-source app. The official chat export/import route is also available for ChatGPT, Claude, and Gemini. The app validates the returned IDs and evidence and computes totals locally. A decision API remains available as a separate choice.
- Open the class review queue, inspect held or low-confidence items, export a gradebook, and record manual and assisted time for comparable assignments. No human time savings are assumed.

## Desktop v0.1.1

- Restored persistent workspace navigation, model selection and a single account panel for the four API providers.
- Fixed consecutive API key entry. Each provider has a masked field and a paste button, and one save confirms the changes for the current session. Empty fields retain their previous settings.
- Reopen a saved whole-exam JSON to inspect the original grades and continue instructor review offline.
- Made the three exam inputs and their readiness visible together. Added a new-exam action that keeps the current session's API keys.

## Desktop v0.1.0

- Added a Korean desktop interface for whole-exam and single-answer grading on macOS (Apple Silicon and Intel) and Windows x64.
- Added local PDF, image and Markdown import with page review, question alignment, shared per-question rubrics, multiple students, instructor decisions and JSON export.
- Added offline worked examples and native build checks for the distributed archives. The desktop release has its own tag, independent of the 0.2.0 grading engine.

## 0.2.0 — 2026-12-02

- Added the general grading CLI, four decision adapters, optional generative feedback, and source-linked Markdown transcription.
- Added explicit full/partial weights for unscored legacy math rubrics, citation verification, provider-neutral uncertainty reporting, and a public five-domain development benchmark.
- Recorded actual local Laya inference on 15 synthetic responses. Cloud decision adapters are contract-tested; no new cloud decision measurements are reported here.

- Made Jev, Gemini Decisions and OpenAI Decisions the primary benchmark; Laya is an explicit local reference. Added a separate six-answer math supplement and reported ordered disagreement, abstentions and the always-full baseline.

## 0.1.0 — pre-release candidate (2026-09-29)

### Added

- Prompt set v2 (`common-v2`, `rubric-*-v2`, `free-*-v2`), selected with `--prompt-set` (default `v2` for `run`, `batch`, and `scripts/live_smoke.py`). The v1 prompts remain and reproduce earlier runs.
- `review_flags` returned by each procedure's final stage without extra API calls. Flags mark items `needs_review`, never change verdicts or reasons, are shown read-only in review YAML, preserved by `finalize`, and checked against the raw final response by the live release gate.
- `docs/review-procedure-v2.md` describing the changes, flag rules, exploratory evaluation fields, and naming of reruns.

### Verified

- Public v2 live evidence for `ex-001` a01/a02 in both modes: four results, 12 successful API requests, zero retries, and 12/12 verdicts matching the example criteria. The nine evidence files are preserved with their original content.
- Original-input dev comparison remains 94/96 for both v1 and v2; revised-input confirmation is separately 32/32. See the release notes for limitations.
- The v2 implementation commit passed GitHub CI. Final evidence and release checks remain required for publication.

### Changed

- The live release gate requires v2 evidence. Paired-mode evaluation requires both modes to use the same prompt set and common prompt.
- The Python `RunConfig` default stays `v1` so that existing callers and v1 records are unaffected.


## Initial implementation included in 0.1.0

The source is public on GitHub. GitHub Release publication and PyPI distribution are separate steps.

### Added

- A `nonsul-review` CLI with `run`, `batch`, `review`, `finalize`, `evaluate`, and `validate`.
- Strict YAML/Markdown/JSON contracts, exact rubric coverage, answer linkage, and verbatim evidence validation.
- Separate rubric-first and feedback-first procedures using the same original information and model settings.
- Anthropic Messages API integration, bounded retries, per-attempt raw response files, and failure records.
- Prompt, input, answer-body, and configuration hashes in reproducibility metadata.
- Human-editable review YAML with protected originals, finalized judgments, and complete change records.
- Human-human and model-human agreement, linear weighted Cohen kappa, error detection, coverage, alternative-solution false accusations, and error-type slices.
- Explicit dev/test separation, duplicate ID checks, and non-overwriting output behavior.
- A public original mathematics problem with correct, incorrect, and valid alternative answers.
- Two essay-level original examples (`ex-002` recurrence/induction/limit, `ex-003` Newton iteration convergence), adapted from the author's own mock exam problems, each with four rubric steps and correct, flawed, and alternative answers. They have no demo fixtures and are intended for live API runs.
- Clearly marked hand-authored offline fixtures. Demo predictions are excluded from ordinary evaluation and real-API release gates.
- Package metadata, wheel/sdist resource inclusion, MIT license, Korean user documentation, CI, and manual publishing workflows.
- A real-API smoke command and a release gate checking public source/archive hygiene and hashed live evidence.

### Specification clarifications

- An undecidable result uses `verdict: null` and `needs_review: true`. It does not count as `not_met`; finalization requires instructor resolution.
- Answer metadata adds `split` and `is_alternative` for held-out evaluation and alternative-solution analysis. Neither enters the model prompt.
- Temperature defaults to 1 for current Anthropic compatibility; explicit supported alternatives are preserved and recorded.
- Features originally planned for v0.2/v0.3 are included for review in this source version. Their presence does not establish empirical superiority of a review method.
- GitHub's pre-release flag is separate from Python package version semantics. Version `0.1.0` is retained from the specification.

### Still required before publication

- Confirm CI for the final evidence/documentation commit before tagging.
- Publish `v0.1.0` with the GitHub pre-release flag after release gates pass.
- Register the PyPI project/Trusted Publisher and separately publish an intended package version.
- Obtain independent human ratings for meaningful real evaluation; public fixtures are demonstrations only.
