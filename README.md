# 學習課業 Agent

把「自己從未讀過」的教材（PDF / PPTX 簡報 / DOCX / TXT / MD）丟進來，由一條多 Agent pipeline
帶你**一步步從零學會**：先讀懂教材、拆成學習路徑，再用蘇格拉底式講解、費曼追問、
測驗檢核，並追蹤每個概念的掌握度、安排間隔複習。

完整設計請見 [設計藍圖.md](設計藍圖.md)。

## Agent Pipeline

```
攝取(結構切段) → Analyzer(map-reduce 建概念依賴圖) → Planner(拓樸排序+Bloom 目標)
   → Explainer(蘇格拉底講解) → Feynman(逼出理解漏洞) → Quiz(出題批改)
   → LearnerState(掌握度/迷思/間隔複習) → Reviewer(排複習)
```
教學品質確定性的部分（切段、排序、依賴）用 Python；需要生成/判斷的部分才交給 LLM。

## 先決條件

- **Python 3.11+**
- **Claude Code CLI**：本軟體不需 API key，而是直接呼叫你本機登入的 `claude` CLI
  （沿用你的 Claude 訂閱、零額外付費）。請先確認：
  ```
  claude --version      # 要能執行
  claude login          # 需已登入（訂閱帳號）
  ```

## 安裝

專案已內含 `venv/`。若要從零建立（PowerShell）：

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe manage.py migrate
```

> 指令一律用 `.\venv\Scripts\python.exe`（免啟用 venv）。在 PowerShell **互動視窗**中文會正常顯示，
> 不需特別設定。若哪個指令的輸出被導到檔案/管線而中文變亂碼，先執行 `$env:PYTHONUTF8=1` 再跑。
> （bash 的 `VAR=值 指令` 前綴語法在 PowerShell 不適用。）

## 使用流程

**1. 放教材**：在 `data/` 下為**每門課開一個資料夾**，把該課的教材（PDF / PPTX / TXT / MD）放進去（不需網頁上傳）。資料夾名 = 課程名。
```
data/
  生管教材/            ← 一門課一個資料夾
    第1章.pdf
    week2.pptx
  資料庫系統概論教材/
    ch1.pptx
```
> ⚠️ OneDrive 使用者：若 `data/` 在 OneDrive 下，請確認教材**已下載到本機**
> （右鍵 →「永遠保留在此裝置上」）。「僅線上」的檔案程式可能讀不到。

> 大教材成本提醒：`analyze` 的 LLM 呼叫數 ≈ 段數 + 1。數百頁、無目錄的 PDF 會切成數十段
> （例如 929 頁 → 72 段 → 約 73 次呼叫）。可先分析較小的章節/投影片，或調大 `--section-tokens`。

**2. 整理成「一門課」（章節制，非互動。PowerShell）**：把整個資料夾整合成一門依考試章節組成的課。
```powershell
.\venv\Scripts\python.exe manage.py ingest                  # 攝取整個 data/
.\venv\Scripts\python.exe manage.py assign_chapters <課程>   # 依檔名把各檔貼到章節（補充檔歸入對應章）
.\venv\Scripts\python.exe manage.py analyze_chapters <課程>  # 逐章整合分析+規劃（每章吃投影片+補充）
```
> 章節制：課程骨架＝考試章節（Stevenson 各章為主檔，論文/More 等補充併入對應章，課本/筆記為跨章）。
> 單一檔案教材也可改用 `analyze <教材>` + `plan <教材>`。

**3. 開始學**：

網頁版（瀏覽課程、點概念→講解/費曼/測驗）：
```powershell
.\venv\Scripts\python.exe manage.py runserver
# 打開 http://127.0.0.1:8000/
```

或純命令列：
```powershell
.\venv\Scripts\python.exe manage.py learn <教材>     # 導師一條龍
.\venv\Scripts\python.exe manage.py review           # 今天該複習什麼
```

## 指令一覽

| 指令 | 作用 | 互動 |
|------|------|------|
| `ingest [路徑]` | 攝取 `data/` 下所有課程（或指定課程夾/檔），結構切段存 DB | 否 |
| `assign_chapters <課程>` | 依檔名把各檔貼到章節（補充檔併入對應章，可排除不考章節） | 否 |
| `analyze_chapters <課程>` | 逐章整合分析+規劃（每章吃投影片+補充），具檢查點可續跑 | 否 |
| `analyze <教材>` | （單檔）map-reduce 分析 → 概念 + 依賴圖 + 大綱 | 否 |
| `plan <教材>` | （單檔）拓樸排序 → 課程 + Bloom 目標 | 否 |
| `teach <教材>` | 蘇格拉底式逐概念講解 | 是 |
| `feynman <教材>` | 費曼：你講給 AI 新手聽，它追問並評估 | 是 |
| `quiz <教材>` | 出題、批改、診斷迷思、更新掌握度 | 是 |
| `learn <教材>` | 導師一條龍：講解 → 費曼 → 測驗 → 下一概念 | 是 |
| `review` | 列出今天該複習的概念，可立即測驗 | 半 |
| `runserver` | 啟動網頁 UI | — |

`<教材>` 可用 id 或檔名關鍵字；`analyze`/`plan`/`teach`/`learn` 省略則套用全部或第一個未掌握概念。
互動指令中：`/next` 下一個、`/done` 結束費曼、`/mastered` 標記掌握、`/quit` 離開。

## 可調參數

所有量化參數集中在 [core/config.py](core/config.py)：每段 token 預算、掌握門檻（0.8）、
移動平均權重、間隔複習天數 `[1,3,7,16,35,90]`、預設題數等。

後台（檢視學習者狀態、概念、課程）：建管理者帳號後開 `/admin/`
```powershell
.\venv\Scripts\python.exe manage.py createsuperuser
```

## 技術棧

Django 6 + HTMX ・ 本機 `claude` CLI（路 B，無 API key）・ pymupdf（PDF）・ python-pptx（PPTX）・ SQLite。

## 專案結構

```
core/
  agents/          # claude_client, analyzer, planner, explainer, feynman, quiz
  management/commands/   # ingest analyze plan teach feynman quiz learn review
  templates/core/  # 網頁模板（HTMX）
  config.py        # 可調參數
  ingestion.py     # 結構切段
  tutoring.py      # 可重用教學階段 + Orchestrator
  review.py        # 間隔複習查詢
  models.py  views.py  selectors.py
data/<課程名>/      # 每門課一個資料夾，把教材（PDF/PPTX…）放這裡
設計藍圖.md         # 完整設計文件
```

## 尚未做

網頁已支援：依課程瀏覽、儀表板、**講解聊天 / 費曼自講 / 測驗**、分析進度條（可從網頁按鈕觸發背景分析）。
尚未做：完整 `learn` 一條龍的網頁版（CLI 已有）、入學診斷(Profiler)、多文件跨課總結、逐字串流、部署。

系統架構圖見 [學習課業Agent_架構圖.drawio](學習課業Agent_架構圖.drawio)（用 draw.io / diagrams.net 開）。

> 耐用性：`analyze` 具**逐段檢查點**（中斷可重跑續做，`--force` 重算）；`plan` 概念多時**自動分批**；
> LLM 呼叫遇瞬斷會**自動重試**。大教材（數百頁）整套跑得起來。
