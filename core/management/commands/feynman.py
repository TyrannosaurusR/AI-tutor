"""費曼學習法指令（互動式，請在你自己的終端機跑）。

用法：
  python manage.py feynman sample_textbook
  python manage.py feynman 3 --concept 產能
對話中：/done 結束並評估、 /quit 直接離開。
"""

import sys

from django.core.management.base import BaseCommand, CommandError

from core import tutoring
from core.models import LearnerState
from core.selectors import pick_concept


class Command(BaseCommand):
    help = "用費曼學習法：你把概念講給 AI 新手聽，它追問並評估你的理解。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="教材 id 或名稱關鍵字")
        parser.add_argument("--concept", default=None, help="指定概念名稱關鍵字")
        parser.add_argument("--model", default=None)

    def handle(self, *args, **opts):
        for stream in (sys.stdout, sys.stdin):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
        try:
            concept = pick_concept(opts["target"], opts["concept"])
        except ValueError as e:
            raise CommandError(str(e))
        state, _ = LearnerState.objects.get_or_create(concept=concept)
        tutoring.feynman_phase(
            concept, state, write=self.stdout.write, read=input, model=opts["model"]
        )
