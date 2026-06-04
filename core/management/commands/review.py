"""間隔複習指令（Reviewer）。

用法：
  python manage.py review                 # 列出今天該複習的概念
  python manage.py review inventory        # 限定某教材
  python manage.py review --quiz           # 對每個到期概念跑一次測驗（互動式）
"""

import sys

from django.core.management.base import BaseCommand
from django.utils import timezone

from core import tutoring
from core.review import due_states
from core.selectors import resolve_document


class Command(BaseCommand):
    help = "依間隔複習排程，列出今天該複習的概念，並可立即測驗。"

    def add_arguments(self, parser):
        parser.add_argument("target", nargs="?", default=None, help="教材 id 或名稱關鍵字（可省略）")
        parser.add_argument("--quiz", action="store_true", help="對每個到期概念跑一次測驗。")
        parser.add_argument("--model", default=None)

    def handle(self, *args, **opts):
        for stream in (sys.stdout, sys.stdin):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass

        doc = resolve_document(opts["target"]) if opts["target"] else None
        states = due_states(doc)
        if not states:
            self.stdout.write("目前沒有到期該複習的概念 🎉")
            return

        now = timezone.now()
        self.stdout.write(f"今天該複習（{len(states)} 個）：")
        for s in states:
            overdue = (now - s.review_due).days
            self.stdout.write(
                f"  · [{s.concept.document.name}] {s.concept.name}"
                f"　掌握度 {s.mastery:.0%}　逾期 {overdue} 天"
            )

        if not opts["quiz"]:
            self.stdout.write("\n加 --quiz 可立即逐一複習測驗。")
            return

        write = self.stdout.write
        for s in states:
            if tutoring.quiz_phase(
                s.concept, s, write=write, read=input, model=opts["model"]
            ) == "quit":
                write("（已存檔離開。）")
                return
        write("\n複習完成！")
