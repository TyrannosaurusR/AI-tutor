"""Analyzer agent（map-reduce 版）：適合數百頁大教材。

- Map：逐段（Section）獨立分析，token 受控、注意力集中 → 不碰 context 上限、較不失真。
- Reduce：跨段去重概念、用全域概念集建立依賴圖、補跨章先修關係與整體大綱。
- 每個概念記住來源段落（provenance），供教學時只取相關段落。

呼叫次數 = 段數 + 1（reduce）。段越大呼叫越少但越接近失真臨界（見 ingestion 的 token 預算）。
"""

from __future__ import annotations

import re

from django.db import transaction
from django.utils import timezone

from core.models import Concept, ConceptEdge, Document, Section

from .claude_client import run_claude

MAP_SYSTEM_PROMPT = """你是課程分析師。會拿到一份教材的「其中一段」內容。
任務是抽取這一段真正要「學會」的核心概念（約 3～10 個）。每個概念給：
- name：簡短名稱
- summary：一到兩句白話摘要
- difficulty：1（很易）~ 5（很難）
- prerequisites：此概念的先修概念名稱（可引用整份教材其他段落的概念）；沒有就空陣列
只根據這段內容，不要臆造教材沒有的東西。全部用繁體中文，只輸出符合 schema 的結構化結果。"""

MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "concepts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "summary": {"type": "string"},
                    "difficulty": {"type": "integer", "minimum": 1, "maximum": 5},
                    "prerequisites": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "summary", "difficulty", "prerequisites"],
            },
        }
    },
    "required": ["concepts"],
}

REDUCE_SYSTEM_PROMPT = """你是課程總編。會拿到整份教材各段抽取、已去重的概念清單。請：
1. outline：產生整份教材由上而下的主題大綱（數條）。
2. extra_edges：補上「跨段落、重要」的先修關係（from 必須先學才能學 to），
   名稱必須與清單中的概念完全一致，只列真正必要、且清單內既有的概念。
全部用繁體中文，只輸出符合 schema 的結構化結果。"""

REDUCE_SCHEMA = {
    "type": "object",
    "properties": {
        "outline": {"type": "array", "items": {"type": "string"}},
        "extra_edges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                },
                "required": ["from", "to"],
            },
        },
    },
    "required": ["outline", "extra_edges"],
}


def _norm(name: str) -> str:
    """概念去重用的正規化鍵：去空白、轉小寫。"""
    return re.sub(r"\s+", "", (name or "")).strip().lower()


def map_section(section: Section, model: str | None = None) -> list[dict]:
    prompt = (
        f"段落標題：{section.title}\n"
        f"以下是這一段教材內容：\n---\n{section.text}\n---\n"
        "請抽取這一段的核心概念。"
    )
    res = run_claude(prompt, system_prompt=MAP_SYSTEM_PROMPT, schema=MAP_SCHEMA, model=model)
    return res.data.get("concepts", []) if isinstance(res.data, dict) else []


def reduce_pass(concept_list: list[dict], model: str | None = None) -> dict:
    if not concept_list:
        return {"outline": [], "extra_edges": []}
    lines = [
        f"- {c['name']}（難度 {c['difficulty']}）：{c['summary']}" for c in concept_list
    ]
    prompt = (
        "以下是從整份教材各段抽取、已去重的概念清單：\n"
        + "\n".join(lines)
        + "\n\n請產生整體大綱，並補上跨段落的重要先修關係。"
    )
    res = run_claude(
        prompt, system_prompt=REDUCE_SYSTEM_PROMPT, schema=REDUCE_SCHEMA, model=model
    )
    return res.data if isinstance(res.data, dict) else {"outline": [], "extra_edges": []}


def _reachable(adj: dict[int, set[int]], src: int, dst: int) -> bool:
    """src 是否能走到 dst（用於避免加入會成環的邊）。"""
    stack = [src]
    seen = set()
    while stack:
        n = stack.pop()
        if n == dst:
            return True
        if n in seen:
            continue
        seen.add(n)
        stack.extend(adj.get(n, ()))
    return False


@transaction.atomic
def save_analysis(doc, merged: dict, prereq_pairs: list[tuple[str, str]], outline: list) -> dict:
    """寫入概念與依賴圖（idempotent）。加邊時避免成環，保持 DAG。"""
    doc.concepts.all().delete()

    key_to_obj: dict[str, Concept] = {}
    for m in sorted(merged.values(), key=lambda x: x["order"]):
        obj = Concept.objects.create(
            document=doc,
            name=m["name"],
            summary=m["summary"],
            difficulty=m["difficulty"],
            order=m["order"],
        )
        if m["sections"]:
            obj.sections.set(list(m["sections"]))
        key_to_obj[_norm(m["name"])] = obj

    adj: dict[int, set[int]] = {o.id: set() for o in key_to_obj.values()}
    edges = 0
    for prereq, concept in prereq_pairs:
        f = key_to_obj.get(_norm(prereq))
        t = key_to_obj.get(_norm(concept))
        if not f or not t or f.id == t.id:
            continue
        if t.id in adj[f.id]:  # 已存在
            continue
        if _reachable(adj, t.id, f.id):  # 加 f->t 會成環 → 跳過
            continue
        ConceptEdge.objects.get_or_create(from_concept=f, to_concept=t)
        adj[f.id].add(t.id)
        edges += 1

    doc.outline = outline
    doc.analyzed_at = timezone.now()
    doc.save(update_fields=["outline", "analyzed_at"])
    return {"n_concepts": len(merged), "n_edges": edges, "n_sections": doc.sections.count()}


def run_analyzer(
    doc: Document, model: str | None = None, force: bool = False, progress=None,
    sections=None,
) -> dict:
    """map-reduce 分析。具檢查點：每段 map 結果存在 Section.analysis_json，
    已分析過的段落會跳過（不再呼叫 LLM），中斷後重跑可續跑。force=True 則全部重算。

    sections：指定要分析的段落集（預設為 doc 自己的段落）。章節制下可傳入
    「該章所有檔案（主投影片+補充）的段落」，概念會掛在 doc（章節主檔）上、
    sections 橫跨多檔 → 達成「每章整合所有相關檔案」。
    progress(idx, total, section, cached) 為可選的進度回呼。
    """
    if sections is None:
        sections = list(doc.sections.all())
    if not sections:
        raise RuntimeError(f"{doc.name} 沒有段落，請先 `manage.py ingest`。")

    # ---- MAP（逐段，含檢查點）----
    merged: dict[str, dict] = {}
    prereq_pairs: list[tuple[str, str]] = []
    order_counter = 0
    for idx, sec in enumerate(sections, 1):
        if force or sec.analysis_json is None:
            concepts = map_section(sec, model)
            sec.analysis_json = concepts
            sec.save(update_fields=["analysis_json"])  # 立即存檔 → 中斷不丟進度
            cached = False
        else:
            concepts = sec.analysis_json
            cached = True
        if progress:
            progress(idx, len(sections), sec, cached)

        for c in concepts:
            name = (c.get("name") or "").strip()
            if not name:
                continue
            key = _norm(name)
            if key not in merged:
                merged[key] = {
                    "name": name,
                    "summary": c.get("summary", ""),
                    "difficulty": int(c.get("difficulty", 3)),
                    "sections": set(),
                    "order": order_counter,
                }
                order_counter += 1
            m = merged[key]
            m["sections"].add(sec.id)
            if len(c.get("summary", "")) > len(m["summary"]):
                m["summary"] = c["summary"]
            m["difficulty"] = max(m["difficulty"], int(c.get("difficulty", 3)))
            for pr in c.get("prerequisites", []):
                prereq_pairs.append((pr, name))

    # ---- REDUCE ----
    concept_list = [
        {"name": m["name"], "summary": m["summary"], "difficulty": m["difficulty"]}
        for m in merged.values()
    ]
    red = reduce_pass(concept_list, model)
    for e in red.get("extra_edges", []):
        f, t = e.get("from"), e.get("to")
        if f and t:
            prereq_pairs.append((f, t))

    return save_analysis(doc, merged, prereq_pairs, red.get("outline", []))
