"""互動式講解指令（Explainer，蘇格拉底式）。逐一概念講解。

用法（互動式，請在你自己的終端機跑）：
  python manage.py teach inventory
  python manage.py teach 2 --restart
對話中：/next 下一個、/mastered 標記掌握、/quit 離開。
"""

import sys

from django.core.management.base import BaseCommand, CommandError

from core import tutoring
from core.agents.planner import topological_concepts
from core.models import LearnerState
from core.selectors import resolve_document


class Command(BaseCommand):
    help = "互動式蘇格拉底講解，逐一概念帶學習者學會教材。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="教材 id 或名稱關鍵字")
        parser.add_argument("--model", default=None)
        parser.add_argument("--restart", action="store_true", help="忽略既有進度，從頭重教。")

    def handle(self, *args, **opts):
        for stream in (sys.stdout, sys.stdin):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass

        doc = resolve_document(opts["target"])
        if not doc:
            raise CommandError("找不到教材。")
        ordered = topological_concepts(doc)
        if not ordered:
            raise CommandError("這份教材還沒有概念，請先 analyze + plan。")

        write = self.stdout.write
        write(f"開始講解：{doc.name}（共 {len(ordered)} 個概念）")
        write("指令：/next 下一個、/mastered 標記掌握、/quit 離開。")

        for idx, concept in enumerate(ordered, 1):
            state, _ = LearnerState.objects.get_or_create(concept=concept)
            if not opts["restart"] and state.status == "mastered":
                write(f"（{idx}/{len(ordered)} {concept.name}：已掌握，略過）")
                continue
            result = tutoring.explain_phase(
                concept, state, write=write, read=input,
                model=opts["model"], restart=opts["restart"],
            )
            if result == "quit":
                write("（已儲存進度，下次見。）")
                return
        write("\n所有概念都講過一輪了！可接 feynman / quiz 檢核，或用 learn 走完整流程。")
