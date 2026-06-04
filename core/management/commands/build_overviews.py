"""為每章生成一張「綜覽深度投影片」（涵蓋全章所有概念）存進 Document.chapter_overview。

這是章節閱讀＋紙本的主體（Ch1/Ch5 那種「一張涵蓋全章、公式完整」的樣子，但對每章刻意生成）。
逐概念 deep_slide / quiz_bank 保留作測驗。具檢查點：已有 chapter_overview 的章跳過（--force 重生）。

用法：
  python manage.py build_overviews 生管教材 --model opus            # 全考試章節（is_chapter，排除 Ch15）
  python manage.py build_overviews 生管教材 --chapter Ch4 --model opus
  python manage.py build_overviews 生管教材 --force --model opus     # 連已有的也重生
"""

from django.core.management.base import BaseCommand, CommandError

from core.agents.claude_client import ClaudeCallError
from core.agents.slides import build_chapter_overview
from core.models import Document

EXCLUDE_LABELS = {"Ch15"}


class Command(BaseCommand):
    help = "為每章生成綜覽深度投影片（Document.chapter_overview）。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程名")
        parser.add_argument("--chapter", default=None, help="只跑該 chapter_label")
        parser.add_argument("--model", default="opus")
        parser.add_argument("--force", action="store_true", help="已有 chapter_overview 也重生")

    def handle(self, *args, **opts):
        qs = Document.objects.filter(course=opts["course"], is_chapter=True)
        if opts["chapter"]:
            qs = qs.filter(chapter_label=opts["chapter"])
        docs = [d for d in qs.order_by("chapter_order", "id") if d.chapter_label not in EXCLUDE_LABELS]
        if not docs:
            raise CommandError("找不到章節（確認課程名、is_chapter）。")
        todo = docs if opts["force"] else [d for d in docs if not d.chapter_overview]
        self.stdout.write(f"要生成綜覽：{len(todo)}/{len(docs)} 章…")

        for i, d in enumerate(todo, 1):
            label = f"[{i}/{len(todo)}] {d.chapter_label} {d.chapter_title or d.name}"
            try:
                ov = build_chapter_overview(d, model=opts["model"])
                d.chapter_overview = ov
                d.save(update_fields=["chapter_overview"])
                md = ov.get("content_md", "")
                import re as _re
                n_fig = len(_re.findall(r"!\[[^\]]*\]\(/media/", md))
                self.stdout.write(f"  {label}：{len(md)} 字 / {len(ov.get('key_terms', []))} terms / {n_fig} 圖")
            except ClaudeCallError as e:
                self.stderr.write(self.style.ERROR(f"  {label}：失敗 {str(e)[:120]}"))
                self.stderr.write("  → 配額或瞬斷；已完成的已存檔，重跑可續（跳過已生成的）。")
                break
        self.stdout.write(self.style.SUCCESS("完成本次。"))
