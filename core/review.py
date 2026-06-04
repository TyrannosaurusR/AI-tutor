"""Reviewer：依間隔複習排程，找出「今天該複習」的概念。

排程邏輯（升降級 + 間隔天數）寫在 LearnerState.record_result；
這裡只負責查詢到期項目。
"""

from __future__ import annotations

from django.utils import timezone

from core.models import Document, LearnerState


def due_states(doc: Document | None = None, now=None) -> list[LearnerState]:
    """回傳已到複習期（review_due <= now）的 LearnerState，最逾期者在前。"""
    now = now or timezone.now()
    qs = LearnerState.objects.filter(
        review_due__isnull=False, review_due__lte=now
    ).select_related("concept", "concept__document")
    if doc:
        qs = qs.filter(concept__document=doc)
    return list(qs.order_by("review_due"))
