"""概念「深度投影片」：每概念一張、課本級忠實深度。

設計目標：取代舊 cards.py 的淺薄 {terms, key_points} 摘要。
- 結構完整（所有子分類/子項/例子/公式都在；不要壓縮、不要合併）。
- 英文為主、用課本原文術語；禁止生活化比喻。
- 雙語輔助（學習者母語中文、考試英文）：標題雙語 `English（中文）`、每節末一句中文導讀、
  bold 名詞加中文括註、key_terms/key_points 帶中文。英文內文本體不整段翻譯。
- 公式 LaTeX、Markdown 結構、頁碼引用。
- 圖片只從 concept.sections.extracted_images 提供的清單裡挑（filename 必須在白名單）；
  以 `![alt](FIG:<檔名>)` 內嵌進 content_md 對應段落旁當輔助說明，生成後對白名單校驗、
  亂掰檔名剔除。canonical 圖（如 QFD 品質屋）強制納入。

同時驅動：
① slide_detail 頁面的主要顯示（content_md 內嵌圖 + images 後備）。
② quiz grounding —— `slide_as_text` 序列化 key_terms + key_points（與舊 card_as_text 同形狀）。
"""

from __future__ import annotations

import json
import re

from django.conf import settings

from core import config
from core.models import Concept, Document, Section

from .claude_client import run_claude
from .figures import ensure_document_figures_captioned, figures_for_concept

# content_md 內嵌圖 sentinel：![alt](FIG:<白名單檔名>)；生成後解析成 MEDIA_URL、剔除非白名單。
_FIG_RE = re.compile(r"!\[([^\]]*)\]\(FIG:([^)]+)\)")

SLIDE_SYSTEM_PROMPT = """You are producing ONE deep, textbook-faithful study slide for ONE concept of a
university Operations Management exam (Stevenson 14e). The student is an adult who has read the
chapter; the exam is in English but the student's native language is Chinese — do NOT speak as if
to a beginner.

Hard rules:
1. **Faithful textbook depth, from the TEXTBOOK.** Your material has TWO parts: SLIDE bullets (define
   the examinable SCOPE & structure) and TEXTBOOK passages (the real depth). Cover exactly the scope the
   slide defines, but write the explanation with the TEXTBOOK's depth and wording — NEVER merely restate
   the terse slide bullets. Mirror the source's structure verbatim — every sub-category, sub-item,
   bulleted example, table row, formula must appear. If the source lists 6 approaches with 3 sub-points
   each, your slide lists all 6, each with all 3. Do NOT condense, summarize away, or merge.
2. **Bilingual, English-primary, NO metaphors.** The English body is the main content and uses the
   textbook's exact terminology. NEVER use beginner analogies (no "imagine a coffee shop", no
   fuel-station metaphors), pop-culture comparisons, or "let me explain it simply" framings. Be
   concise, direct, technical. Add Chinese ONLY as a study aid, in these specific places:
   a) **Bilingual headings.** Every `##` / `###` heading is `English（中文）`, e.g. `## Idea Generation（構想產生）`.
   b) **Per-section Chinese 導讀.** End each `##` / `###` section with ONE blockquote line summarizing
      that section in Chinese: `> 中文導讀：…`. One sentence; capture the section's point.
   c) **Inline term glosses.** The first time a key English term appears in bold, append a short
      Chinese gloss: `**lead time（前置時間）**`. Do not gloss the same term twice.
   Do NOT translate whole English paragraphs — the explanatory prose stays English.
3. **key_terms / key_points carry Chinese.** In `key_terms`, each `definition` ends with a short
   Chinese gloss; the `term` stays the English term. In `key_points`, each point ends with a short
   Chinese annotation in parentheses.
4. **Cite pages.** `page_citations` lists doc names + page numbers actually used (taken from the
   section headers in the material I give you).
5. **Formulas in LaTeX.** Inline `$...$`, display `$$...$$`. Define every variable. Do not invent
   formulas not in the material.
6. **Markdown structure in content_md.** Use `##` / `###` for sub-categories, `-` for bulleted lists,
   `**bold**` for key terms, tables where the source has tables. Read like a real textbook page.
7. **Figures as INLINE teaching aids.** You are given a list of VISION-VERIFIED FIGURES — each is a
   confirmed real content figure with a caption of what it shows and a `topic`. Embed the ones whose
   topic is RELEVANT to this concept inside content_md, right next to the text they illustrate, using
   EXACTLY `![alt](FIG:<filename>)` with the filename copied verbatim (NEVER invent a filename, NEVER
   use one not in the list). Immediately AFTER each figure add an italic caption line:
   `*Figure — <English> ｜ <中文說明>*`. The list is already curated (no decorative junk), so your only
   job is RELEVANCE: skip figures whose topic does not match this concept; if the concept has a
   canonical diagram present (e.g. the **House of Quality** matrix for QFD, the Kano model curve, a
   decision tree, an LCA loop, a reliability/bathtub curve, a process-flow chart) you MUST embed it.
   Prefer 1–4 figures placed where they help. Leave the `images` array EMPTY (figures go inline).
8. **Output strictly matches the schema. No other prose.**"""

SLIDE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "title_en": {"type": "string"},
        "page_citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "doc": {"type": "string"},
                    "pages": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["doc", "pages"],
            },
        },
        "content_md": {"type": "string"},
        "key_terms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "term": {"type": "string"},
                    "definition": {"type": "string"},
                },
                "required": ["term", "definition"],
            },
        },
        "key_points": {"type": "array", "items": {"type": "string"}},
        "images": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "alt": {"type": "string"},
                    "page": {"type": "integer"},
                },
                "required": ["filename", "alt"],
            },
        },
    },
    "required": ["title", "content_md", "key_terms", "key_points", "images", "page_citations"],
}

SLIDE_CHAR_CAP = 16000       # 投影片本體（範圍/結構）餵多少字
TEXTBOOK_CHAR_CAP = 46000    # 課本深度內文餵多少字（跨段合計；Opus 1M context 夠用）
TEXTBOOK_WINDOW = 40000      # 單一課本段落內、圍繞關鍵詞抓多大的窗（夠裝完整一節，如 QFD 含品質屋）
MATERIAL_CHAR_CAP = 66000    # 合併後安全上限


def _query_terms(concept: Concept) -> list[str]:
    """這概念的檢索詞：既有 deep_slide 的 key_terms（最強訊號）＋ 概念名切出的片語。"""
    out: list[str] = []
    for t in (concept.deep_slide or {}).get("key_terms", []):
        term = (t.get("term") or "").strip()
        if len(term) >= 3:
            out.append(term)
    for piece in re.split(r"[()\[\],&/:]|\s-\s", concept.name):
        piece = piece.strip()
        if len(piece) >= 4:
            out.append(piece)
    seen: set[str] = set()
    uniq: list[str] = []
    for t in out:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq


def _window(text: str, terms: list[str], cap: int) -> str:
    """在 text 內，圍繞 terms 命中最密集處抓一個 cap 字的窗（找不到就取前段）。"""
    if len(text) <= cap:
        return text
    low = text.lower()
    positions: list[int] = []
    for t in terms:
        tl = t.lower()
        if len(tl) < 3:
            continue
        start = 0
        while True:
            i = low.find(tl, start)
            if i < 0:
                break
            positions.append(i)
            start = i + len(tl)
    if not positions:
        return text[:cap]
    positions.sort()
    best_start, best_count = 0, -1
    for p in positions:
        st = max(0, p - 800)
        cnt = sum(1 for q in positions if st <= q < st + cap)
        if cnt > best_count:
            best_count, best_start = cnt, st
    prefix = "…" if best_start > 0 else ""
    return prefix + text[best_start:best_start + cap]


def _reference_docs(concept: Concept):
    """同課程的「跨章深度來源」：課本、筆記等（chapter_label=""）；排除習題清單與本檔。"""
    return (
        Document.objects.filter(course=concept.document.course, chapter_label="")
        .exclude(id=concept.document_id)
        .exclude(name__icontains="exercise")
    )


def _textbook_material(concept: Concept) -> str:
    """依概念關鍵詞，從課本/筆記撈出最相關段落內文（加深用，課本級深度）。"""
    terms = _query_terms(concept)
    if not terms:
        return ""
    scored: list[tuple[int, Section]] = []
    for s in Section.objects.filter(document__in=_reference_docs(concept)).select_related("document"):
        low = (s.text or "").lower()
        score = 0
        for t in terms:
            tl = t.lower()
            if len(tl) < 3:
                continue
            c = low.count(tl)
            if c:
                score += c * (2 if " " in tl else 1)  # 多字片語權重較高
        if score > 0:
            scored.append((score, s))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], x[1].document_id, x[1].order))
    chunks: list[str] = []
    used = 0
    for score, s in scored:
        if used >= TEXTBOOK_CHAR_CAP:
            break
        cap = min(TEXTBOOK_WINDOW, TEXTBOOK_CHAR_CAP - used)
        snip = _window(s.text or "", terms, cap)
        head = f"【課本 {s.document.name} pp.{s.page_start}-{s.page_end}（relevance {score}）】"
        chunks.append(f"{head}\n{snip}")
        used += len(snip)
    return "\n\n".join(chunks)


def _build_material(concept: Concept) -> str:
    """投影片本體（定義考試範圍/結構）；單段太長時圍繞概念關鍵詞開窗，避免截掉本概念那幾頁。"""
    secs = list(concept.sections.all().select_related("document"))
    if not secs:
        return concept.document.raw_text or ""
    terms = _query_terms(concept)
    chunks: list[str] = []
    used = 0
    for s in secs:
        if used >= SLIDE_CHAR_CAP:
            break
        cap = SLIDE_CHAR_CAP - used
        body = _window(s.text or "", terms, cap)
        head = f"【{s.title} (pp.{s.page_start}-{s.page_end}, doc={s.document.name})】"
        chunks.append(f"{head}\n{body}")
        used += len(body)
    return "\n\n".join(chunks)


def _resolve_figs(content_md: str, valid: set[str]) -> str:
    """把 content_md 內嵌的 ![alt](FIG:<檔名>) 解析成 MEDIA_URL；非白名單檔名整張移除（防破圖）。"""
    media = settings.MEDIA_URL.rstrip("/")

    def repl(m: "re.Match[str]") -> str:
        alt, fn = m.group(1), m.group(2).strip()
        return f"![{alt}]({media}/{fn})" if fn in valid else ""

    return _FIG_RE.sub(repl, content_md or "")


def build_slide(concept: Concept, model: str | None = None) -> dict:
    # 圖：只給「vision 驗證過的真圖」（含正確 caption + topic），不再讓模型靠檔名盲挑 88 張白名單。
    figs = figures_for_concept(concept, model=model)
    fig_index = json.dumps(
        [{"filename": f["filename"], "page": f.get("page"), "caption": f.get("alt"), "topic": f.get("topic")}
         for f in figs],
        ensure_ascii=False,
    )
    slide_mat = _build_material(concept)
    textbook_mat = _textbook_material(concept)

    prompt = (
        f"Concept: {concept.name}\n"
        f"Concept summary: {concept.summary}\n\n"
        f"VISION-VERIFIED FIGURES (already confirmed to be real content figures, with what each shows). "
        f"Embed the ones RELEVANT to this concept inline via ![alt](FIG:<filename>), copying the filename "
        f"verbatim; reuse/refine the given caption. Skip figures whose topic is unrelated. If a figure is "
        f"the concept's canonical diagram (e.g. House of Quality for QFD), you MUST embed it:\n"
        f"{fig_index or '(no verified figures available — write the slide without images)'}\n\n"
        f"=== SLIDE bullets — define the EXAMINABLE SCOPE & structure; do NOT just restate them ===\n"
        f"{slide_mat}\n\n"
        f"=== TEXTBOOK passages (Stevenson 14e) — use THESE for the depth, wording and detail ===\n"
        f"{textbook_mat or '(no matching textbook passage found — explain the slide bullets at textbook depth)'}\n\n"
        f"Write the deep study slide for \"{concept.name}\": cover exactly the scope the slide bullets "
        f"define, but explain each point with the textbook's depth and terminology — never merely "
        f"restate the terse slide bullets. Do not introduce examinable content beyond the chapter's scope."
    )
    res = run_claude(
        prompt,
        system_prompt=SLIDE_SYSTEM_PROMPT,
        schema=SLIDE_SCHEMA,
        model=model or config.QUIZ_GEN_MODEL,
    )
    slide = res.data if isinstance(res.data, dict) else {}

    slide.setdefault("title", concept.name)
    slide.setdefault("title_en", "")
    slide.setdefault("content_md", "")
    slide.setdefault("key_terms", [])
    slide.setdefault("key_points", [])
    slide.setdefault("page_citations", [])
    slide.setdefault("images", [])

    valid = {f["filename"] for f in figs}  # 只有 vision 驗證過的真圖能留下
    slide["content_md"] = _resolve_figs(slide["content_md"], valid)  # 內嵌圖：解析 FIG: + 剔除非白名單
    slide["images"] = [im for im in slide["images"] if im.get("filename") in valid]
    return slide


CHAPTER_SLIDE_CHAR_CAP = 30000   # 綜覽：整章主投影片 deck 餵多少字
CHAPTER_SUPP_CHAR_CAP = 16000    # 綜覽：每個補充檔（論文/More）圍繞關鍵詞開窗餵多少字

CHAPTER_OVERVIEW_SYSTEM_PROMPT = SLIDE_SYSTEM_PROMPT.replace(
    "producing ONE deep, textbook-faithful study slide for ONE concept",
    "producing ONE comprehensive, textbook-faithful study sheet covering an ENTIRE chapter",
) + """

CHAPTER-OVERVIEW MODE (additional):
- This is the WHOLE chapter on one page. Organize with one `## English（中文）` section PER major
  concept/topic of the chapter (you are given the chapter's concept list — cover EVERY one, in a
  sensible order), and `###` for sub-categories within each. Be exhaustive: every concept, every
  sub-item, every formula, every relevant figure across the whole chapter must appear.
- It MUST read as a complete, self-contained revision sheet for the chapter — the depth of each
  section equals what a dedicated single-concept slide would have. Do NOT thin out coverage just
  because it is one page."""


def _chapter_query_terms(doc: Document) -> list[str]:
    """整章檢索詞：所有概念的 key_terms（若已生成）＋概念名切片。"""
    out: list[str] = []
    for c in doc.concepts.all():
        for t in (c.deep_slide or {}).get("key_terms", []):
            term = (t.get("term") or "").strip()
            if len(term) >= 3:
                out.append(term)
        for piece in re.split(r"[()\[\],&/:]|\s-\s", c.name):
            piece = piece.strip()
            if len(piece) >= 4:
                out.append(piece)
    seen: set[str] = set()
    uniq: list[str] = []
    for t in out:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq


def _chapter_textbook_material(doc: Document, terms: list[str]) -> str:
    """整章版課本檢索：用全章關鍵詞，從同課程跨章來源（課本/筆記）撈相關段落。"""
    if not terms:
        return ""
    refs = (
        Document.objects.filter(course=doc.course, chapter_label="")
        .exclude(id=doc.id)
        .exclude(name__icontains="exercise")
    )
    scored: list[tuple[int, Section]] = []
    for s in Section.objects.filter(document__in=refs).select_related("document"):
        low = (s.text or "").lower()
        score = 0
        for t in terms:
            tl = t.lower()
            if len(tl) < 3:
                continue
            c = low.count(tl)
            if c:
                score += c * (2 if " " in tl else 1)
        if score > 0:
            scored.append((score, s))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], x[1].document_id, x[1].order))
    chunks: list[str] = []
    used = 0
    for score, s in scored:
        if used >= TEXTBOOK_CHAR_CAP:
            break
        cap = min(TEXTBOOK_WINDOW, TEXTBOOK_CHAR_CAP - used)
        snip = _window(s.text or "", terms, cap)
        chunks.append(f"【課本 {s.document.name} pp.{s.page_start}-{s.page_end}（relevance {score}）】\n{snip}")
        used += len(snip)
    return "\n\n".join(chunks)


def _chapter_docs(doc: Document) -> list[Document]:
    """同章所有文件：主投影片(is_chapter) + 同 chapter_label 的補充檔（論文/More 等）。"""
    return list(
        Document.objects.filter(course=doc.course, chapter_label=doc.chapter_label)
        .order_by("-is_chapter", "id")
    )


def _chapter_figures(doc: Document, model: str | None = None) -> list[dict]:
    """整章真圖（vision 驗證）：涵蓋主檔＋補充檔（論文/More 的圖也納入）；確保都已 caption。"""
    seen: set[str] = set()
    out: list[dict] = []
    for dd in _chapter_docs(doc):
        ensure_document_figures_captioned(dd, model=model)
        for s in dd.sections.all():
            for img in s.extracted_images or []:
                fn = img.get("filename")
                if not fn or fn in seen or img.get("decorative") or not img.get("is_figure", False):
                    continue
                seen.add(fn)
                out.append({"filename": fn, "alt": img.get("vision_alt", ""),
                            "topic": img.get("topic", ""), "page": img.get("page")})
    return out


def build_chapter_overview(doc: Document, model: str | None = None) -> dict:
    """為整章生成一張「綜覽深度投影片」（涵蓋全章所有概念）。存進 Document.chapter_overview。"""
    terms = _chapter_query_terms(doc)
    # 餵整章所有文件：主投影片 + 同章補充檔（論文/More）。主檔給多、補充檔圍繞關鍵詞開窗。
    mats = []
    for dd in _chapter_docs(doc):
        rt = dd.raw_text or "\n\n".join(s.text for s in dd.sections.all())
        if not rt:
            continue
        cap = CHAPTER_SLIDE_CHAR_CAP if dd.is_chapter else CHAPTER_SUPP_CHAR_CAP
        body = rt if len(rt) <= cap else _window(rt, terms, cap)
        mats.append(f"【{'主投影片' if dd.is_chapter else '補充教材'}：{dd.name}】\n{body}")
    slide_mat = "\n\n".join(mats)
    textbook_mat = _chapter_textbook_material(doc, terms)
    supps = [dd.name for dd in _chapter_docs(doc) if not dd.is_chapter]
    figs = _chapter_figures(doc, model=model)
    fig_index = json.dumps(
        [{"filename": f["filename"], "page": f.get("page"), "caption": f.get("alt"), "topic": f.get("topic")}
         for f in figs],
        ensure_ascii=False,
    )
    concept_list = "、".join(c.name for c in doc.concepts.all().order_by("order", "id"))

    prompt = (
        f"Chapter: {doc.chapter_label} — {doc.chapter_title or doc.name}\n"
        f"Concepts to cover (EVERY one, one ## section each):\n{concept_list}\n\n"
        + (f"SUPPLEMENTARY sources for this chapter — you MUST also integrate their key content "
           f"(methods, procedures, cases, formulas) as their own ## section(s): {', '.join(supps)}\n\n"
           if supps else "")
        + f"VISION-VERIFIED FIGURES (embed relevant ones inline ![alt](FIG:<filename>) by topic):\n"
        + f"{fig_index or '(none)'}\n\n"
        + f"=== SOURCE MATERIAL (main slide deck + supplements; defines examinable scope) ===\n{slide_mat}\n\n"
        + f"=== TEXTBOOK passages (Stevenson 14e — use for depth/wording) ===\n"
        + f"{textbook_mat or '(no matching textbook passage)'}\n\n"
        + f"Produce ONE comprehensive chapter study sheet covering EVERY concept above AND the "
        + f"supplementary sources, at textbook depth."
    )
    res = run_claude(
        prompt, system_prompt=CHAPTER_OVERVIEW_SYSTEM_PROMPT, schema=SLIDE_SCHEMA,
        model=model or config.QUIZ_GEN_MODEL, timeout=600,
    )
    slide = res.data if isinstance(res.data, dict) else {}
    if not slide.get("title"):  # 模型可能回空字串 → 確保非空，避免前端 title 落到 concept(None)
        slide["title"] = f"{doc.chapter_label} {doc.chapter_title or ''}".strip()
    for k, dv in (("title_en", ""), ("content_md", ""), ("key_terms", []),
                  ("key_points", []), ("page_citations", []), ("images", [])):
        slide.setdefault(k, dv)
    valid = {f["filename"] for f in figs}
    slide["content_md"] = _resolve_figs(slide["content_md"], valid)
    slide["images"] = [im for im in slide["images"] if im.get("filename") in valid]
    return slide


def ensure_slide(concept: Concept, model: str | None = None) -> dict:
    """取得概念的深度投影片；沒有就生成並快取在 Concept.deep_slide。"""
    if concept.deep_slide:
        return concept.deep_slide
    slide = build_slide(concept, model)
    concept.deep_slide = slide
    concept.save(update_fields=["deep_slide"])
    return slide


def slide_as_text(slide: dict) -> str:
    """序列化 key_terms + key_points 給 prompt（quiz grounding 用）。

    保持與舊 card_as_text 同形狀，quiz.py 直接替換即可。
    """
    lines = ["Key terms:"]
    for t in slide.get("key_terms", []):
        lines.append(f"- {t.get('term', '')}: {t.get('definition', '')}")
    lines.append("Must-know points:")
    for p in slide.get("key_points", []):
        lines.append(f"- {p}")
    return "\n".join(lines)
