"""Quiz agent：依教學卡出「單選題（MCQ）」，含迷思誘答 + 驗證關卡。

設計目標：讓「沒讀過這段教材的人答不出來」。做法：
- 題目扣教學卡的具體內容（定義/區別/步驟/數據），不考通識。
- 4 選項只有 1 正解，其餘是打中常見迷思的誘答。
- 出完用「審題」關卡刷掉「用常識就能答/太空泛/沒有單一正解」的題。
- 批改是**確定性的**（比對選項），不需 LLM。
"""

from __future__ import annotations

import random

from core import config
from core.models import Concept

from . import slides
from .claude_client import run_claude

GEN_SYSTEM_PROMPT = """You write multiple-choice questions (MCQs) from a study slide (= what the student
actually learned), to check genuine understanding. The exam is entirely in English, so **write everything
in English**. Strict rules:
1. Each question must hinge on SPECIFIC content from the slide (specific definitions, distinctions, steps,
   numbers, the material's particular wording). It must be **unanswerable by someone who hasn't studied
   this material**; do not test general knowledge or ask vague "which of the following is true".
2. Exactly 4 options, **only one correct** (answer_index 0–3); the other 3 are **distractors** that are
   plausible and target common misconceptions or easily-confused neighbouring concepts — never obviously
   wrong or irrelevant.
3. type: conceptual / calculation / application. For calculation, options are concrete numbers
   (distractors = results of common calculation mistakes).
4. explanation: why the correct option is right and why each distractor is wrong (grounded in the material).
5. **Write each stem like a real exam question.** NEVER refer to "the slide", "the card", "the material",
   "the text", "the passage", "according to the notes/slides", etc. Ask directly about the subject matter
   itself.
6. **Wrap ALL mathematical notation in LaTeX delimiters** — inline `$...$`, display `$$...$$`. Every
   variable, symbol, formula and quantity with notation must sit inside `$...$`, e.g.
   `$R_s = R_1 \\times R_2 \\times \\cdots \\times R_n$`, `$\\lambda$`, `$e^{-\\lambda t}$`, `$MTBF$`,
   `$R_s = 1-(1-R)^n$`. NEVER emit bare LaTeX commands (`\\times`, `\\lambda`) or bare subscripts/superscripts
   (`R_s`, `e^{-x}`) outside `$...$` — that renders as garbled text. This applies to the question stem,
   ALL four options, and the explanation.
Stay within the slide/material. Output only the structured result matching the schema, in English."""

GEN_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "type": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"},
                                "minItems": 4, "maxItems": 4},
                    "answer_index": {"type": "integer", "minimum": 0, "maximum": 3},
                    "explanation": {"type": "string"},
                },
                "required": ["question", "type", "options", "answer_index", "explanation"],
            },
        }
    },
    "required": ["questions"],
}

VALIDATE_SYSTEM_PROMPT = """你是嚴格的審題員。逐題判斷：這題是否「**必須讀過該課教材才答得出來**」、
且「只有一個明確正解、誘答不會也算對」。若用通識/常識就能答、題目太空泛、或正解不只一個/根本沒正解
→ keep=false。否則 keep=true。results 的順序與題目順序一致。只輸出符合 schema 的結構化結果。"""

VALIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "keep": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["keep", "reason"],
            },
        }
    },
    "required": ["results"],
}


def _valid_q(q: dict) -> bool:
    opts = q.get("options") or []
    return (
        bool(q.get("question"))
        and isinstance(opts, list) and len(opts) == 4
        and isinstance(q.get("answer_index"), int) and 0 <= q["answer_index"] <= 3
    )


def _generate_validated(concept: Concept, count: int, model: str | None = None) -> list[dict]:
    """生成 count 題 MCQ（扣深度投影片）並過審題關卡。回傳通過的題（list）。"""
    slide = slides.ensure_slide(concept, model)
    gen = run_claude(
        f"概念：{concept.name}\n深度投影片要點（唯一出題範圍）：\n{slides.slide_as_text(slide)}\n\n"
        f"請出 {count + 2} 題單選題（多出 2 題備審）。",
        system_prompt=GEN_SYSTEM_PROMPT, schema=GEN_SCHEMA,
        model=model or config.QUIZ_GEN_MODEL,
    )
    qs = [q for q in (gen.data.get("questions", []) if isinstance(gen.data, dict) else []) if _valid_q(q)]
    if not qs:
        return []
    lines = [
        f"{i + 1}. {q['question']}\n   選項：{q['options']}（正解 index={q['answer_index']}）"
        for i, q in enumerate(qs)
    ]
    val = run_claude(
        "請逐題審查以下單選題：\n" + "\n".join(lines),
        system_prompt=VALIDATE_SYSTEM_PROMPT, schema=VALIDATE_SCHEMA, model=model,
    )
    results = val.data.get("results", []) if isinstance(val.data, dict) else []
    kept = [q for i, q in enumerate(qs) if i >= len(results) or results[i].get("keep", True)]
    return kept or qs


def build_bank(concept: Concept, k: int = config.QUIZ_BANK_SIZE, model: str | None = None) -> list[dict]:
    """預建題庫：生成 k 題存進 Concept.quiz_bank。測驗時即可直接抽、免即時生成。"""
    bank = _generate_validated(concept, k, model)
    concept.quiz_bank = bank
    concept.save(update_fields=["quiz_bank"])
    return bank


def generate_quiz(
    concept: Concept, n: int = config.QUIZ_DEFAULT_N, model: str | None = None
) -> list[dict]:
    """測驗用題目：有題庫就**直接抽 n 題（瞬間、免 LLM）**；沒有才即時生成當後備。"""
    bank = concept.quiz_bank or []
    if len(bank) >= n:
        return random.sample(bank, n)
    if bank:  # 題庫不足 n 題就全給
        return list(bank)
    # 後備：即時生成，並**存進題庫**（自我加溫：此概念下次測驗就瞬間）
    fresh = _generate_validated(concept, n, model)
    if fresh:
        concept.quiz_bank = fresh
        concept.save(update_fields=["quiz_bank"])
    return fresh[:n]
