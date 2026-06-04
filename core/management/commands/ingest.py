"""攝取教材指令。

教材依「課程」分資料夾擺放：data/<課程名>/<檔案>（支援 pdf/pptx/txt/md）。
用法：
  python manage.py ingest                 # 攝取 data/ 下所有課程資料夾
  python manage.py ingest data/生產管理     # 只攝取某課程
  python manage.py ingest path/to/a.pptx   # 攝取單一檔案
  python manage.py ingest --section-tokens 8000   # 調整每段目標 token
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.ingestion import (
    SUPPORTED_SUFFIXES,
    TARGET_SECTION_TOKENS,
    ingest_dir,
    ingest_file,
)


class Command(BaseCommand):
    help = "把本地教材（PDF/TXT/MD）依結構切段並存進資料庫。"

    def add_arguments(self, parser):
        parser.add_argument(
            "target",
            nargs="?",
            default=None,
            help="檔案或資料夾路徑；省略則用 data/materials/。",
        )
        parser.add_argument(
            "--section-tokens",
            type=int,
            default=TARGET_SECTION_TOKENS,
            help=f"每段目標 token 數（預設 {TARGET_SECTION_TOKENS}）。",
        )

    def handle(self, *args, **opts):
        if opts["target"]:
            target = Path(opts["target"])
        else:
            target = Path(settings.BASE_DIR) / "data"

        if not target.exists():
            raise CommandError(f"路徑不存在：{target}")

        tokens = opts["section_tokens"]
        if target.is_file():
            docs = [ingest_file(target, tokens)]
        else:
            docs = ingest_dir(target, tokens)

        if not docs:
            self.stdout.write(
                self.style.WARNING(
                    f"在 {target} 找不到可攝取的檔案"
                    f"（支援：{', '.join(sorted(SUPPORTED_SUFFIXES))}）。"
                )
            )
            return

        for doc in docs:
            warn = "　⚠️疑似掃描檔，文字可能失真" if doc.is_scanned else ""
            self.stdout.write(
                self.style.SUCCESS(
                    f"[OK] [{doc.course}] {doc.name}：{doc.n_pages} 頁 / "
                    f"{doc.char_count} 字 / {doc.sections.count()} 段{warn}"
                )
            )
        self.stdout.write(self.style.SUCCESS(f"完成，共 {len(docs)} 份。"))
