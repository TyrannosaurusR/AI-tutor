"""教材攝取：本地檔案 → 結構感知切段 + 圖片抽取 → 存進 SQLite。

針對大教材（數百頁）設計：
- PDF 用 pymupdf4llm.to_markdown 逐頁取 Markdown，保留標題/條列/粗體結構（取代扁平 page.get_text）。
- 優先用 PDF 目錄（TOC）照章節切，沒目錄就按 token 預算切。
- 每段控制在 token 預算內，map-reduce 分析較不失真。
- 偵測疑似掃描檔（抽不到文字）並標記。
- 同時抽取嵌入式圖；頁面無嵌入圖且文字 < 400 字時整頁渲染成 PNG 備援（向量繪製的圖才不漏）。
  圖檔路徑相對 MEDIA_ROOT；Section.extracted_images 保留 meta，供 deep_slide 生成時挑圖。
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
from pathlib import Path

import fitz  # pymupdf
import pymupdf4llm
from django.conf import settings
from docx import Document as DocxDocument
from PIL import Image
from pptx import Presentation

from core import config

from .models import Document, Section

SUPPORTED_SUFFIXES = {".pdf", ".txt", ".md", ".pptx", ".docx"}

DATA_ROOT = Path(settings.BASE_DIR) / "data"


def course_for(path: Path) -> str:
    """課程 = data/ 底下的第一層資料夾名稱；直接放在 data/ 根目錄則為「未分類」。"""
    try:
        rel = path.resolve().relative_to(DATA_ROOT.resolve())
    except ValueError:
        return ""
    return rel.parts[0] if len(rel.parts) > 1 else "未分類"

# 每段目標 token 數。越大→分析呼叫越少但越接近失真臨界；越小→更精準但更多次呼叫。
# 數值集中在 core/config.py 方便調整。
TARGET_SECTION_TOKENS = config.SECTION_TARGET_TOKENS
MAX_SECTION_TOKENS = config.SECTION_MAX_TOKENS

# 圖片抽取設定
MIN_IMAGE_PX = 80                  # 嵌入式圖小於此邊長視為 icon，跳過
PAGERENDER_TEXT_THRESHOLD = 400    # 頁文字 < 此值且無嵌入圖 → 整頁渲染備援
PAGERENDER_ZOOM = 2.0              # 整頁渲染倍率（2x ≈ 144 DPI）
# 裝飾元素濾網（PowerPoint 講義常見「空白按鈕」「黑色長條」「重複 logo」等）
SOLID_COLOR_UNIQ_MAX = 4           # 縮圖 32×32 後不同色數 ≤ 此值 → 視為單色塊
BANNER_AR_MAX = 6.0                # 寬/高比 > 此值 → 視為長條 banner（分隔條等）
TEMPLATE_DUP_PAGES = 3             # 同一張圖（hash 相等）出現 ≥ 此頁數 → 視為 slide 樣板元素


def estimate_tokens(text: str) -> int:
    """粗估 token：CJK 字約 1.5 token，其餘約 4 字元 1 token。"""
    cjk = sum(1 for c in text if ord(c) > 0x2E80)
    return int(cjk * 1.5 + (len(text) - cjk) / 4)


def _sanitize(name: str) -> str:
    """檔系統安全名：保留 Unicode word chars（含 CJK）+ 連字號；其餘變底線。"""
    s = re.sub(r"[^\w\-]+", "_", name, flags=re.UNICODE)
    return s.strip("_") or "untitled"


def _media_base_for(path: Path) -> Path:
    """`<MEDIA_ROOT>/<sanitized_course>/<sanitized_stem>/` — 圖片落地根目錄。"""
    course = _sanitize(course_for(path) or "未分類")
    stem = _sanitize(path.stem)
    return Path(settings.MEDIA_ROOT) / course / stem


# ---------- 抽取 ----------

def _extract_pptx(path: Path) -> list[tuple[int, str, int]]:
    """逐張投影片抽文字（含表格與講者備忘稿）。回傳 [(投影片號, 文字, 0)]。"""
    prs = Presentation(str(path))
    slides: list[tuple[int, str, int]] = []
    for i, slide in enumerate(prs.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text.strip())
            elif shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells]
                    if any(cells):
                        parts.append(" | ".join(cells))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"（講者備忘稿）{notes}")
        slides.append((i, "\n".join(parts), 0))
    return slides


def _extract_docx(path: Path) -> str:
    """抽 .docx 的段落與表格文字。"""
    doc = DocxDocument(str(path))
    parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _is_solid_color(img_bytes: bytes) -> bool:
    """單色塊（含 1–4 色階）視為裝飾色塊，回傳 True 應跳過。"""
    try:
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        img.thumbnail((32, 32))
        return len(set(img.getdata())) <= SOLID_COLOR_UNIQ_MAX
    except Exception:
        return False


def _gather_pdf_images(fdoc) -> list[dict]:
    """逐頁掃描嵌入式圖,過完最小尺寸+ banner AR 兩道初篩,回傳候選 list。

    每項：{page, idx, w, h, ext, bytes, hash}。第二輪會再加 hash 重複數判斷。
    """
    out: list[dict] = []
    for i in range(1, fdoc.page_count + 1):
        page = fdoc.load_page(i - 1)
        for idx, info in enumerate(page.get_images(full=False), start=1):
            xref = info[0]
            try:
                img = fdoc.extract_image(xref)
            except Exception:
                continue
            w, h = img.get("width", 0), img.get("height", 0)
            if w < MIN_IMAGE_PX or h < MIN_IMAGE_PX:
                continue
            ar = max(w, h) / max(1, min(w, h))
            if ar > BANNER_AR_MAX:
                continue   # 長條 banner（分隔條、頁尾色條）
            data = img.get("image")
            if not data:
                continue
            if _is_solid_color(data):
                continue   # 單色塊（空白按鈕、實心 box）
            out.append({
                "page": i, "idx": idx, "w": w, "h": h,
                "ext": img.get("ext", "png"),
                "bytes": data,
                "hash": hashlib.sha256(data).hexdigest(),
            })
    return out


def _extract_pdf_images(fdoc, base_dir: Path, course_rel: Path) -> dict[int, list[dict]]:
    """兩階段：① 蒐集所有候選 + hash ② 過濾「跨頁重複出現」的樣板元素並落地。
    再對「無存活圖且文字很少」的頁加整頁渲染備援。回傳 {page_no: [meta...]}。
    """
    # 砍掉舊抽取（避免重 ingest 後遺留垃圾檔）
    if base_dir.exists():
        shutil.rmtree(base_dir, ignore_errors=True)

    candidates = _gather_pdf_images(fdoc)
    # 計算每個 hash 出現在幾個不同頁面 → ≥ TEMPLATE_DUP_PAGES 視為樣板
    pages_per_hash: dict[str, set[int]] = {}
    for c in candidates:
        pages_per_hash.setdefault(c["hash"], set()).add(c["page"])

    page_images: dict[int, list[dict]] = {}
    for c in candidates:
        if len(pages_per_hash[c["hash"]]) >= TEMPLATE_DUP_PAGES:
            continue  # slide 樣板元素（每頁都出現的 logo / 按鈕）
        fname = f"p{c['page']}_{c['idx']}.{c['ext']}"
        base_dir.mkdir(parents=True, exist_ok=True)
        (base_dir / fname).write_bytes(c["bytes"])
        rel = (course_rel / fname).as_posix()
        page_images.setdefault(c["page"], []).append({
            "filename": rel,
            "page": c["page"],
            "kind": "figure",
            "url": settings.MEDIA_URL + rel,
        })

    # 備援：對「沒有存活圖且文字很少」的頁,整頁渲染當圖
    for i in range(1, fdoc.page_count + 1):
        if i in page_images:
            continue
        page = fdoc.load_page(i - 1)
        if len(page.get_text().strip()) >= PAGERENDER_TEXT_THRESHOLD:
            continue
        base_dir.mkdir(parents=True, exist_ok=True)
        pix = page.get_pixmap(matrix=fitz.Matrix(PAGERENDER_ZOOM, PAGERENDER_ZOOM))
        fname = f"p{i}_full.png"
        pix.save(str(base_dir / fname))
        rel = (course_rel / fname).as_posix()
        page_images[i] = [{
            "filename": rel,
            "page": i,
            "kind": "pagerender",
            "url": settings.MEDIA_URL + rel,
        }]

    return page_images


def extract_page_info(
    path: Path,
) -> tuple[list[tuple[int, str, int]], int, bool, list, dict[int, list[dict]]]:
    """回傳 ([(頁碼, 文字, 圖片數)], 總頁數, 是否疑似掃描, TOC, page_images)。

    PDF 的 text 為 Markdown（pymupdf4llm 保留結構）；其他格式為純文字。
    page_images 是 {page_no: [圖片 meta...]}，PDF 才有內容、其他為空 dict。
    """
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        return [(1, text, 0)], 1, False, [], {}

    if suffix == ".docx":
        return [(1, _extract_docx(path), 0)], 1, False, [], {}

    if suffix == ".pptx":
        info = _extract_pptx(path)
        return info, len(info), False, [], {}  # 簡報無 TOC

    if suffix != ".pdf":
        raise ValueError(f"不支援的檔案類型：{path.suffix}")

    base_dir = _media_base_for(path)
    course_rel = base_dir.relative_to(Path(settings.MEDIA_ROOT))

    info: list[tuple[int, str, int]] = []
    with fitz.open(path) as fdoc:
        toc = fdoc.get_toc(simple=True)
        n_pages = fdoc.page_count
        # 先做兩階段圖片抽取（過濾單色塊/banner/重複樣板 + 整頁渲染備援）
        page_images = _extract_pdf_images(fdoc, base_dir, course_rel)
        # 再逐頁取 Markdown 文字
        for i in range(1, n_pages + 1):
            try:
                md = pymupdf4llm.to_markdown(str(path), pages=[i - 1], show_progress=False)
            except TypeError:
                md = pymupdf4llm.to_markdown(str(path), pages=[i - 1])
            md = (md or "").strip()
            n_img = sum(1 for m in page_images.get(i, []) if m["kind"] == "figure")
            info.append((i, md, n_img))

    # 掃描偵測：文字極少但有圖的頁面佔比過高
    image_only = sum(1 for _, t, n in info if len(t.strip()) < 10 and n > 0)
    is_scanned = n_pages > 0 and image_only > 0.3 * n_pages
    return info, n_pages, is_scanned, toc, page_images


# ---------- 切段 ----------

def _segment_text(pages: list[tuple[int, str]], start: int, end: int) -> str:
    return "\n\n".join(t for p, t in pages if start <= p <= end).strip()


def _images_for_range(
    page_images: dict[int, list[dict]], start: int, end: int
) -> list[dict]:
    out: list[dict] = []
    for p in range(start, end + 1):
        out.extend(page_images.get(p, []))
    return out


def _raw_segments_from_toc(
    pages: list[tuple[int, str]], toc: list, n_pages: int
) -> list[dict]:
    entries = sorted((max(1, p), title) for lvl, title, p in toc if p)
    segs: list[dict] = []
    if entries and entries[0][0] > 1:
        segs.append({"title": "前言／封面", "page_start": 1, "page_end": entries[0][0] - 1})
    for i, (pg, title) in enumerate(entries):
        end = entries[i + 1][0] - 1 if i + 1 < len(entries) else n_pages
        segs.append({"title": title, "page_start": pg, "page_end": max(pg, end)})
    for s in segs:
        s["text"] = _segment_text(pages, s["page_start"], s["page_end"])
    return [s for s in segs if s["text"]]


def _raw_segments_by_budget(
    pages: list[tuple[int, str]], n_pages: int, target: int
) -> list[dict]:
    segs: list[dict] = []
    buf: list[int] = []
    buf_tok = 0
    start: int | None = None
    for p, t in pages:
        if start is None:
            start = p
        tok = estimate_tokens(t)
        if buf and buf_tok + tok > target:
            segs.append({"title": f"頁 {start}–{p - 1}", "page_start": start, "page_end": p - 1})
            buf, buf_tok, start = [], 0, p
        buf.append(p)
        buf_tok += tok
    if buf:
        segs.append({"title": f"頁 {start}–{n_pages}", "page_start": start, "page_end": n_pages})
    for s in segs:
        s["text"] = _segment_text(pages, s["page_start"], s["page_end"])
    return [s for s in segs if s["text"]]


def _split_text_by_tokens(text: str, target: int) -> list[str]:
    """把過長段落依段落邊界再切成 ~target token 的小塊。"""
    pieces: list[str] = []
    buf: list[str] = []
    tok = 0
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        pt = estimate_tokens(para)
        if buf and tok + pt > target:
            pieces.append("\n\n".join(buf))
            buf, tok = [], 0
        buf.append(para)
        tok += pt
    if buf:
        pieces.append("\n\n".join(buf))
    return pieces


def _normalize_sections(raw: list[dict], target: int, hard_max: int) -> list[dict]:
    """① 過大段落細切 ② 相鄰小段落打包到 ~target，平衡每段大小。"""
    # ① 細切
    expanded: list[dict] = []
    for s in raw:
        if estimate_tokens(s["text"]) > hard_max:
            for j, piece in enumerate(_split_text_by_tokens(s["text"], target)):
                expanded.append({
                    "title": s["title"] if j == 0 else f"{s['title']}（續 {j + 1}）",
                    "page_start": s["page_start"],
                    "page_end": s["page_end"],
                    "text": piece,
                })
        else:
            expanded.append(s)

    # ② 打包相鄰小段
    packed: list[dict] = []
    cur: dict | None = None
    cur_tok = 0
    for s in expanded:
        st = estimate_tokens(s["text"])
        if cur and cur_tok + st > target:
            packed.append(cur)
            cur, cur_tok = None, 0
        if cur is None:
            cur = dict(s)
            cur_tok = st
        else:
            cur["text"] += "\n\n" + s["text"]
            cur["title"] = f"{cur['title']} 等"
            cur["page_end"] = s["page_end"]
            cur_tok += st
    if cur:
        packed.append(cur)
    return packed


def split_into_sections(
    path: Path, target_tokens: int = TARGET_SECTION_TOKENS
) -> tuple[list[dict], int, bool, str, dict[int, list[dict]]]:
    """回傳 (sections, n_pages, is_scanned, raw_text, page_images)。

    sections 各帶 `images` 欄（該段所跨頁面的圖片 meta 聯集）。
    """
    info, n_pages, is_scanned, toc, page_images = extract_page_info(path)
    pages = [(p, t) for p, t, _ in info]
    raw_text = "\n\n".join(t for _, t in pages).strip()

    if toc:
        raw = _raw_segments_from_toc(pages, toc, n_pages)
    else:
        raw = _raw_segments_by_budget(pages, n_pages, target_tokens)

    sections = _normalize_sections(raw, target_tokens, MAX_SECTION_TOKENS)
    for s in sections:
        s["images"] = _images_for_range(page_images, s["page_start"], s["page_end"])
    return sections, n_pages, is_scanned, raw_text, page_images


# ---------- 寫入 ----------

def ingest_file(path: Path, target_tokens: int = TARGET_SECTION_TOKENS) -> Document:
    """攝取單一檔案。以 source_path 為鍵 upsert，重新攝取會覆蓋舊段落。

    重新攝取後 Concept.sections M2M 會孤兒化（指向已刪除的舊 Section）。
    後續需跑 `analyze_chapters --force` 重建概念與 M2M。
    """
    path = path.resolve()
    sections, n_pages, is_scanned, raw_text, _ = split_into_sections(path, target_tokens)

    doc, _ = Document.objects.update_or_create(
        source_path=str(path),
        defaults={
            "name": path.name,
            "course": course_for(path),
            "raw_text": raw_text,
            "n_pages": n_pages,
            "char_count": len(raw_text),
            "is_scanned": is_scanned,
        },
    )

    doc.sections.all().delete()
    Section.objects.bulk_create([
        Section(
            document=doc,
            order=i,
            title=s["title"][:512],
            page_start=s.get("page_start"),
            page_end=s.get("page_end"),
            text=s["text"],
            char_count=len(s["text"]),
            token_estimate=estimate_tokens(s["text"]),
            extracted_images=s.get("images", []),
        )
        for i, s in enumerate(sections)
    ])
    return doc


def ingest_dir(directory: Path, target_tokens: int = TARGET_SECTION_TOKENS) -> list[Document]:
    docs = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
            docs.append(ingest_file(path, target_tokens))
    return docs
