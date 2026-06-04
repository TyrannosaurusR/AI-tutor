"""預建題庫：為概念批次生成 MCQ 題庫（存 Concept.quiz_bank），讓測驗時瞬間出題。

用法：
  python manage.py build_quizzes 生管教材           # 整門課
  python manage.py build_quizzes 生管教材 --model sonnet  # 用較快/便宜的模型建題庫
  python manage.py build_quizzes <章節docid>        # 只建某章
具檢查點：已有題庫的概念會跳過（--force 重建）。
"""

from django.core.management.base import BaseCommand, CommandError

from core import config
from core.agents.quiz import build_bank
from core.models import Concept


class Command(BaseCommand):
    help = "批次預建 MCQ 題庫（Concept.quiz_bank）。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="課程名 或 教材 id")
        parser.add_argument("--k", type=int, default=config.QUIZ_BANK_SIZE, help="每概念題數")
        parser.add_argument("--force", action="store_true", help="已有題庫也重建")
        parser.add_argument("--chapter", default=None, help="只跑該 chapter_label（例如 Ch4）")
        parser.add_argument("--model", default=None)

    def handle(self, *args, **opts):
        t = opts["target"]
        # 課程模式只建「章節概念」（學習主線）；課本/筆記等跨章教材的概念不預建（要用時自我加溫）。
        qs = Concept.objects.filter(document_id=int(t)) if t.isdigit() \
            else Concept.objects.filter(document__course=t, document__is_chapter=True)
        if opts["chapter"]:
            qs = qs.filter(document__chapter_label=opts["chapter"])
        concepts = list(qs)
        if not concepts:
            raise CommandError("找不到概念。")

        todo = concepts if opts["force"] else [c for c in concepts if not c.quiz_bank]
        self.stdout.write(f"要建題庫：{len(todo)}/{len(concepts)} 概念（每題庫 {opts['k']} 題）…")
        for i, c in enumerate(todo, 1):
            bank = build_bank(c, k=opts["k"], model=opts["model"])
            self.stdout.write(f"  [{i}/{len(todo)}] {c.name[:24]}：{len(bank)} 題")
        self.stdout.write(self.style.SUCCESS("題庫建置完成。"))
