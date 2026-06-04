"""測驗指令（互動式，請在你自己的終端機跑）。

用法：
  python manage.py quiz sample_textbook
  python manage.py quiz 3 --concept 產能 --n 4
作答中：直接輸入答案；/skip 跳過該題、/quit 中止。
"""

import sys

from django.core.management.base import BaseCommand, CommandError

from core import config, tutoring
from core.models import LearnerState
from core.selectors import pick_concept


class Command(BaseCommand):
    help = "針對概念出題、批改、診斷迷思，並更新掌握度。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="教材 id 或名稱關鍵字")
        parser.add_argument("--concept", default=None, help="指定概念名稱關鍵字")
        parser.add_argument(
            "--n", type=int, default=config.QUIZ_DEFAULT_N,
            help=f"題數（預設 {config.QUIZ_DEFAULT_N}）",
        )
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
        tutoring.quiz_phase(
            concept, state, write=self.stdout.write, read=input,
            model=opts["model"], n=opts["n"],
        )
