"""考試紙本總整理匯出 —— Part1：章節學習內容（從 DB 深度投影片直出，零 LLM）。

Part2（習題＋詳解）由後續步驟產生成 data/<課程>/_exercises_part.md；本指令若偵測到該檔，
會自動接在 Part1 後面，組成完整的單一 MD。

圖片：content_md 內的 /media/ 連結改成 MEDIA_ROOT 絕對路徑，方便把 MD 轉 PDF 列印時嵌圖。

用法：
  python manage.py export_handout 生管教材                 # 全考試章節（is_chapter，排除 Ch15）
  python manage.py export_handout 生管教材 --chapter Ch1   # 單章（驗證格式）
  python manage.py export_handout 生管教材 --out <path>
"""

import hashlib
import re
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core.models import Document

EXCLUDE_LABELS = {"Ch15"}  # 不考章節


def _demote(md: str, by: int = 1) -> str:
    """把 content_md 內的 Markdown 標題降 `by` 級，避免與文件章/概念層級衝突。"""
    out = []
    for ln in md.splitlines():
        m = re.match(r"^(#{1,6})(\s)", ln)
        if m:
            n = min(6, len(m.group(1)) + by)
            ln = "#" * n + ln[len(m.group(1)):]
        out.append(ln)
    return "\n".join(out)


def _abs_media(md: str) -> str:
    """/media/<rel> → <MEDIA_ROOT>/<rel>（絕對路徑）。最後 _localize_images 會再轉成相對 ASCII。"""
    root = str(Path(settings.MEDIA_ROOT)).replace("\\", "/")
    return md.replace("](/media/", f"]({root}/")


def _localize_images(text: str, out_dir: Path, width: str = "50%", ex_width: str = "90%") -> str:
    """把 MD 內所有圖片連結（/media/.. 或絕對路徑，可能含空白/中文）複製到
    out_dir/handout_assets/，並改成「ASCII 相對路徑的 HTML <img>，含寬度上限」——
    避免路徑空白載不到圖，同時控制顯示尺寸（縮小）。Typora／MPE 等轉 PDF 工具都吃。"""
    assets = out_dir / "handout_assets"
    assets.mkdir(parents=True, exist_ok=True)
    media_root = Path(settings.MEDIA_ROOT)

    def resolve(url: str):
        u = url.strip().strip("<>").strip()
        if u.startswith(("http://", "https://")):
            return None
        if u.startswith("/media/"):
            return media_root / u[len("/media/"):]
        return Path(u)

    def repl(m):
        alt, url = m.group(1), m.group(2)
        f = resolve(url)
        if not f or not f.exists():
            return m.group(0)
        name = f"img_{hashlib.md5(str(f).encode()).hexdigest()[:12]}{f.suffix or '.png'}"
        dest = assets / name
        if not dest.exists():
            try:
                shutil.copy2(f, dest)
            except Exception:
                return m.group(0)
        a = alt.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
        w = ex_width if "練習題" in str(f) else width  # 第二部習題截圖放大、綜覽圖維持小
        return (f'<img src="handout_assets/{name}" alt="{a}" '
                f'style="max-width:{w};height:auto;display:block;margin:8px auto">')

    return re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", repl, text)


class Command(BaseCommand):
    help = "匯出考試紙本總整理 MD（Part1 學習內容；偵測到 _exercises_part.md 會併入 Part2）。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程名（資料夾名）")
        parser.add_argument("--chapter", default=None, help="只匯出該章（驗證格式用）")
        parser.add_argument("--out", default=None, help="輸出路徑（預設 data/<課程>/考試總整理.md）")
        parser.add_argument("--img-width", default="50%", help="綜覽圖顯示寬度上限，例如 50%% 或 400px")
        parser.add_argument("--ex-img-width", default="90%", help="第二部習題截圖寬度上限，例如 90%%")

    def handle(self, *args, **opts):
        course = opts["course"]
        docs = list(
            Document.objects.filter(course=course, is_chapter=True).order_by("chapter_order", "id")
        )
        if opts["chapter"]:
            docs = [d for d in docs if d.chapter_label == opts["chapter"]]
        docs = [d for d in docs if d.chapter_label not in EXCLUDE_LABELS]

        parts = [
            f"# {course}　考試總整理\n",
            "> 第一部：章節學習內容（深度投影片）。第二部：習題與詳解。\n",
        ]
        n_concept = n_missing = 0
        for d in docs:
            parts.append(f"\n# {d.chapter_label}　{d.chapter_title or d.name}\n")
            # 優先用整章綜覽（一張涵蓋全章）；沒有才退回逐概念。
            if d.chapter_overview:
                s = d.chapter_overview
                if s.get("content_md"):
                    parts.append(_abs_media(_demote(s["content_md"], 1)) + "\n")
                kt = s.get("key_terms") or []
                if kt:
                    parts.append("\n**Key terms**\n")
                    parts += [f"- **{t.get('term', '')}** — {t.get('definition', '')}" for t in kt]
                kp = s.get("key_points") or []
                if kp:
                    parts.append("\n**Must-know**\n")
                    parts += [f"- {p}" for p in kp]
                n_concept += 1
                continue
            for c in d.concepts.all().order_by("order", "id"):
                s = c.deep_slide or {}
                parts.append(f"\n## {c.name}\n")
                if s.get("title_en") and s["title_en"] != (s.get("title") or c.name):
                    parts.append(f"*{s['title_en']}*\n")
                cites = s.get("page_citations") or []
                if cites:
                    cs = "；".join(
                        f"{ci.get('doc', '')} pp.{','.join(map(str, ci.get('pages', [])))}"
                        for ci in cites
                    )
                    parts.append(f"<sub>📄 {cs}</sub>\n")
                body = s.get("content_md")
                if not body:
                    n_missing += 1
                    parts.append("（⚠ 尚未生成深度投影片）\n")
                else:
                    parts.append(_abs_media(_demote(body, 1)) + "\n")
                kt = s.get("key_terms") or []
                if kt:
                    parts.append("\n**Key terms**\n")
                    parts += [f"- **{t.get('term', '')}** — {t.get('definition', '')}" for t in kt]
                kp = s.get("key_points") or []
                if kp:
                    parts.append("\n**Must-know**\n")
                    parts += [f"- {p}" for p in kp]
                parts.append("")
                n_concept += 1

        ex_part = Path(settings.BASE_DIR) / "data" / course / "_exercises_part.md"
        if ex_part.exists():
            parts.append("\n\n" + ex_part.read_text(encoding="utf-8"))
            parts.append("")
        else:
            parts.append("\n\n# 第二部：習題與詳解\n\n（_exercises_part.md 尚未產生；擷題＋生成詳解後會併入。）\n")

        out = Path(opts["out"]) if opts["out"] else (
            Path(settings.BASE_DIR) / "data" / course / "考試總整理.md"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        text = _localize_images("\n".join(parts), out.parent, opts["img_width"], opts["ex_img_width"])
        out.write_text(text, encoding="utf-8")
        kb = out.stat().st_size // 1024
        msg = f"已輸出 {out}（{len(docs)} 章 / {n_concept} 概念 / {kb} KB"
        if n_missing:
            msg += f"；⚠ {n_missing} 概念尚無投影片"
        self.stdout.write(self.style.SUCCESS(msg + "）"))
