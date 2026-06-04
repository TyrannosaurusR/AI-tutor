"""分析教材指令（Analyzer agent）。

用法：
  python manage.py analyze                # 分析所有已攝取教材
  python manage.py analyze 1              # 依 id
  python manage.py analyze 存貨           # 依名稱關鍵字
  python manage.py analyze --model opus   # 指定模型
"""

from django.core.management.base import BaseCommand, CommandError

from core.agents.analyzer import run_analyzer
from core.models import Document


class Command(BaseCommand):
    help = "用 Analyzer agent 分析教材，產生概念清單與依賴圖。"

    def add_arguments(self, parser):
        parser.add_argument(
            "target",
            nargs="?",
            default=None,
            help="教材 id 或名稱關鍵字；省略則分析全部。",
        )
        parser.add_argument(
            "--model",
            default=None,
            help="覆寫模型（如 opus / sonnet）；省略用 CLI 預設。",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="忽略檢查點，所有段落重新分析。",
        )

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
            raise CommandError("找不到符合的教材。先用 `manage.py ingest` 攝取。")

        def progress(idx, total, section, cached):
            tag = "（快取，跳過）" if cached else ""
            self.stdout.write(f"  段 {idx}/{total}：{section.title[:24]} {tag}")

        for doc in docs:
            self.stdout.write(f"分析中：{doc.name}（{doc.sections.count()} 段，map-reduce）…")
            stats = run_analyzer(
                doc, model=opts["model"], force=opts["force"], progress=progress
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"[OK] {doc.name}：{stats['n_concepts']} 個概念 / "
                    f"{stats['n_edges']} 條依賴（來自 {stats['n_sections']} 段）"
                )
            )
            if doc.outline:
                self.stdout.write("  大綱：")
                for item in doc.outline:
                    self.stdout.write(f"    - {item}")
            self.stdout.write("  概念（依難度）：")
            for c in doc.concepts.order_by("difficulty", "order"):
                prereqs = [e.from_concept.name for e in c.edges_in.all()]
                dep = f"  ← 先備：{', '.join(prereqs)}" if prereqs else ""
                self.stdout.write(f"    [{c.difficulty}] {c.name}{dep}")
