"""對『掃描 PDF』逐頁用 claude vision OCR 成乾淨 Markdown，建成一份 Document（可當章節補充/參考）。

為什麼用 vision 而非 Tesseract/RapidOCR：本專案教材多含公式與表格（如 Factory Physics 的
r_b、T_0、W_0、Little's Law），傳統 OCR 會把數學/表格辨成亂碼；claude vision 能直接轉成
LaTeX 公式與 Markdown 表格，品質高很多，且沿用訂閱、零額外安裝。

用法：
  python manage.py ocr_pdf "data/生管教材/Factory_Physics_Ch7_book.pdf" --course 生管教材 --chapter FP7 --model opus
具檢查點：已 OCR 過的頁（doc.outline 記錄）重跑會跳過。
"""

from pathlib import Path

import fitz
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import config
from core.agents.claude_client import ClaudeCallError, run_claude
from core.models import Document, Section

OCR_SYSTEM = """You transcribe ONE scanned page of an Operations Management textbook into clean Markdown.
Rules:
- Transcribe ALL body text FAITHFULLY. Do not summarize, do not add commentary.
- Formulas in LaTeX: inline $...$, display $$...$$. Keep the book's notation (e.g. r_b, T_0, W_0, t_b, CT, TH, WIP).
- Tables as Markdown tables. Headings/sections with ## / ###. Preserve bullet/numbered structure.
- Skip running headers/footers and page numbers.
- For a figure/graph/diagram, insert one line: [Figure: <one-line description of what it shows>].
- Output ONLY the transcribed page content."""


class Command(BaseCommand):
    help = "掃描 PDF → claude vision 逐頁 OCR → 一份 Document（Markdown）。"

    def add_arguments(self, parser):
        parser.add_argument("pdf", help="PDF 路徑")
        parser.add_argument("--course", required=True)
        parser.add_argument("--chapter", default="", help="chapter_label（當某章補充就填該章，如 FP7）")
        parser.add_argument("--name", default=None)
        parser.add_argument("--model", default="opus")
        parser.add_argument("--zoom", type=float, default=2.6, help="渲染倍率（越高越清楚但越慢）")

    def handle(self, *args, **opts):
        pdf = Path(opts["pdf"])
        if not pdf.exists():
            raise CommandError(f"找不到 {pdf}")
        name = opts["name"] or (pdf.stem + "_OCR")
        src = str(pdf.resolve()) + "#ocr"
        doc, _ = Document.objects.get_or_create(
            source_path=src,
            defaults=dict(name=name, course=opts["course"], chapter_label=opts["chapter"], is_chapter=False),
        )
        tmp = Path(settings.MEDIA_ROOT) / "_ocr_tmp" / pdf.stem
        tmp.mkdir(parents=True, exist_ok=True)
        fd = fitz.open(str(pdf))
        n = fd.page_count

        # 檢查點：已 OCR 的頁存在 Section（page_start）；重跑跳過。
        store = {}
        for s in doc.sections.all():
            if s.page_start:
                store[s.page_start] = s.text
        self.stdout.write(f"OCR {pdf.name}：{n} 頁（已完成跳過 {len(store)}）…")

        consec = 0  # 連續失敗計數：單頁瞬斷就跳過續跑，連續多次才停（多半是配額）
        for i in range(n):
            pno = i + 1
            if pno in store:
                continue
            img = tmp / f"p{pno:03d}.png"
            fd.load_page(i).get_pixmap(matrix=fitz.Matrix(opts["zoom"], opts["zoom"])).save(str(img))
            try:
                res = run_claude(
                    f"Transcribe the page image at this absolute path using your Read tool: {img.resolve()}",
                    system_prompt=OCR_SYSTEM, add_dir=str(settings.MEDIA_ROOT),
                    model=opts["model"], timeout=300,
                )
                txt = (res.text or "").strip()
                consec = 0
            except ClaudeCallError as e:
                consec += 1
                self.stderr.write(self.style.ERROR(f"  p{pno}: 失敗（連續 {consec}）{str(e)[:70]}"))
                if consec >= 4:
                    self.stderr.write(self.style.WARNING("連續多次失敗（疑配額），停止；重跑可續未完成頁。"))
                    break
                continue  # 跳過這頁，繼續下一頁；重跑會補
            Section.objects.update_or_create(
                document=doc, order=pno - 1,
                defaults=dict(title=f"{name} p{pno}", text=txt, char_count=len(txt),
                              token_estimate=len(txt) // 4, page_start=pno, page_end=pno),
            )
            store[pno] = txt
            self.stdout.write(f"  p{pno}/{n}: {len(txt)} 字")
        fd.close()

        full = "\n\n".join(store[k] for k in sorted(store))
        doc.raw_text = full
        doc.char_count = len(full)
        doc.n_pages = n
        doc.name = name
        doc.course = opts["course"]
        doc.chapter_label = opts["chapter"]
        doc.outline = sorted(store)
        doc.save()
        self.stdout.write(self.style.SUCCESS(
            f"完成：doc {doc.id} / {len(store)}/{n} 頁 / {len(full)} 字 / chapter={opts['chapter']}"
        ))
