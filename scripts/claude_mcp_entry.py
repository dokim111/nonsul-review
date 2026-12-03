"""Console entry for Claude Desktop. The graphical Windows executable has no stdio."""

from nonsul_review.grading.claude_host import run_stdio

if __name__ == "__main__":
    raise SystemExit(run_stdio())
