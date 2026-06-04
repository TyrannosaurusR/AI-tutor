"""Planner agent：概念依賴圖 → 有序課程。

分工：
- 順序由 Python 拓樸排序決定（可靠、保證符合先修關係，不交給 LLM 賭）。
- LLM 只負責「把相鄰概念切成有意義的課」+「定 Bloom 認知層級目標」。
"""

from __future__ import annotations

import heapq
import re

from django.db import transaction

from core import config
from core.models import Concept, ConceptEdge, Document, Lesson

from .claude_client import run_claude

BLOOM_LEVELS = ["記憶", "理解", "應用", "分析", "評估", "創造"]

SYSTEM_PROMPT = f"""你是課程設計師。會拿到一份教材「已依先修關係排好序」的概念清單，
任務是把它規劃成一套循序漸進的課程。請遵守：

1. 依照給定順序，把相鄰且相關的概念合併成「課」（每課 1～3 個概念較佳），
   不可調動概念先後順序（順序已考慮先修關係）。
2. 每課給一個清楚的 title，但「不要」自行加「第N課」之類的序號前綴（系統會自動編號）。
3. 每課訂 2～4 條學習目標，每條標注 Bloom 認知層級，層級只能是：
   {"、".join(BLOOM_LEVELS)}。由淺到深，動詞要具體可檢核
   （例如「能計算…」「能解釋…為何…」）。
4. concept_names 必須完全照抄清單中的概念名稱。每個概念只能歸進一課。
5. 全部用繁體中文，只輸出符合 schema 的結構化結果。"""

PLANNER_SCHEMA = {
    "type": "object",
    "properties": {
        "lessons": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "concept_names": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "objectives": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "level": {"type": "string", "enum": BLOOM_LEVELS},
                                "goal": {"type": "string"},
                            },
                            "required": ["level", "goal"],
                        },
                    },
                },
                "required": ["title", "concept_names", "objectives"],
            },
        }
    },
    "required": ["lessons"],
}


def topological_concepts(doc: Document) -> list[Concept]:
    """依先修關係拓樸排序；同層用教材出現順序（concept.order）當優先序。

    若偵測到環（理論上 Analyzer 不該產生），退回單純照 order 排。
    """
    concepts = list(doc.concepts.all())
    by_id = {c.id: c for c in concepts}
    indeg = {c.id: 0 for c in concepts}
    adj: dict[int, list[int]] = {c.id: [] for c in concepts}

    edges = ConceptEdge.objects.filter(from_concept__document=doc)
    for e in edges:
        adj[e.from_concept_id].append(e.to_concept_id)
        indeg[e.to_concept_id] += 1

    heap = [(by_id[cid].order, cid) for cid, d in indeg.items() if d == 0]
    heapq.heapify(heap)
    ordered: list[Concept] = []
    while heap:
        _, cid = heapq.heappop(heap)
        ordered.append(by_id[cid])
        for nxt in adj[cid]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(heap, (by_id[nxt].order, nxt))

    if len(ordered) != len(concepts):  # 有環，保底
        return sorted(concepts, key=lambda c: c.order)
    return ordered


def plan_lessons(
    doc: Document, ordered: list[Concept], model: str | None = None
) -> dict:
    lines = [
        f"{i + 1}. {c.name}（難度 {c.difficulty}）：{c.summary}"
        for i, c in enumerate(ordered)
    ]
    prompt = (
        f"教材名稱：{doc.name}\n"
        f"以下概念已依先修關係排好序，請規劃成課程：\n\n" + "\n".join(lines)
    )
    result = run_claude(
        prompt, system_prompt=SYSTEM_PROMPT, schema=PLANNER_SCHEMA, model=model
    )
    if not isinstance(result.data, dict):
        raise RuntimeError(f"Planner 未取得結構化結果：{result.text[:500]}")
    return result.data


@transaction.atomic
def save_plan(doc: Document, data: dict, ordered: list[Concept]) -> dict:
    """寫入課程（idempotent）。確保每個概念都被排進某一課（漏掉的歸入補充課）。"""
    doc.lessons.all().delete()
    by_name = {c.name: c for c in ordered}
    assigned: set[int] = set()

    order = 0
    for lesson_data in data.get("lessons", []):
        title = (lesson_data.get("title") or f"第 {order + 1} 課").strip()
        # 保險：去掉 LLM 可能自帶的「第N課：」前綴，避免和顯示用編號重複。
        title = re.sub(r"^第\s*[一二三四五六七八九十\d]+\s*課[：:、.\s]*", "", title).strip()
        lesson = Lesson.objects.create(
            document=doc,
            order=order,
            title=title or f"第 {order + 1} 課",
            objectives=lesson_data.get("objectives", []),
        )
        matched = []
        for name in lesson_data.get("concept_names", []):
            c = by_name.get((name or "").strip())
            if c and c.id not in assigned:
                matched.append(c)
                assigned.add(c.id)
        lesson.concepts.set(matched)
        order += 1

    leftovers = [c for c in ordered if c.id not in assigned]
    if leftovers:
        lesson = Lesson.objects.create(
            document=doc, order=order, title="補充概念", objectives=[]
        )
        lesson.concepts.set(leftovers)

    return {
        "n_lessons": doc.lessons.count(),
        "n_assigned": len(assigned),
        "n_leftover": len(leftovers),
    }


def run_planner(doc: Document, model: str | None = None, progress=None) -> dict:
    """規劃課程。概念多時**分批**處理（每批 config.PLANNER_BATCH_CONCEPTS 個），
    避免單次呼叫輸出過大而逾時。某批失敗則其概念留給 save_plan 歸入「補充概念」。

    progress(batch_idx, total_batches, size, error=None) 為可選進度回呼。
    """
    if not doc.concepts.exists():
        raise RuntimeError(f"{doc.name} 還沒分析。請先 `manage.py analyze`。")

    ordered = topological_concepts(doc)
    batch = config.PLANNER_BATCH_CONCEPTS
    n_batches = (len(ordered) + batch - 1) // batch
    all_lessons: list[dict] = []
    for bi in range(n_batches):
        chunk = ordered[bi * batch : (bi + 1) * batch]
        try:
            data = plan_lessons(doc, chunk, model=model)
            all_lessons.extend(data.get("lessons", []))
            if progress:
                progress(bi + 1, n_batches, len(chunk))
        except Exception as e:  # 容錯：單批失敗不影響其他批
            if progress:
                progress(bi + 1, n_batches, len(chunk), error=str(e))

    return save_plan(doc, {"lessons": all_lessons}, ordered)
