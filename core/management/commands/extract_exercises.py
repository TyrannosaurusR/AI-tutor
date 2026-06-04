"""從教材擷取真實習題（如課本章末 Problems / Solved Problems）。

用法：
  python manage.py extract_exercises 23          # 對教材 id=23（課本）擷取
  python manage.py extract_exercises 課本 --force # 重抽
逐段擷取、有檢查點，中斷可重跑續做。
"""

from django.core.management.base import BaseCommand, CommandError

from core.agents.exercises import extract_document
from core.models import Document


class Command(BaseCommand):
    help = "從教材擷取真實習題（原文照抄，Solved Problems 連解答）。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="教材 id 或名稱關鍵字")
        parser.add_argument("--model", default=None)
        parser.add_argument("--force", action="store_true", help="忽略檢查點重抽。")

    def handle(self, *args, **opts):
        t = opts["target"]
        qs = Document.objects.all()
        doc = qs.filter(pk=int(t)).first() if t.isdigit() else qs.filter(name__icontains=t).first()
        if not doc:
            raise CommandError("找不到教材。")

        def progress(idx, total, sec, cached, n):
            tag = "（已抽，跳過）" if cached else f"→ {n} 題"
            self.stdout.write(f"  段 {idx}/{total} 頁{sec.page_start}-{sec.page_end} {tag}")

        self.stdout.write(f"擷取習題：{doc.name}（{doc.sections.count()} 段）…")
        stats = extract_document(doc, model=opts["model"], force=opts["force"], progress=progress)
        self.stdout.write(self.style.SUCCESS(
            f"[OK] {doc.name}：共 {stats['n_exercises']} 題（本次新增 {stats['n_new']}）"
        ))
