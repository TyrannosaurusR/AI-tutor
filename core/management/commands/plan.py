"""規劃課程指令（Planner agent）。

用法：
  python manage.py plan              # 規劃所有已分析教材
  python manage.py plan 1            # 依 id
  python manage.py plan inventory    # 依名稱關鍵字
"""

from django.core.management.base import BaseCommand, CommandError

from core.agents.planner import run_planner
from core.models import Document


class Command(BaseCommand):
    help = "用 Planner agent 把概念依賴圖排成有序課程（含 Bloom 目標）。"

    def add_arguments(self, parser):
        parser.add_argument("target", nargs="?", default=None,
                            help="教材 id 或名稱關鍵字；省略則全部。")
        parser.add_argument("--model", default=None, help="覆寫模型。")

    def _resolve_docs(self, target):
        qs = Document.objects.all()
        if target is None:
            return list(qs)
        if target.isdigit():
            return list(qs.filter(pk=int(target)))
        return list(qs.filter(name__icontains=target))

    def handle(self, *args, **opts):
        docs = self._resolve_docs(opts["target"])
        if not docs:
            raise CommandError("找不到符合的教材。")

        def progress(idx, total, size, error=None):
            if error:
                self.stdout.write(self.style.WARNING(f"  批 {idx}/{total}（{size}概念）失敗：{error[:80]}"))
            else:
                self.stdout.write(f"  批 {idx}/{total}（{size}概念）完成")

        for doc in docs:
            self.stdout.write(f"規劃中：{doc.name}（分批）…")
            stats = run_planner(doc, model=opts["model"], progress=progress)
            msg = (
                f"[OK] {doc.name}：{stats['n_lessons']} 課 / "
                f"涵蓋 {stats['n_assigned']} 概念"
            )
            if stats["n_leftover"]:
                msg += f"（{stats['n_leftover']} 個歸入補充課）"
            self.stdout.write(self.style.SUCCESS(msg))

            lessons = doc.lessons.all()
            preview = lessons[:8]
            for lesson in preview:
                names = "、".join(c.name for c in lesson.concepts.all())
                self.stdout.write(f"  {lesson}　[{names[:60]}]")
            if lessons.count() > len(preview):
                self.stdout.write(f"  …（其餘 {lessons.count() - len(preview)} 課，詳見網頁或 Admin）")
