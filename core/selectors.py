"""共用的查詢輔助：解析教材、挑選概念。"""

from __future__ import annotations

from core.agents.planner import topological_concepts
from core.models import Document


def resolve_document(target: str) -> Document | None:
    qs = Document.objects.all()
    if target.isdigit():
        return qs.filter(pk=int(target)).first()
    return qs.filter(name__icontains=target).first()


def pick_concept(target: str, concept_kw: str | None = None):
    """挑一個概念：指定關鍵字則找它，否則挑（拓樸序中）第一個未掌握的。"""
    doc = resolve_document(target)
    if not doc:
        raise ValueError("找不到教材。")
    ordered = topological_concepts(doc)
    if not ordered:
        raise ValueError("這份教材還沒有概念，請先 analyze。")
    if concept_kw:
        for c in ordered:
            if concept_kw in c.name:
                return c
        raise ValueError(f"找不到概念：{concept_kw}")
    for c in ordered:
        state = getattr(c, "state", None)
        if not state or state.status != "mastered":
            return c
    return ordered[0]
