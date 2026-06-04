"""集中可調的量化參數，方便日後調整（避免散落各處）。"""

# ---- 模型 ----
# 全專案預設模型（網頁+CLI 都吃這個）。設 None 則用 claude CLI 自己的預設。
# 可填別名 "sonnet" / "opus" / "haiku"。個別指令仍可用 --model 覆寫。
DEFAULT_MODEL = "sonnet"
# 出題品質敏感，預設用較強的模型（批改等其餘步驟仍用 DEFAULT_MODEL）。
QUIZ_GEN_MODEL = "opus"

# ---- 攝取 / 切段 ----
SECTION_TARGET_TOKENS = 10_000   # 每段目標 token；打包小段的上限
SECTION_MAX_TOKENS = 15_000      # 超過就把段落再細切

# ---- 掌握度（LearnerState）----
MASTERED_THRESHOLD = 0.8         # mastery >= 此值 → 標記「已掌握」
WEAK_THRESHOLD = 0.6             # mastery < 此值 → 視為仍弱，複習間隔縮短
EMA_OLD_WEIGHT = 0.4             # 移動平均：舊掌握度權重
EMA_NEW_WEIGHT = 0.6             # 移動平均：新分數權重

# ---- 間隔複習（天）----
# 依 review_level 取間隔；表現好則升級（拉長），表現差則降級（縮短）。
REVIEW_INTERVALS_DAYS = [1, 3, 7, 16, 35, 90]

# ---- 測驗 ----
QUIZ_DEFAULT_N = 3               # 單概念測驗抽幾題
QUIZ_BANK_SIZE = 8               # 預建題庫時，每個概念生成幾題（測驗時從中抽 N 題）
CHAPTER_TEST_N = 12              # 章節快速測驗總題數（跨概念交錯）
CHAPTER_TEST_PER_CONCEPT = 2     # 章節測驗每個概念最多抽幾題

# ---- 章節閱讀：綜覽收合 ----
# 若某概念的深度投影片字數 >= UMBRELLA_RATIO × 其餘中位數 → 視為「涵蓋全章的綜覽」，
# 章節閱讀清單只顯示它（其餘概念仍保留、可測驗/Feynman/複習）。設 0 關閉收合（全部顯示）。
UMBRELLA_RATIO = 1.8

# ---- Ask 章節專家 ----
ASK_GROUNDING_MAX_CHARS = 40_000  # Ask 依據（卡片+投影片原文）字數上限；超過則截原文、保留卡片

# ---- 規劃 ----
# Planner 一次處理的概念數上限；概念多時分批，避免單次輸出過大而逾時。
PLANNER_BATCH_CONCEPTS = 30
