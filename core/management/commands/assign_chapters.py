"""把一門課的各檔案貼到「章節」：Stevenson 各章投影片為該章主檔，
補充論文/PDF 歸到對應章，課本/筆記不綁章（跨章），指定章節可排除（如 Ch15 不考）。

用法：python manage.py assign_chapters 生管教材
"""

import re

from django.core.management.base import BaseCommand, CommandError

from core.models import Document

# Stevenson 章節標準標題（中文簡稱）
TITLES = {
    "Ch1": "作業管理導論", "Ch2": "競爭力、策略與生產力", "Ch3": "需求預測",
    "Ch4": "產品與服務設計", "S4": "可靠度", "Ch5": "策略性產能規劃",
    "S5": "決策理論", "Ch6": "流程選擇與設施佈置", "Ch7": "工作設計與衡量",
    "Ch8": "選址規劃", "Ch11": "總體規劃與主排程", "Ch12": "存貨管理",
    "Ch13": "MRP 與 ERP", "Ch14": "JIT 與精實生產", "Ch15": "供應鏈管理",
    "Ch16": "排程", "Ch17": "專案管理",
}
EXCLUDE = {"Ch15"}  # 不考的章節 → 不納入課程主線

# 補充檔（非 Stevenson 主投影片）關鍵字 → 所屬章
SUPPLEMENTS = [
    ("ijpr", "Ch6"), ("fdp", "Ch6"), ("morefacilitylayout", "Ch6"),
    ("chapter07", "Ch7"),
    ("more scheduling", "Ch16"), ("chap016-more", "Ch16"),
    ("more project", "Ch17"), ("chap_17", "Ch17"),
]
STEVENSON = re.compile(r"chap0*(\d+)(s?)", re.I)
GENERIC_CH = re.compile(r"ch(\d+)", re.I)  # ch18.pdf, 113-2_Ch10--xxx.pdf …


def _order(label: str) -> float:
    n = int(re.sub(r"\D", "", label) or 0)
    return n + 0.5 if label.startswith("S") else float(n)


class Command(BaseCommand):
    help = "依檔名把課程各檔貼到章節。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程（資料夾名）")

    def handle(self, *args, **opts):
        docs = Document.objects.filter(course=opts["course"])
        if not docs:
            raise CommandError("找不到該課程的教材。")

        for d in docs:
            name = d.name.lower()
            label, is_main = "", False
            if "stevenson" in name:
                m = STEVENSON.search(name)
                if m:
                    num, s = m.group(1), m.group(2)
                    label = f"S{int(num)}" if s else f"Ch{int(num)}"
                    is_main = label not in EXCLUDE
            else:
                for kw, ch in SUPPLEMENTS:
                    if kw in name:
                        label = ch
                        break
                # 通用 ch<N> 命名（非 Stevenson 課程，如 ch18.pdf）
                if not label:
                    m = GENERIC_CH.search(name)
                    if m:
                        label = f"Ch{int(m.group(1))}"
                        is_main = True
            d.chapter_label = label
            d.is_chapter = is_main
            d.chapter_title = TITLES.get(label, "")
            d.chapter_order = _order(label) if label else None
            d.save(update_fields=["chapter_label", "is_chapter", "chapter_title", "chapter_order"])

        self.stdout.write("=== 章節主檔（課程主線，依序）===")
        for d in docs.filter(is_chapter=True).order_by("chapter_order"):
            supps = docs.filter(chapter_label=d.chapter_label, is_chapter=False).count()
            self.stdout.write(f"  {d.chapter_label} {d.chapter_title}：{d.name}"
                              + (f"（+{supps} 補充）" if supps else ""))
        spanning = docs.filter(chapter_label="").values_list("name", flat=True)
        self.stdout.write(f"跨章教材（課本/筆記等）：{', '.join(spanning)}")
        excluded = docs.filter(chapter_label__in=EXCLUDE)
        if excluded:
            self.stdout.write(f"排除（不考）：{', '.join(excluded.values_list('name', flat=True))}")
