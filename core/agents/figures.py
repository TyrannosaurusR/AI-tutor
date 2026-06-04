"""圖片品質分類 + 視覺挑圖（vision），餵給深度投影片用。

要解決的問題（2026-05-31 實測）：投影片內嵌圖會挑到「裝飾色塊／空白按鈕／分隔條」
——因為 build_slide 是「靠檔名盲挑」，而抽出的 extracted_images 白名單混了大量
PowerPoint 樣板裝飾元素（如重複 8 次的 'LO 4.10' 米色漸層按鈕、純色 banner）。

兩層防護：
1. **確定性初篩**（Python）：純色塊（dominant≥0.9）、長條 banner（AR>6）、過小 icon、
   以及跨頁重複的樣板元素（同 content-hash 出現 ≥ TEMPLATE_DUP 次）→ 直接判 decorative，
   不浪費 vision。
2. **Vision 複篩**（claude CLI 看圖，沿用 run_claude 的 add_dir + Read 工具，零 API key）：
   逐張「真的打開來看」，判 is_figure（剔除漸層按鈕這種確定性抓不到的裝飾），並產生
   忠實的 bilingual caption 與 topic 關鍵詞。

結果寫回 `Section.extracted_images` 各 entry（加 `vision_checked/decorative/is_figure/
vision_alt/topic`，JSON 欄位免 migration），idempotent；`figures_for_concept` 取用。
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import fitz
from django.conf import settings
from PIL import Image

from core import config
from core.models import Concept, Document

from .claude_client import run_claude

# 確定性初篩閾值
MIN_DIM = 90                   # 任一邊 < 此 → icon
BANNER_AR = 6.0                # 寬/高比 > 此 → 長條 banner（分隔條/頁尾色條）
DOMINANT_FRACTION_MAX = 0.90   # 單一顏色佔比 ≥ 此 → 近乎空白/純色塊
TEMPLATE_DUP = 3               # 同 content-hash 出現 ≥ 此次數 → slide 樣板裝飾
VISION_BATCH = 5               # 一次 vision 呼叫看幾張
DRAW_THRESHOLD = 12            # 一頁向量繪圖數 ≥ 此且無已擷取真圖 → 疑似向量圖頁，渲染備援


def add_diagram_renders(document: Document) -> int:
    """對「向量繪圖多但沒擷取到 raster 真圖」的頁，渲染其圖形區域成 PNG 補進 extracted_images
    （kind='pagerender'，交給 vision 複篩）。解決決策樹/預測圖/甘特圖等純向量圖沒被抽到的問題。
    idempotent：已有真圖或已渲染過的頁跳過。回傳新增張數。"""
    from core.ingestion import _media_base_for

    sections = list(document.sections.all())
    if not sections or not document.source_path:
        return 0
    figpages, rendered = set(), set()
    for s in sections:
        for i in s.extracted_images or []:
            if i.get("is_figure"):
                figpages.add(i.get("page"))
            if i.get("kind") == "pagerender":
                rendered.add(i.get("page"))

    def section_for_page(pno: int):
        for s in sections:
            if (s.page_start or 0) <= pno <= (s.page_end or 10 ** 9):
                return s
        return sections[0]

    base = _media_base_for(Path(document.source_path))
    course_rel = base.relative_to(Path(settings.MEDIA_ROOT))
    try:
        fd = fitz.open(document.source_path)
    except Exception:
        return 0
    added = 0
    try:
        for i in range(fd.page_count):
            pno = i + 1
            if pno in figpages or pno in rendered:
                continue
            page = fd.load_page(i)
            draws = page.get_drawings()
            if len(draws) < DRAW_THRESHOLD:
                continue
            pr = page.rect
            rects = [d["rect"] for d in draws if d.get("rect")
                     and d["rect"].width < 0.92 * pr.width
                     and d["rect"].width >= 18 and d["rect"].height >= 18]
            if not rects:
                continue
            bbox = fitz.Rect(min(r.x0 for r in rects), min(r.y0 for r in rects),
                             max(r.x1 for r in rects), max(r.y1 for r in rects))
            bbox = (bbox + (-10, -10, 10, 10)) & pr
            frac = (bbox.width * bbox.height) / (pr.width * pr.height)
            clip = pr if (frac < 0.08 or frac > 0.95) else bbox
            base.mkdir(parents=True, exist_ok=True)
            fn = f"p{pno}_diag.png"
            page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip).save(str(base / fn))
            rel = (course_rel / fn).as_posix()
            s = section_for_page(pno)
            imgs = s.extracted_images or []
            imgs.append({"filename": rel, "page": pno, "kind": "pagerender",
                         "url": settings.MEDIA_URL + rel})
            s.extracted_images = imgs
            s.save(update_fields=["extracted_images"])
            added += 1
    finally:
        fd.close()
    return added


def classify_image(filename: str) -> dict:
    """量測單張圖，回傳 stats + `decorative`（確定性可判的裝飾元素）。

    注意：漸層按鈕（dominant 低、色數多）這裡抓不到 → 留給 vision 判。
    """
    res: dict = {"filename": filename, "decorative": False, "reason": ""}
    path = Path(settings.MEDIA_ROOT) / filename
    try:
        res["bytes"] = path.stat().st_size
        img = Image.open(path).convert("RGB")
        w, h = img.size
        res.update(w=w, h=h)
        if min(w, h) < MIN_DIM:
            res.update(decorative=True, reason="too_small")
            return res
        ar = max(w, h) / max(1, min(w, h))
        res["ar"] = round(ar, 2)
        if ar > BANNER_AR:
            res.update(decorative=True, reason="banner")
            return res
        small = img.copy()
        small.thumbnail((64, 64))
        cols = small.getcolors(maxcolors=64 * 64) or []
        total = sum(c for c, _ in cols) or 1
        dominant = max((c for c, _ in cols), default=0) / total
        res.update(dominant=round(dominant, 3), uniq=len(cols))
        if dominant >= DOMINANT_FRACTION_MAX:
            res.update(decorative=True, reason="near_blank")
            return res
    except Exception as e:  # noqa: BLE001 — 壞檔不應讓整批掛掉
        res["reason"] = f"err:{e}"
    return res


def _vision_describe(filenames: list[str], model: str | None = None) -> list[dict]:
    """請 claude 逐張開檔看圖，回傳 [{filename, is_figure, alt, topic}]。"""
    if not filenames:
        return []
    lines = []
    for fn in filenames:
        ap = (Path(settings.MEDIA_ROOT) / fn).resolve()
        lines.append(f"- filename: {fn}\n  path: {ap}")
    prompt = (
        "You are screening images extracted from lecture slides. For EACH image listed below, "
        "use your Read tool to OPEN the file at its absolute `path` and actually look at it, then judge:\n"
        "- is_figure: true if it is a MEANINGFUL content figure (diagram, chart, matrix, graph, table, "
        "flowchart, illustration with information). false if it is DECORATIVE/blank: a solid-color box, "
        "a gradient/beige rounded button, a divider/header bar, a logo, or an empty placeholder.\n"
        "- alt: ONLY if is_figure — a short bilingual caption 'English ｜ 中文' of what the figure shows.\n"
        "- topic: ONLY if is_figure — 2-5 English keywords of the concept it illustrates.\n"
        "Echo each `filename` EXACTLY as given. Return one item per image.\n\n"
        "Images:\n" + "\n".join(lines)
    )
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string"},
                        "is_figure": {"type": "boolean"},
                        "alt": {"type": "string"},
                        "topic": {"type": "string"},
                    },
                    "required": ["filename", "is_figure"],
                },
            }
        },
        "required": ["items"],
    }
    res = run_claude(
        prompt,
        schema=schema,
        add_dir=str(settings.MEDIA_ROOT),
        model=model or config.QUIZ_GEN_MODEL,
        timeout=480,
    )
    data = res.data if isinstance(res.data, dict) else {}
    return data.get("items", []) or []


def ensure_document_figures_captioned(document: Document, model: str | None = None) -> dict:
    """對一份文件的所有 extracted_images 做初篩＋vision 複篩，結果寫回 Section（idempotent）。

    回傳統計 {checked, decorative, figures}。已 `vision_checked` 的跳過。
    """
    add_diagram_renders(document)  # 先補上向量圖頁的渲染候選（idempotent；交給下方 vision 複篩）
    sections = list(document.sections.all())

    # content-hash 計數（跨整份文件）→ 抓重複樣板
    hash_count: dict[str, int] = {}
    pending: list[dict] = []
    for s in sections:
        for img in s.extracted_images or []:
            if img.get("vision_checked"):
                continue
            fn = img.get("filename")
            try:
                h = sha256((Path(settings.MEDIA_ROOT) / fn).read_bytes()).hexdigest()
            except Exception:
                h = None
            img["_hash"] = h
            if h:
                hash_count[h] = hash_count.get(h, 0) + 1
            pending.append(img)

    to_vision: list[dict] = []
    for img in pending:
        h = img.get("_hash")
        if h and hash_count[h] >= TEMPLATE_DUP:
            img.update(decorative=True, is_figure=False, reason="template_dup", vision_checked=True)
            continue
        if img.get("kind") == "pagerender":  # 渲染頁：略過 near_blank 等初篩，直接 vision 判
            to_vision.append(img)
            continue
        c = classify_image(img["filename"])
        if c.get("decorative"):
            img.update(decorative=True, is_figure=False, reason=c.get("reason"), vision_checked=True)
        else:
            to_vision.append(img)

    figures = 0
    for i in range(0, len(to_vision), VISION_BATCH):
        chunk = to_vision[i : i + VISION_BATCH]
        results = _vision_describe([img["filename"] for img in chunk], model)
        rmap = {r.get("filename"): r for r in results}
        for img in chunk:
            r = rmap.get(img["filename"]) or {}
            is_fig = bool(r.get("is_figure", False))
            img.update(
                is_figure=is_fig,
                decorative=not is_fig,
                vision_alt=(r.get("alt", "") if is_fig else ""),
                topic=(r.get("topic", "") if is_fig else ""),
                reason=img.get("reason", "") or ("vision_figure" if is_fig else "vision_decorative"),
                vision_checked=True,
            )
            if is_fig:
                figures += 1

    decorative = 0
    for s in sections:
        changed = False
        for img in s.extracted_images or []:
            if "_hash" in img:
                img.pop("_hash", None)
                changed = True
            if img.get("decorative"):
                decorative += 1
        if changed or s.extracted_images:
            s.save(update_fields=["extracted_images"])

    return {"checked": len(pending), "decorative": decorative, "figures": figures}


def figures_for_concept(concept: Concept, model: str | None = None) -> list[dict]:
    """概念可用的「真圖」清單（vision 驗證過）：[{filename, alt, topic, page}]。

    會 lazy 確保來源文件已 caption（第一次較慢、之後快取）。
    概念未連 section（sections 失聯）時，退而用本章主檔(document)所有 section 的圖
    —— 與 `_build_material` 退用 document.raw_text 同樣的 fallback，避免失聯章節整章沒圖。
    """
    sections = list(concept.sections.all().select_related("document"))
    if not sections:
        sections = list(concept.document.sections.all().select_related("document"))

    docs = {s.document for s in sections}
    for d in docs:
        ensure_document_figures_captioned(d, model=model)

    seen: set[str] = set()
    out: list[dict] = []
    for s in sections:
        for img in s.extracted_images or []:
            fn = img.get("filename")
            if not fn or fn in seen:
                continue
            if img.get("decorative") or not img.get("is_figure", False):
                continue
            seen.add(fn)
            out.append({
                "filename": fn,
                "alt": img.get("vision_alt", ""),
                "topic": img.get("topic", ""),
                "page": img.get("page"),
            })
    return out
