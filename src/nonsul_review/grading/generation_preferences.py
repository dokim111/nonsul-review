"""Generation model IDs and the labels used by the official Claude Desktop handoff."""

DEFAULT_PLAN = "chatgpt-plan"
CLAUDE_MODEL = "Claude Opus 5.5"
HOST_SELECTION = "Claude Desktop에서 직접 선택"
SOL_MODEL = "gpt-6.2-sol"
ASTRA_MODEL = "gpt-6.2-astra"
FABLE_MODEL = "claude-fable-5-2"
CLAUDE_PLAN_MODELS = {
    CLAUDE_MODEL: CLAUDE_MODEL,
    "Claude Fable 5.2": FABLE_MODEL,
    HOST_SELECTION: HOST_SELECTION,
}
