"""用 vision 篩選並描述教材抽出的圖片（寫回 Section.extracted_images）。

解決「投影片內嵌圖挑到裝飾色塊」：先確定性初篩（純色/banner/重複樣板），再讓
claude「看圖」判 is_figure＋產生 caption/topic。結果快取在 extracted_images，
之後 build_slide 只從「真圖」清單挑、不再盲挑檔名。idempotent，可重跑。

用法：
  python manage.py caption_figures 生管教材 --chapter Ch4
  python manage.py caption_figures 生管教材            # 整個課程
  python manage.py caption_figures 9                   # 指定教材 id
  python manage.py caption_figures 生管教材 --chapter Ch4 --recheck   # 重跑（清掉舊 vision_checked）
"""

from django.core.management.base import BaseCommand

from core.agents.figures import ensure_document_figures_captioned
from core.models import Document


class Command(BaseCommand):
    help = "Vision 篩選/描述教材圖片，快取進 Section.extracted_images。"

    def add_arguments(self, parser):
        parser.add_argument("target", help="課程名 或 教材 id")
        parser.add_argument("--chapter", default=None, help="只跑該 chapter_label（如 Ch4）")
        parser.add_argument("--model", default="sonnet", help="vision 模型（預設 sonnet）")
        parser.add_argument("--recheck", action="store_true",
                            help="清掉既有 vision_checked 重跑（改了規則時用）")

    def handle(self, *args, **opts):
        t = opts["target"]
        qs = Document.objects.filter(id=int(t)) if t.isdigit() else Document.objects.filter(course=t)
        if opts["chapter"]:
            qs = qs.filter(chapter_label=opts["chapter"])
        docs = list(qs.order_by("chapter_order", "id"))
        self.stdout.write(f"要處理 {len(docs)} 份教材的圖片…")

        for d in docs:
            if opts["recheck"]:
                for s in d.sections.all():
                    imgs = s.extracted_images or []
                    for img in imgs:
                        for k in ("vision_checked", "decorative", "is_figure", "vision_alt", "topic"):
                            img.pop(k, None)
                    if imgs:
                        s.save(update_fields=["extracted_images"])
            stats = ensure_document_figures_captioned(d, model=opts["model"])
            self.stdout.write(
                f"  [{d.chapter_label or '-'}] {d.name[:40]}："
                f"checked {stats['checked']} / figures {stats['figures']} / decorative {stats['decorative']}"
            )
        self.stdout.write(self.style.SUCCESS("完成。"))
