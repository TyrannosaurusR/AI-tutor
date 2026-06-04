# 學習課業 Agent — 專案脈絡（給 Claude / 開發者）

把一個資料夾的大學課業教材，整合成「一門課」，用多 Agent pipeline 帶學習者一步步學會、測驗、追蹤掌握度、安排複習。自用、單機、暫不部署。

---

## 執行環境與慣例（重要）

- **Shell = PowerShell**。給使用者的指令一律用 PowerShell 語法：`.\venv\Scripts\python.exe manage.py ...`；環境變數用 `$env:VAR=...`（不要 bash 的 `VAR=值 cmd` 前綴；PowerShell 5.1 也不支援 `&&`，串命令用 `; if ($?) { ... }`）。
- **無 API key（路 B）**：不用 `anthropic` SDK / `claude-agent-sdk`（需付費 key）。所有 LLM 呼叫改走 `subprocess` 叫本機 `claude` CLI 無頭模式，沿用使用者 Claude 訂閱、零額外費用。旗標：`claude -p --output-format json [--json-schema] [--append-system-prompt] [--resume] [--model] [--add-dir]`。實作集中在 `core/agents/claude_client.py`（含瞬斷自動重試）。
- **Python 3.14、Django 6.0.5、SQLite**。venv 在 `venv/`。互動視窗中文正常；只有「輸出被導到檔案/管線」時才需 `$env:PYTHONUTF8=1`（工具端，非使用者終端）。
- **OneDrive 陷阱**：`data/` 在 OneDrive 下，檔案可能「僅線上」→ Glob/PowerShell/Python 列檔會看不到，但實際開檔（ingest）會觸發下載。用前確認教材已「永遠保留在此裝置上」。
- **支援格式**：`.pptx`/`.docx`/`.pdf`/`.txt`/`.md`；**舊版 `.ppt` 不支援**（請另存 .pptx）。
- **PDF 解析**：走 `pymupdf4llm.to_markdown` 逐頁取 Markdown（保留 `#`/`-`/`**` 結構），非扁平文字。掃描版 PDF 標記 `is_scanned`，走 `ocr_pdf` 指令補 OCR。
- **圖片自動抽取**：嵌入式圖用 `fitz.get_images/extract_image` 落地到 `media/<course>/<doc_stem>/p<page>_<idx>.<ext>`；頁面無嵌入圖且文字 < 400 字時改 `page.get_pixmap(2×)` 整頁渲染 PNG 備援。`Section.extracted_images` 帶 meta，vision 挑圖後供 deep_slide 使用。

---

## 技術棧

### 後端
| 套件 | 版本 | 用途 |
|------|------|------|
| Django | 6.0.5 | Web framework + ORM + management commands |
| PyMuPDF (fitz) | 1.27.2.3 | PDF 頁面存取、圖片抽取、pixmap 渲染 |
| pymupdf4llm | 1.27.2.3 | PDF → 結構化 Markdown（保留標題/列表） |
| python-pptx | 1.0.2 | .pptx 解析（文字/表格/圖片） |
| Pillow | 12.2.0 | 圖片色彩分析（裝飾圖初篩） |
| lxml | 6.1.1 | XML/HTML 解析（DOCX） |
| xlsxwriter | 3.2.9 | Excel 匯出 |
| asgiref | 3.11.1 | Django async 支援 |

### 前端（純 CDN，無 npm）
| 庫 | 版本 | 用途 |
|----|------|------|
| HTMX | 2.0.3 | 動態表單提交、進度輪詢（無整頁重載） |
| marked | 12.0.0 | Markdown → HTML（slide_detail） |
| KaTeX | 0.16.9 | LaTeX 數學渲染（auto-render） |

### LLM 呼叫模式
```
run_claude(prompt, system_prompt, model, add_dir, json_schema, timeout)
  └─ subprocess: claude -p --output-format json --model <m> [--add-dir <dir>] ...
     └─ 沿用本機 Claude 訂閱 / 可用 Read 工具開圖（vision）
```
- `add_dir`：讓 claude 的 Read 工具存取 `MEDIA_ROOT`（vision 挑圖、OCR 開圖用）。
- 模型：`DEFAULT_MODEL="sonnet"`（全域快速）；`QUIZ_GEN_MODEL="opus"`（出題/批改）；各指令可 `--model` 覆寫。

---

## 架構：章節制課程

**一個資料夾 = 一門課；課程骨架 = 考試章節**。

### 1. Ingest 層
`ingest <課程>`：掃 `data/<課程>/` → 解析各格式 → 結構切段（PDF 有目錄按章節切、無目錄按 token 預算）→ 存 `Document` + `Section`。`course` = 資料夾名。

`ocr_pdf <pdf> --course --chapter`：掃描版 PDF → claude vision 逐頁 OCR → 乾淨 Markdown → 存成 `Document`（有頁級檢查點可續跑）。各頁存 Section，中斷重跑自動跳過已完成頁。Vision 品質高（正確轉 LaTeX 公式/Markdown 表格），優於 Tesseract/RapidOCR（會辨爛數學符號）。

### 2. 分析層
`assign_chapters <課程>`：依檔名把 Document 貼 chapter_label（`is_chapter`=主投影片；補充檔 → 對應章；課本/筆記 → `chapter_label=""`跨章；不考章節排除）。

`analyze_chapters <課程> [--chapter ChX]`：逐章 map-reduce → `Concept`（name/summary/difficulty）+ `ConceptEdge`（DAG 依賴）+ `Lesson`（Bloom 目標）。有 `Section.analysis_json` 檢查點，中斷可續。

`caption_figures <課程> [--chapter] [--recheck]`：① 確定性初篩（純色 dominant≥0.9、banner AR>6、過小、同 hash ≥3 次樣板剔除）② Vision 複篩（claude 真的開圖看，判 `is_figure` + 雙語 caption/topic）→ 寫回 `Section.extracted_images`。Idempotent。

### 3. 學習層

#### 深度投影片（核心）
`rebuild_slides <課程> [--chapter ChX] [--model opus]`：每個 Concept → 一張 `deep_slide`（JSON）= `{title, content_md(Markdown+LaTeX), key_terms, key_points, images[], page_citations}`。

**素材來源（雙軌）**：
- **SLIDE bullets**（`_build_material`）：概念對應投影片段落 → 定義「考試範圍/結構」
- **TEXTBOOK passages**（`_textbook_material`）：依 key_terms 從 `chapter_label=""` 的課本/筆記撈最相關段落 + `_window` 開窗 → 提供課本深度與用詞

Prompt 規則：**投影片只給範圍，講解要用課本深度，不可照抄投影片條列**（修掉「講解像抄講義」問題）。

**內嵌圖機制**：LLM 在 `content_md` 裡用 `![alt](FIG:<白名單檔名>)` 內嵌；`_resolve_figs` 把 `FIG:` 換成 `MEDIA_URL`，非白名單整張剔除（防幻覺/破圖）。

**Lazy 生成**：首次開 slide_detail 才呼叫 build_slide；`rebuild_slides` 可批次預建。

#### 測驗
`build_quizzes <課程> [--chapter ChX] [--force]`：預建 `Concept.quiz_bank`（每概念 8 題 MCQ；4 選項含迷思誘答；有審題關卡）。依據 `slide_as_text`（key_terms + key_points 序列化）→ 保證**考 ⊆ 教**。

#### 複習排程
`review`：間隔複習排程（`LearnerState.review_level/review_due`；`REVIEW_INTERVALS_DAYS=[1,3,7,16,35,90]`）。

#### 綜覽 / 匯出
`build_overviews <課程> [--chapter ChX] [--force] [--model]`：每章生成綜覽文件（整合 OCR 課本 + 投影片雙軌素材，Opus 生成，有章節字數/terms/圖數統計）。

`export_handout <課程>`：從 DB 所有綜覽組成總整理 Markdown（`data/<課程>/考試總整理.md`）。

`handout_pdf <課程> [--budget N]`：Edge headless 列印 → `data/<課程>/考試總整理.pdf`。

---

## Agent 模組（`core/agents/`）

| 檔案 | 職責 |
|------|------|
| `claude_client.py` | `run_claude()` 核心；subprocess 包裝、重試、JSON 解析、timeout |
| `analyzer.py` | map-reduce 概念抽取（Section → Concept + ConceptEdge + Lesson） |
| `planner.py` | 概念依賴圖 → 拓樸排序（`topological_concepts`，仍在用） |
| `slides.py` | Deep slide 生成（雙軌素材、圖白名單、雙語 prompt） |
| `quiz.py` | MCQ 出題、審題、確定性批改 |
| `feynman.py` | Feynman 對話代理（從 slide_detail 底部進入） |
| `exercises.py` | 課本真題抽取（章末習題窗分批，~8k 字/窗） |
| `figures.py` | 圖片分類 + vision 複篩（`is_figure`、caption、topic） |
| `grounding.py` | 概念取材（撈相關 Section 文字給 LLM） |
| `explainer.py` | **已 stub**（被 slides.py 取代，保留 import 不爆） |

---

## 資料模型（`core/models.py`）

| 模型 | 關鍵欄位 |
|------|---------|
| `Document` | `course`, `chapter_label/title/order`, `is_chapter`, `raw_text`, `is_scanned`, `outline`（OCR 頁碼檢查點） |
| `Section` | `text`（PDF 為 Markdown）, `page_start/end`, `token_estimate`, `analysis_json`（分析檢查點）, `extracted_images`（JSON list，vision 挑圖 meta）, `exercises_extracted` |
| `Concept` | `name/summary/difficulty`, `deep_slide`（JSON）, `quiz_bank`（JSON）, `sections`（M2M 跨檔） |
| `ConceptEdge` | 概念依賴有向邊（DAG） |
| `Lesson` | `order/title/objectives`（Bloom）, `concepts`（M2M） |
| `LearnerState` | `mastery`（EMA，權重 0.4/0.6）, `misconceptions`, `status`, `review_level/review_due`, `session_id` |
| `Exercise` | `statement/solution/chapter_label/kind`（從課本真題抽） |
| `Message` | 對話記錄（僅 Feynman 用，`concept` FK） |

---

## Management Commands 完整清單

```powershell
# 執行方式：.\venv\Scripts\python.exe manage.py <cmd>
# 主流程
ingest <課程>                          # 教材解析 → Document + Section
assign_chapters <課程>                 # Document 貼 chapter_label
analyze_chapters <課程> [--chapter ChX] [--force]   # Section → Concept + Lesson
caption_figures <課程> [--chapter] [--recheck]       # 圖片 vision 複篩
rebuild_slides <課程> [--chapter ChX] [--model opus] # Concept → deep_slide
build_quizzes <課程> [--chapter ChX] [--force]       # 預建 quiz_bank
extract_exercises <課程>               # 課本真題 → Exercise
build_overviews <課程> [--chapter ChX] [--force] [--model] # 章節綜覽
export_handout <課程>                  # 總整理 .md
handout_pdf <課程> [--budget N]        # 總整理 .pdf（Edge headless）
ocr_pdf <pdf> --course <> --chapter <> [--model opus] [--zoom 2.6]  # 掃描 PDF OCR
review                                 # 複習排程查詢

# 開發
runserver                              # Django dev server
shell                                  # Django shell
```

**已停用（留檔不刪）**：`teach`/`learn`/`plan`/`quiz`/`feynman` CLI 指令、`tutoring.py`（CLI 講課）、`cards.py`（改 slides.py）、`ask.py`（Ask 下線）。`planner.topological_concepts` 仍在用（投影片排序/測驗/取材）。

---

## 可調參數（`core/config.py`）

```python
DEFAULT_MODEL = "sonnet"          # 全域 LLM（快速）
QUIZ_GEN_MODEL = "opus"           # 出題/批改（較強）
MASTERED_THRESHOLD = 0.8          # 掌握度門檻
WEAK_THRESHOLD = 0.6
EMA_ALPHA = 0.4 / 0.6             # 掌握度移動平均（錯/對）
REVIEW_INTERVALS_DAYS = [1,3,7,16,35,90]
QUIZ_DEFAULT_N = 3                # 每次抽題數
PLANNER_BATCH_CONCEPTS = 30       # 分析批次
SLIDE_CHAR_CAP / TEXTBOOK_CHAR_CAP / TEXTBOOK_WINDOW  # deep_slide 字符預算
```

---

## 網頁路由與前端

```
首頁 /                    → 課程卡列表
/course/<名>/             → 章節列表
/doc/<id>/                → 章節主畫面（is_chapter → 深度投影片清單）
/slide/<concept_id>/      → slide_detail（marked.js + KaTeX + 嵌入圖）
/quiz/<concept_id>/       → per-concept MCQ
/feynman/<concept_id>/    → Feynman 對話
/test/<doc_id>/           → 章節快速測驗（跨概念交錯抽題）
/doc/<id>/exercises/      → 課本真題
/analyze/<doc_id>/        → 背景分析觸發（HTMX 輪詢 tasks.py）
```

**LaTeX 渲染順序（重要坑）**：`slide_detail.html` 必須先把 `$..$`/`$$..$$` 抽成 placeholder → `marked.parse` → 還原 → KaTeX auto-render。直接套 marked 會把 `_` 當斜體、`{}` 吃掉（`\sum_{i}` → `\sum{i}`）。

**已移除**：`/ask/`（Ask 問答）、`/learn/`（逐概念講課）、相關 HTML 片段（`_messages.html`、`ask.html`、`cards.html`）。

---

## 教學設計原則（務必遵守）

- **課本級忠實深度**：deep_slide 完整還原所有子分類/子項/例子/表格/公式；不壓縮、不合併。
- **禁止生活化比喻**：禁「imagine a coffee shop」類；用課本原文術語＋領域真實情境。（SLIDE_SYSTEM_PROMPT 已寫死）
- **考 ⊆ 教**：Quiz grounding 扣 `slide_as_text`（key_terms + key_points），保證沒考到沒教的。
- **LaTeX 公式**：inline `$..$`、display `$$..$$`；每個變數定義；不造課本沒有的公式。
- **雙語、英文為主**：deep_slide 英文內文為主體；中文以輔助層加上——標題 `English（中文）`、每節末 `> 中文導讀：`、bold 名詞加中文括註、key_terms/key_points 帶中文；英文段落不整段翻譯。Quiz/Feynman 仍以英文為主。
- **學習主體是學習者**：自己讀課本+做筆記；AI = 補強（deep slide）+ 測驗（Quiz/Feynman）+ 複習（review）。
- **課程 = 資料夾整合**：不是逐檔學。

---

## 目前狀態（2026-06-03）

- 課程「生管教材」= 16 章整合完（**205 概念**；Ch15 排除；Ch6 含 IJPR 論文 = 41 概念）。
- 課本真題：doc 23 共 **521 題（43 含書解）**，`Exercise.chapter_label` 已正規化對應各章。
- **FP7（Factory Physics Ch7）**：
  - OCR：27/35 頁完成（73,147 字）；8 頁被 claude 內容過濾攔下（版權/特殊格式頁），不影響理論內容。
  - 指令：`ocr_pdf "data/生管教材/Factory_Physics_Ch7_book.pdf" --course 生管教材 --chapter FP7 --model opus`
  - 綜覽已用書本深度重生：28,522 字 / 19 terms / 18 圖（雙軌素材：OCR 書本 + PPT）。
- **考試總整理**：`data/生管教材/考試總整理.md`（706 KB）＋`考試總整理.pdf`（24 MB），2026-06-03 更新。
- **待辦**：
  - 批次重建各章 deep_slide（`rebuild_slides 生管教材 --model opus`）—— quiz_bank 底稿是舊的淺薄版，deep_slide 重生後需 `build_quizzes --force`。
  - 把 `生管筆記.md`（Ch3–13 精華+公式）按章拆分、ingest 進對應章節，加深 `chapter_label=""` 課本層。
  - 純向量繪製的圖（無嵌入 raster 且頁文字≥400）仍可能未被抽出，需調 ingest 整頁渲染條件。

### 設計原則（一句話）
> 確定性的事用 Python（切段、拓樸排序、排程、章節指派），需要生成/判斷的才交給 LLM。

---

## 根目錄結構

```
manage.py
requirements.txt
設計藍圖.md          # 完整設計文件
README.md
學習課業Agent_架構圖.drawio
tutoragent/          # Django 設定（settings.py、urls.py）
core/                # 主 app
  models.py
  views.py
  urls.py
  config.py
  ingestion.py       # 教材解析
  tasks.py           # 背景分析執行緒
  review.py          # 複習排程
  agents/            # LLM agent 模組
  management/commands/  # 所有 manage.py 指令
  templates/core/    # HTML 模板
data/<課程>/         # 教材（OneDrive 下，確認已下載）
media/               # 抽取圖片（MEDIA_ROOT）
venv/                # Python 虛擬環境
db.sqlite3           # 資料庫（~12 MB）
```
