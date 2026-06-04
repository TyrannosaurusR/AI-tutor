"""DEPRECATED. Per-concept tutoring agent — replaced by deep slide deck.

Kept as a stub so the legacy CLI chain (tutoring.py → teach/learn/feynman/review)
still imports cleanly. The actual web path no longer touches explainer; the
slide_detail page is the new study surface (see `core/agents/slides.py`).
"""

from __future__ import annotations

from .claude_client import ClaudeResult


def _deprecated():
    raise NotImplementedError(
        "core.agents.explainer is deprecated — replaced by core.agents.slides "
        "(deep slide deck). The CLI tutoring commands (teach/learn/feynman/review) "
        "are stopped per CLAUDE.md."
    )


def start_concept(concept, model: str | None = None) -> ClaudeResult:
    _deprecated()


def respond(session_id: str, learner_message: str, model: str | None = None) -> ClaudeResult:
    _deprecated()
