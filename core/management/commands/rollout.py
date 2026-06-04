"""可續跑的逐章重生編排：深度投影片（雙語＋vision 圖）＋題庫，一個概念一個概念做。

專為「Claude 訂閱配額視窗」設計——配額用盡(429)時乾淨停在概念邊界，已完成的都已逐筆存檔；
視窗重置後**重跑同一個指令即自動接續**（已完成的概念會跳過，不重做）。

完成判定（跳過條件）：投影片含雙語標記「中文導讀」**且**有題庫。
- 投影片舊（無標記）→ 重生投影片（含 vision 挑圖、課本加深）再建題庫。
- 投影片新但題庫空（上次視窗在中途被切）→ 只補題庫。
- `--redo-quiz`：即使已完成也重建題庫。

用法：
  python manage.py rollout 生管教材                 # 全部考試章節（is_chapter；自動排除非章節如 Ch15）
  python manage.py rollout 生管教材 --chapter Ch6   # 只跑某章
  python manage.py rollout 生管教材 --model opus
"""

from django.core.management.base import BaseCommand, CommandError

from core import config
from core.agents.claude_client import ClaudeCallError
from core.agents.quiz import build_bank
from core.agents.slides import build_slide
from core.models import Concept

MARKER = "中文導讀"  # 新管線雙語投影片必含；用來區分「已重生」vs「舊投影片」


class Command(BaseCommand):
    help = "可續跑：逐概念重生雙語深度投影片＋題庫（配額用盡可重跑接續）。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程名（資料夾名）")
        parser.add_argument("--chapter", default=None, help="只跑該 chapter_label（如 Ch6）")
        parser.add_argument("--model", default="opus", help="投影片/題庫模型")
        parser.add_argument("--k", type=int, default=config.QUIZ_BANK_SIZE, help="每概念題數")
        parser.add_argument("--redo-quiz", action="store_true", help="投影片已新也重建題庫")

    def _is_done(self, c: Concept) -> bool:
        md = (c.deep_slide or {}).get("content_md", "") if c.deep_slide else ""
        return bool(c.deep_slide) and MARKER in md and bool(c.quiz_bank)

    def handle(self, *args, **opts):
        qs = Concept.objects.filter(
            document__course=opts["course"], document__is_chapter=True
        )
        if opts["chapter"]:
            qs = qs.filter(document__chapter_label=opts["chapter"])
        concepts = list(
            qs.order_by("document__chapter_order", "document_id", "order", "id")
        )
        if not concepts:
            raise CommandError("找不到概念（確認課程名、且 is_chapter 章節已分析）。")

        pending = [c for c in concepts if opts["redo_quiz"] or not self._is_done(c)]
        already = len(concepts) - len(pending)
        self.stdout.write(
            f"概念總數 {len(concepts)}；已完成跳過 {already}；本次要處理 {len(pending)}。"
        )

        built = 0
        for i, c in enumerate(pending, 1):
            label = f"[{i}/{len(pending)}] {c.document.chapter_label or '-'} · {c.name[:26]}"
            md = (c.deep_slide or {}).get("content_md", "") if c.deep_slide else ""
            slide_new = bool(c.deep_slide) and MARKER in md
            try:
                if not slide_new:
                    slide = build_slide(c, model=opts["model"])  # 含 lazy caption + vision 挑圖 + 課本加深
                    c.deep_slide = slide
                    c.save(update_fields=["deep_slide"])
                bank = build_bank(c, k=opts["k"], model=opts["model"])  # build_bank 自行存 quiz_bank
                built += 1
                tag = "slide(kept)" if slide_new else "slide✓"
                self.stdout.write(f"  {label}: {tag} / quiz {len(bank)}")
            except ClaudeCallError as e:
                self.stderr.write(self.style.ERROR(f"  {label}: 失敗 — {str(e)[:140]}"))
                self.stderr.write(self.style.WARNING(
                    "  → 多半是訂閱配額用盡(429)。已完成的都已存檔；"
                    "配額重置後重跑同一指令即自動接續（會跳過已完成的概念）。"
                ))
                break
            except Exception as e:  # noqa: BLE001 — 單一概念其他錯誤：跳過續跑，不整批中斷
                self.stderr.write(self.style.ERROR(f"  {label}: 略過（{type(e).__name__}: {str(e)[:100]}）"))
                continue

        self.stdout.write(self.style.SUCCESS(
            f"本次完成 {built} 個概念；尚餘約 {len(pending) - built} 個未處理（重跑可接續）。"
        ))
