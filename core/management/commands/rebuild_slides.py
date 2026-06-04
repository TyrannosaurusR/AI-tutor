"""重生深度投影片（Concept.deep_slide）。用於改了投影片生成規則後刷新既有。

用法：
  python manage.py rebuild_slides                     # 重生「已有 deep_slide」的概念
  python manage.py rebuild_slides 生管教材 --all       # 該課程所有概念都生
  python manage.py rebuild_slides 生管教材 --chapter Ch4   # 只跑該章
  python manage.py rebuild_slides 23                  # 指定教材 id

checkpoint：完成的概念已寫回 deep_slide；中斷重跑同指令會自動跳過（搭配 --all 才會覆蓋既有）。
"""

from django.core.management.base import BaseCommand

from core.agents.slides import build_slide
from core.models import Concept


class Command(BaseCommand):
    help = "重新生成深度投影片（既有 deep_slide 或指定範圍）。"

    def add_arguments(self, parser):
        parser.add_argument("target", nargs="?", default=None,
                            help="課程名 或 教材 id；省略=只重生既有")
        parser.add_argument("--all", action="store_true",
                            help="連沒有 deep_slide 的概念也生（預設只重生既有）")
        parser.add_argument("--chapter", default=None,
                            help="只跑該 chapter_label（例如 Ch4）")
        parser.add_argument("--model", default=None)

    def handle(self, *args, **opts):
        qs = Concept.objects.all()
        t = opts["target"]
        if t:
            qs = qs.filter(document_id=int(t)) if t.isdigit() else qs.filter(document__course=t)
        if opts["chapter"]:
            qs = qs.filter(document__chapter_label=opts["chapter"])
        if not opts["all"]:
            qs = qs.exclude(deep_slide=None)

        concepts = list(qs.order_by("document_id", "order", "id"))
        self.stdout.write(f"要重生 {len(concepts)} 張深度投影片…")
        for i, c in enumerate(concepts, 1):
            slide = build_slide(c, model=opts["model"])
            c.deep_slide = slide
            c.save(update_fields=["deep_slide"])
            n_imgs = len(slide.get("images", []))
            n_terms = len(slide.get("key_terms", []))
            self.stdout.write(
                f"  [{i}/{len(concepts)}] {c.name[:30]}：{n_terms} 術語 / {n_imgs} 圖"
            )
        self.stdout.write(self.style.SUCCESS("完成。"))
