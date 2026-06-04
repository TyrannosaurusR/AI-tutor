"""共用的取材：給一個概念，回傳它的教學依據文字（來源段落）。

抽成獨立模組避免 explainer / cards / quiz 之間的 import 循環。
"""

from __future__ import annotations

from core.models import Concept


def get_material_text(concept: Concept) -> str:
    """只取該概念的來源段落（避免把整本書塞進 context）；無段落則退回全文。"""
    sections = concept.sections.all()
    if sections:
        return "\n\n".join(f"【{s.title}】\n{s.text}" for s in sections)
    return concept.document.raw_text
