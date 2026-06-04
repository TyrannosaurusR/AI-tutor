"""網頁觸發的背景處理（單機自用，用 daemon thread 即可）。

進度不靠 thread 狀態，而是讀 DB 檢查點（Section.analysis_json / Lesson），
所以即使 thread 結束、頁面重整，進度仍正確。
"""

from __future__ import annotations

import threading

from django.db import close_old_connections

_running: set[int] = set()
_lock = threading.Lock()


def is_running(doc_id: int) -> bool:
    with _lock:
        return doc_id in _running


def _worker(doc_id: int) -> None:
    from core.agents.analyzer import run_analyzer
    from core.agents.planner import run_planner
    from core.models import Document

    try:
        doc = Document.objects.get(id=doc_id)
        run_analyzer(doc)   # 具檢查點：已分析的段會跳過
        run_planner(doc)    # 分批切課
    except Exception:
        pass  # 失敗也沒關係：檢查點已存，重按可續跑
    finally:
        with _lock:
            _running.discard(doc_id)
        close_old_connections()  # 釋放此 thread 的 DB 連線


def start_processing(doc_id: int) -> bool:
    """啟動背景分析+規劃。已在跑則回傳 False。"""
    with _lock:
        if doc_id in _running:
            return False
        _running.add(doc_id)
    threading.Thread(target=_worker, args=(doc_id,), daemon=True).start()
    return True
