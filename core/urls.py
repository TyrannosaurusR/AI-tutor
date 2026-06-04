from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("course/<str:course>/", views.course, name="course"),
    path("doc/<int:doc_id>/", views.dashboard, name="dashboard"),
    path("doc/<int:doc_id>/progress", views.analyze_progress, name="analyze_progress"),
    path("doc/<int:doc_id>/analyze", views.analyze_start, name="analyze_start"),
    path("doc/<int:doc_id>/exercises", views.exercises_page, name="exercises"),
    path("exercise/<int:exercise_id>/grade", views.exercise_grade, name="exercise_grade"),
    # 章節綜覽（涵蓋全章的單張，閱讀＋紙本主體）
    path("overview/<int:doc_id>/", views.chapter_overview, name="chapter_overview"),
    # 章節深度投影片（逐張閱讀）
    path("slide/<int:concept_id>/", views.slide_detail, name="slide_detail"),
    # 章節快速測驗（跨概念交錯）
    path("test/<int:doc_id>/", views.chapter_test_page, name="chapter_test"),
    path("test/<int:doc_id>/start", views.chapter_test_start, name="chapter_test_start"),
    path("test/<int:doc_id>/grade", views.chapter_test_grade, name="chapter_test_grade"),
    path("quiz/<int:concept_id>/", views.quiz_page, name="quiz"),
    path("quiz/<int:concept_id>/start", views.quiz_start, name="quiz_start"),
    path("quiz/<int:concept_id>/grade", views.quiz_grade, name="quiz_grade"),
    path("feynman/<int:concept_id>/", views.feynman_page, name="feynman"),
    path("feynman/<int:concept_id>/start", views.feynman_start, name="feynman_start"),
    path("feynman/<int:concept_id>/send", views.feynman_send, name="feynman_send"),
    path("feynman/<int:concept_id>/assess", views.feynman_assess, name="feynman_assess"),
]
