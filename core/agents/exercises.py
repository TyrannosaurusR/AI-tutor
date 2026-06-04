"""從教材（如課本）擷取真實習題：原文照抄題目，Solved Problems 連解答一起抓。

逐段擷取，每段做完標記 Section.exercises_extracted（檢查點，中斷可續跑）。
"""

from __future__ import annotations

import re

from core import config
from core.models import Exercise, Section

from .claude_client import run_claude

# 習題區標記（章末）。沒有這些標記的段落就沒有習題，直接略過、不呼叫 LLM。
PROBLEM_MARKER = re.compile(r"Solved\s+Problems|\bProblems\b|Discussion\s+and\s+Review", re.I)
# 習題在章末，只取尾段做擷取，避免把整段（可能上萬 token）丟進去而逾時。
PROBLEM_REGION_CHARS = 28000
# 每次擷取的視窗字數：輸出量（逐題照抄）才是瓶頸，視窗小→單次題數少→不逾時。
WINDOW_CHARS = 8000


def normalize_chapter_label(s: str) -> str:
    """把擷取出的章節字串正規化成課程章節標籤（Ch3 / S4 …），對不上則空字串。"""
    s = s or ""
    if re.search(r"supplement", s, re.I):
        m = re.search(r"(\d+)", s)
        return f"S{int(m.group(1))}" if m else ""
    m = re.search(r"chapter\s*(\d+)|chap\.?\s*0*(\d+)|\bch\.?\s*(\d+)", s, re.I)
    if m:
        n = next(g for g in m.groups() if g)
        return f"Ch{int(n)}"
    return ""


def _problem_region(text: str) -> str:
    """若這段含習題標記，回傳其尾段（習題集中處）；否則回傳空字串。"""
    if not PROBLEM_MARKER.search(text):
        return ""
    return text[-PROBLEM_REGION_CHARS:]


def _windows(text: str, size: int = WINDOW_CHARS) -> list[str]:
    """把習題區切成 ~size 字的視窗（盡量在段落邊界切），逐窗擷取避免單次輸出爆量。"""
    paras = re.split(r"\n\s*\n", text)
    windows, buf = [], ""
    for p in paras:
        if buf and len(buf) + len(p) > size:
            windows.append(buf)
            buf = ""
        buf += ("\n\n" if buf else "") + p
    if buf:
        windows.append(buf)
    return windows

EXTRACT_SYSTEM_PROMPT = """你是助教，要從一段教科書內容中『擷取出真正的習題』（章末 Problems、
Solved Problems、Discussion/Review 之類）。嚴格遵守：
1. statement：把題目敘述『原文照抄』（含小題 a/b/c、數據、表格內容盡量保留），不要自己改寫或作答。
2. 若該題是「Solved Problem」且內文附有解答，把解答整理到 solution；一般 Problem 沒附解答就留空。
3. chapter：標出它屬於哪一章（如 "Chapter 12 Inventory Management" 或 "Ch12"）。
4. number：題號（如 "Problem 31"、"Solved Problem 2"）。kind：solved 或 problem。
5. 只抽『真的是給學生做的題目』；課文解說、例題說明、目錄、圖表標題都不要當習題。
6. 這一段如果根本沒有習題，就回傳空陣列。
全部保留原文語言（多為英文），只輸出符合 schema 的結構化結果。"""

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "exercises": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "chapter": {"type": "string"},
                    "number": {"type": "string"},
                    "kind": {"type": "string", "enum": ["problem", "solved"]},
                    "statement": {"type": "string"},
                    "solution": {"type": "string"},
                },
                "required": ["chapter", "number", "kind", "statement", "solution"],
            },
        }
    },
    "required": ["exercises"],
}


def extract_from_section(section: Section, model: str | None = None) -> list[dict]:
    region = _problem_region(section.text)
    if not region:  # 這段沒有習題標記 → 跳過，不浪費呼叫
        return []
    out: list[dict] = []
    for win in _windows(region):
        prompt = (
            f"以下是教科書某章「章末習題區」的一段文字（頁 {section.page_start}–{section.page_end} 附近）。"
            "請擷取其中所有真正的習題：\n---\n"
            f"{win}\n---"
        )
        res = run_claude(
            prompt, system_prompt=EXTRACT_SYSTEM_PROMPT, schema=EXTRACT_SCHEMA,
            model=model or config.DEFAULT_MODEL, timeout=420,
        )
        if isinstance(res.data, dict):
            out.extend(res.data.get("exercises", []))
    return out


GRADE_SYSTEM_PROMPT = """You grade a student's answer to a textbook problem, using the book's reference
solution if given. The exam is in English, so **respond in English**. Provide:
- score: 0~1 (fully correct = 1; partial credit otherwise)
- feedback: short, encouraging; point out what's right and what's missing/wrong
- correct_answer: the key points of the correct answer; follow the book's solution if provided,
  otherwise solve it correctly yourself (include the key steps)
Output only the structured result matching the schema, in English."""

GRADE_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "feedback": {"type": "string"},
        "correct_answer": {"type": "string"},
    },
    "required": ["score", "feedback", "correct_answer"],
}


def grade_exercise(exercise, learner_answer: str, model: str | None = None) -> dict:
    ref = (
        f"書上參考解答：{exercise.solution}\n"
        if exercise.solution
        else "（本題課本未附解答，請你自行解出正確答案再評分）\n"
    )
    prompt = (
        f"題目：{exercise.statement}\n{ref}"
        f"學習者的答案：{learner_answer}"
    )
    res = run_claude(
        prompt, system_prompt=GRADE_SYSTEM_PROMPT, schema=GRADE_SCHEMA,
        model=model or config.QUIZ_GEN_MODEL,  # 解題/批改用較強模型
    )
    if isinstance(res.data, dict):
        return res.data
    return {"score": 0.0, "feedback": "（批改失敗）", "correct_answer": ""}


def extract_document(doc, model: str | None = None, force: bool = False, progress=None) -> dict:
    """逐段擷取整份教材的習題（檢查點：已抽過的段落跳過）。回傳統計。"""
    sections = list(doc.sections.all())
    total_created = 0
    order = doc.exercises.count()
    for idx, sec in enumerate(sections, 1):
        if sec.exercises_extracted and not force:
            if progress:
                progress(idx, len(sections), sec, cached=True, n=0)
            continue
        items = extract_from_section(sec, model)
        if force:
            sec.exercises.all().delete()
        for it in items:
            stmt = (it.get("statement") or "").strip()
            if not stmt:
                continue
            ch_str = (it.get("chapter") or "").strip()
            Exercise.objects.create(
                document=doc, source_section=sec,
                chapter=ch_str[:128],
                chapter_label=normalize_chapter_label(ch_str),
                number=(it.get("number") or "").strip()[:64],
                kind="solved" if it.get("kind") == "solved" else "problem",
                statement=stmt, solution=(it.get("solution") or "").strip(),
                page=sec.page_start, order=order,
            )
            order += 1
            total_created += 1
        sec.exercises_extracted = True
        sec.save(update_fields=["exercises_extracted"])
        if progress:
            progress(idx, len(sections), sec, cached=False, n=len(items))
    return {"n_exercises": doc.exercises.count(), "n_new": total_created}
