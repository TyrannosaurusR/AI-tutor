from datetime import timedelta

from django.db import models
from django.utils import timezone

from core import config


class Document(models.Model):
    """一份攝取進來的教材（來自 data/materials/ 的本地檔案）。"""

    name = models.CharField(max_length=255)
    course = models.CharField(max_length=255, blank=True, db_index=True)  # = data/ 下的課程資料夾名
    is_spine = models.BooleanField(default=False)  # （舊）單一骨架教材；章節制下改用 is_chapter
    # 章節制：課程骨架 = 各章節。一個章節 = 同 chapter_label 的所有檔；is_chapter 標出該章主檔。
    chapter_label = models.CharField(max_length=32, blank=True, db_index=True)  # 如 "Ch6"、"S4"
    chapter_title = models.CharField(max_length=255, blank=True)
    chapter_order = models.FloatField(null=True, blank=True)  # 排序鍵（S4=4.5）
    is_chapter = models.BooleanField(default=False)  # 此檔為該章主檔（代表該章進課程）
    source_path = models.CharField(max_length=1024, unique=True)
    raw_text = models.TextField(blank=True)
    n_pages = models.IntegerField(default=0)
    char_count = models.IntegerField(default=0)
    is_scanned = models.BooleanField(default=False)  # 疑似掃描檔（文字抽取可能失真）
    outline = models.JSONField(default=list, blank=True)  # Analyzer 產生的章節大綱
    # 整章「綜覽深度投影片」（涵蓋全章所有概念/公式/圖），當作章節閱讀＋紙本的主體。
    # 與 deep_slide 同 schema；由 build_chapter_overview 生成（Opus）。
    chapter_overview = models.JSONField(null=True, blank=True)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.name}（{self.n_pages} 頁，{self.sections.count()} 段）"


class Section(models.Model):
    """教材的一個結構段落（依目錄章節或 token 預算切分）。

    這是「分析」與「教學取材」的基本單位：map-reduce 分析逐段進行，
    教學時只載入概念來源段落，避免把整本書塞進 context。
    """

    document = models.ForeignKey(
        Document, related_name="sections", on_delete=models.CASCADE
    )
    order = models.IntegerField()
    title = models.CharField(max_length=512, blank=True)
    page_start = models.IntegerField(null=True, blank=True)
    page_end = models.IntegerField(null=True, blank=True)
    text = models.TextField()
    char_count = models.IntegerField(default=0)
    token_estimate = models.IntegerField(default=0)
    # Analyzer map 階段的檢查點：存本段抽出的概念，重跑時可跳過、中斷可續跑。
    analysis_json = models.JSONField(null=True, blank=True)
    exercises_extracted = models.BooleanField(default=False)  # 習題擷取檢查點
    # 從本段所跨頁面抽出/渲染的圖片清單；list of {filename, page, kind, url}
    # filename 相對 MEDIA_ROOT；kind = "figure"（嵌入式）| "pagerender"（整頁 PNG 備援）
    extracted_images = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["document", "order"]
        unique_together = [("document", "order")]

    def __str__(self) -> str:
        return f"[{self.document_id}#{self.order}] {self.title or '（無標題段落）'}"


class Concept(models.Model):
    """Analyzer 從教材抽取出的一個知識概念。"""

    document = models.ForeignKey(
        Document, related_name="concepts", on_delete=models.CASCADE
    )
    name = models.CharField(max_length=255)
    summary = models.TextField(blank=True)
    difficulty = models.IntegerField(default=3)  # 1（易）~ 5（難）
    order = models.IntegerField(default=0)  # 在教材中出現的順序
    # 深度投影片（取代舊 card）：{title, title_en, page_citations, content_md,
    # key_terms[{term,definition}], key_points[], images[{filename,alt,page}]}。
    # 同時驅動：① slide_detail 頁面顯示；② quiz grounding（用 key_terms+key_points）。
    deep_slide = models.JSONField(null=True, blank=True)
    quiz_bank = models.JSONField(default=list, blank=True)  # 預建的 MCQ 題庫；測驗時抽樣，免即時生成
    # 出處：此概念來自哪些段落（教學取材、提供頁碼引用用）。
    sections = models.ManyToManyField(Section, related_name="concepts", blank=True)

    class Meta:
        ordering = ["document", "order"]
        unique_together = [("document", "name")]

    def __str__(self) -> str:
        return f"{self.name}（難度 {self.difficulty}）"


class ConceptEdge(models.Model):
    """概念依賴：必須先學 from_concept 才能學 to_concept。"""

    from_concept = models.ForeignKey(
        Concept, related_name="edges_out", on_delete=models.CASCADE
    )
    to_concept = models.ForeignKey(
        Concept, related_name="edges_in", on_delete=models.CASCADE
    )

    class Meta:
        unique_together = [("from_concept", "to_concept")]

    def __str__(self) -> str:
        return f"{self.from_concept.name} → {self.to_concept.name}"


class Lesson(models.Model):
    """Planner 依概念依賴圖排出的一堂課，涵蓋一到數個概念。"""

    document = models.ForeignKey(
        Document, related_name="lessons", on_delete=models.CASCADE
    )
    order = models.IntegerField(default=0)  # 學習順序（0 起算）
    title = models.CharField(max_length=255)
    # Bloom 目標：[{"level": "理解", "goal": "..."}, ...]
    objectives = models.JSONField(default=list, blank=True)
    concepts = models.ManyToManyField(Concept, related_name="lessons", blank=True)

    class Meta:
        ordering = ["document", "order"]

    def __str__(self) -> str:
        return f"第 {self.order + 1} 課：{self.title}"


class LearnerState(models.Model):
    """學習者對單一概念的掌握狀態（MVP 單一學習者，一概念一筆）。"""

    STATUS_CHOICES = [
        ("not_started", "未開始"),
        ("learning", "學習中"),
        ("mastered", "已掌握"),
    ]

    concept = models.OneToOneField(
        Concept, related_name="state", on_delete=models.CASCADE
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="not_started"
    )
    mastery = models.FloatField(default=0.0)  # 0~1，由 Quiz/Feynman 更新
    misconceptions = models.JSONField(default=list, blank=True)
    session_id = models.CharField(max_length=128, blank=True)  # 續接教學對話
    assessment_count = models.IntegerField(default=0)  # 已評量次數（決定移動平均是否啟動）
    review_level = models.IntegerField(default=0)  # 間隔複習等級（越高間隔越長）
    last_reviewed = models.DateTimeField(null=True, blank=True)
    review_due = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return (
            f"{self.concept.name}：{self.get_status_display()}"
            f"（{self.mastery:.0%}）"
        )

    def record_result(self, score, misconceptions=None):
        """記錄一次評量結果（Quiz/Feynman 共用），更新掌握度、狀態與複習排程。

        - mastery：第一次評量直接採用分數；之後用移動平均（config 權重）。
        - 間隔複習：表現好升級（拉長間隔）、表現差降級（縮短），算出 review_due。
        - misconceptions：累積聯集。
        """
        score = max(0.0, min(1.0, float(score)))
        if self.assessment_count == 0:
            self.mastery = round(score, 3)
        else:
            self.mastery = round(
                config.EMA_OLD_WEIGHT * self.mastery + config.EMA_NEW_WEIGHT * score, 3
            )
        self.assessment_count += 1

        if misconceptions:
            merged = {m.strip() for m in self.misconceptions if m.strip()}
            merged.update(m.strip() for m in misconceptions if m and m.strip())
            self.misconceptions = sorted(merged)

        if self.mastery >= config.MASTERED_THRESHOLD:
            self.review_level = min(
                self.review_level + 1, len(config.REVIEW_INTERVALS_DAYS) - 1
            )
            self.status = "mastered"
        else:
            if self.mastery < config.WEAK_THRESHOLD:
                self.review_level = max(0, self.review_level - 1)
            self.status = "learning"

        interval = config.REVIEW_INTERVALS_DAYS[self.review_level]
        now = timezone.now()
        self.last_reviewed = now
        self.review_due = now + timedelta(days=interval)
        self.save()


class Exercise(models.Model):
    """從教材（如課本）擷取出的真實習題，供練習用。"""

    document = models.ForeignKey(
        Document, related_name="exercises", on_delete=models.CASCADE
    )
    source_section = models.ForeignKey(
        Section, related_name="exercises", null=True, blank=True,
        on_delete=models.SET_NULL,
    )
    chapter = models.CharField(max_length=128, blank=True)   # 擷取時的原始章節字串
    chapter_label = models.CharField(max_length=32, blank=True, db_index=True)  # 正規化：對應課程章節 如 "Ch3"/"S4"
    number = models.CharField(max_length=64, blank=True)     # 如 "Problem 31"
    kind = models.CharField(max_length=16, default="problem")  # problem / solved
    statement = models.TextField()                            # 題目原文
    solution = models.TextField(blank=True)                   # 書上解答（Solved 才有）
    page = models.IntegerField(null=True, blank=True)
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ["document", "order"]

    def __str__(self) -> str:
        return f"[{self.chapter}] {self.number}"


class Message(models.Model):
    """教學對話的可見訊息記錄（供網頁 UI 顯示歷史）。CLI 模式不一定會用到。"""

    ROLE_CHOICES = [("learner", "學習者"), ("tutor", "老師")]

    # 概念層級對話（Feynman）；Ask 已移除。
    concept = models.ForeignKey(
        Concept, related_name="messages", null=True, blank=True, on_delete=models.CASCADE
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    agent = models.CharField(max_length=20, default="explainer")  # explainer / feynman
    text = models.TextField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "id"]

    def __str__(self) -> str:
        return f"[{self.concept_id}/{self.role}] {self.text[:30]}"
