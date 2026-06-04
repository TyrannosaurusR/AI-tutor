"""Orchestrator 指令：一條龍自動帶學習者學完教材。

對每個尚未掌握的概念，依序自動跑：講解 → 費曼 → 測驗 → 更新掌握度 → 下一概念。
用法（互動式，請在你自己的終端機跑）：
  python manage.py learn sample_textbook
  python manage.py learn 3 --all        # 連已掌握的也重跑
任一階段輸入 /quit 即存檔離開。
"""

import sys

from django.core.management.base import BaseCommand, CommandError

from core import tutoring
from core.agents.planner import topological_concepts
from core.models import LearnerState
from core.selectors import resolve_document


class Command(BaseCommand):
    help = "導師模式：自動串講解→費曼→測驗，逐一概念帶你學完整份教材。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="教材 id 或名稱關鍵字")
        parser.add_argument("--model", default=None)
        parser.add_argument("--all", action="store_true", help="連已掌握的概念也重跑。")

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

        if not opts["all"]:
            todo = []
            for c in ordered:
                state = getattr(c, "state", None)
                if not state or state.status != "mastered":
                    todo.append(c)
        else:
            todo = ordered

        if not todo:
            self.stdout.write("所有概念都已掌握了！用 review 安排複習，或加 --all 重跑。")
            return

        self.stdout.write(
            f"導師模式：{doc.name}（待學 {len(todo)}/{len(ordered)} 概念）\n"
            "每個概念會依序：講解 → 費曼 → 測驗。輸入 /quit 隨時存檔離開。"
        )
        tutoring.learn_session(
            todo, write=self.stdout.write, read=input, model=opts["model"]
        )
