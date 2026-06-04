"""逐章分析整門課：每章把「主投影片 + 該章補充檔」的段落一起分析成概念，再規劃成課。
概念掛在章節主檔上、取材橫跨該章所有檔案（= 每章整合所有相關檔案）。

用法：python manage.py analyze_chapters 生管教材
具檢查點（Section.analysis_json），中斷可重跑續做。
"""

from django.core.management.base import BaseCommand, CommandError

from core.agents.analyzer import run_analyzer
from core.agents.planner import run_planner
from core.models import Document, Section


class Command(BaseCommand):
    help = "逐章整合分析+規劃一門課（章節制）。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程（資料夾名）")
        parser.add_argument("--model", default=None)
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--chapter", default=None,
                            help="只跑該 chapter_label（例如 Ch4）；省略 = 整門課")

    def handle(self, *args, **opts):
        course = opts["course"]
        chapter_qs = Document.objects.filter(course=course, is_chapter=True)
        if opts["chapter"]:
            chapter_qs = chapter_qs.filter(chapter_label=opts["chapter"])
        chapters = list(chapter_qs.order_by("chapter_order"))
        if not chapters:
            raise CommandError("這門課還沒指派章節，先跑 `assign_chapters`。")

        for ch in chapters:
            secs = list(
                Section.objects.filter(
                    document__course=course, document__chapter_label=ch.chapter_label
                ).order_by("document", "order")
            )
            n_docs = len({s.document_id for s in secs})
            self.stdout.write(
                f"\n=== {ch.chapter_label} {ch.chapter_title}（{n_docs} 檔 / {len(secs)} 段）==="
            )

            def progress(idx, total, sec, cached):
                tag = "（快取）" if cached else ""
                self.stdout.write(f"  map 段 {idx}/{total} {tag}")

            astats = run_analyzer(
                ch, model=opts["model"], force=opts["force"],
                progress=progress, sections=secs,
            )
            pstats = run_planner(ch, model=opts["model"])
            self.stdout.write(self.style.SUCCESS(
                f"  → {astats['n_concepts']} 概念 / {astats['n_edges']} 依賴 / {pstats['n_lessons']} 課"
            ))

        self.stdout.write(self.style.SUCCESS(f"\n完成：{len(chapters)} 章。"))
