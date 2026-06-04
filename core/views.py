import random

from django.db import transaction
from django.db.models import Max, Min
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from core import config, tasks
from core.agents import exercises as exercises_agent
from core.agents import feynman as feynman_agent
from core.agents import quiz as quiz_agent
from core.agents import slides as slides_agent
from core.agents.planner import topological_concepts
from core.models import Concept, Document, Exercise, LearnerState, Message
from core.review import due_states


def _proc_status(doc):
    """這份教材的分析/規劃進度（讀 DB 檢查點，不靠 thread 狀態）。"""
    total = doc.sections.count()
    analyzed = doc.sections.exclude(analysis_json=None).count()
    n_lessons = doc.lessons.count()
    running = tasks.is_running(doc.id)
    if n_lessons > 0 and not running:
        phase = "done"
    elif running:
        phase = "planning" if total and analyzed >= total else "analyzing"
    elif analyzed == 0:
        phase = "idle"
    else:
        phase = "paused"
    return {
        "doc": doc, "total": total, "analyzed": analyzed, "n_lessons": n_lessons,
        "running": running, "phase": phase,
        "pct": int(analyzed / total * 100) if total else 0,
    }


def _progress(doc):
    total = doc.concepts.count()
    mastered = LearnerState.objects.filter(
        concept__document=doc, status="mastered"
    ).count()
    pct = int(mastered / total * 100) if total else 0
    return total, mastered, pct


def home(request):
    grouped: dict[str, list] = {}
    for d in Document.objects.all().order_by("course", "name"):
        grouped.setdefault(d.course or "未分類", []).append(d)

    course_list = []
    for name, docs in grouped.items():
        chapters = [d for d in docs if d.is_chapter]
        if chapters:  # 章節制課程
            total = sum(c.concepts.count() for c in chapters)
            mastered = LearnerState.objects.filter(
                concept__document__in=chapters, status="mastered"
            ).count()
            course_list.append({
                "name": name, "chaptered": True, "n_chapters": len(chapters),
                "total": total, "mastered": mastered,
                "pct": int(mastered / total * 100) if total else 0,
                "ready": total > 0,
            })
        else:  # 舊：單一骨架教材
            spine = next((d for d in docs if d.is_spine), None) or (docs[0] if docs else None)
            total, mastered, pct = _progress(spine) if spine else (0, 0, 0)
            course_list.append({
                "name": name, "chaptered": False, "spine": spine,
                "total": total, "mastered": mastered, "pct": pct,
                "ready": bool(spine and spine.concepts.exists()),
            })
    return render(
        request, "core/home.html",
        {"courses": course_list, "due_count": len(due_states())},
    )


def course(request, course):
    chapters = list(
        Document.objects.filter(course=course, is_chapter=True).order_by("chapter_order")
    )
    if not chapters:
        raise Http404("課程不存在或尚未建立章節")
    rows = []
    for ch in chapters:
        total, mastered, pct = _progress(ch)
        rows.append({
            "ch": ch, "total": total, "mastered": mastered, "pct": pct,
            "n_lessons": ch.lessons.count(), "ready": ch.concepts.exists(),
            "n_supp": Document.objects.filter(
                course=course, chapter_label=ch.chapter_label, is_chapter=False
            ).count(),
        })
    cross = list(Document.objects.filter(course=course, chapter_label=""))
    ex_doc = (
        Document.objects.filter(course=course, exercises__isnull=False).distinct().first()
    )
    return render(request, "core/course.html",
                  {"course": course, "rows": rows, "cross": cross, "ex_doc": ex_doc})


def _chapter_page_hint(doc):
    """用本章課本真題的頁碼範圍，粗估「課本約 pp.X–Y」。"""
    if not doc.chapter_label:
        return ""
    agg = Exercise.objects.filter(
        document__course=doc.course, chapter_label=doc.chapter_label
    ).aggregate(lo=Min("page"), hi=Max("page"))
    return f"課本約 pp.{agg['lo']}–{agg['hi']}" if agg["lo"] and agg["hi"] else ""


def _reading_slides(rows):
    """章節閱讀清單：若某概念的深度投影片明顯主導（字數 >= UMBRELLA_RATIO × 其餘中位數，
    視為涵蓋全章的綜覽）→ 只顯示它；否則全部顯示。其餘概念仍保留作測驗/Feynman/複習。
    config.UMBRELLA_RATIO 設 0 可關閉收合。"""
    if config.UMBRELLA_RATIO <= 0 or len(rows) < 3:
        return rows
    sized = [
        ((len((r["c"].deep_slide or {}).get("content_md", "")) if r["c"].deep_slide else 0), r)
        for r in rows
    ]
    nonzero = sorted((s for s, _ in sized if s > 0), reverse=True)
    if len(nonzero) < 3:
        return rows
    top, rest = nonzero[0], nonzero[1:]
    m = len(rest)
    med = rest[m // 2] if m % 2 else (rest[m // 2 - 1] + rest[m // 2]) / 2
    if med and top >= config.UMBRELLA_RATIO * med:
        return [max(sized, key=lambda x: x[0])[1]]
    return rows


def dashboard(request, doc_id):
    """章節 = 深度投影片清單 + Test/Feynman/弱點複習；非章節維持舊 lessons 顯示。"""
    doc = get_object_or_404(Document, pk=doc_id)
    total, mastered, pct = _progress(doc)
    ctx = {"doc": doc, "total": total, "mastered": mastered, "pct": pct,
           "status": _proc_status(doc)}

    if doc.is_chapter:
        slide_rows = []
        for c in topological_concepts(doc):
            st = getattr(c, "state", None)
            slide_rows.append({
                "c": c, "state": st,
                "pct": int(st.mastery * 100) if st else 0,
                "mastered": bool(st and st.status == "mastered"),
                "has_slide": bool(c.deep_slide),
            })
        due_ids = {s.concept_id for s in due_states(doc=doc)}
        ctx.update({
            "slides": slide_rows,                      # 全部概念（細項清單 / 無綜覽時用）
            "reading": _reading_slides(slide_rows),    # 收合後（無綜覽時的主清單）
            "sources": list(Document.objects.filter(
                course=doc.course, chapter_label=doc.chapter_label).exclude(id=doc.id)),
            "chapter_ex_count": (Exercise.objects.filter(
                document__course=doc.course, chapter_label=doc.chapter_label).count()
                if doc.chapter_label else 0),
            "weak": [x for x in slide_rows
                     if x["state"] and x["state"].mastery < config.MASTERED_THRESHOLD],
            "due": [x for x in slide_rows if x["c"].id in due_ids],
            "page_hint": _chapter_page_hint(doc),
        })
    else:  # 舊：單一骨架教材，沿用 lessons 顯示
        lessons = []
        for lesson in doc.lessons.all():
            cs = []
            for c in lesson.concepts.all():
                st = getattr(c, "state", None)
                cs.append({"c": c, "state": st,
                           "pct": int(st.mastery * 100) if st else 0,
                           "status_label": st.get_status_display() if st else "未開始"})
            lessons.append({"lesson": lesson, "concepts": cs})
        ctx.update({
            "lessons": lessons,
            "sources": (list(Document.objects.filter(course=doc.course).exclude(id=doc.id))
                        if doc.course else []),
            "ex_doc": (Document.objects.filter(
                course=doc.course, exercises__isnull=False).distinct().first()
                if doc.course else None),
        })
    return render(request, "core/dashboard.html", ctx)


def chapter_overview(request, doc_id):
    """整章綜覽深度投影片（章節閱讀＋紙本主體）；重用 slide_detail.html，concept=None。"""
    doc = get_object_or_404(Document, pk=doc_id)
    ov = doc.chapter_overview or {
        "title": (f"{doc.chapter_label} {doc.chapter_title or ''}".strip() + " 綜覽"),
        "content_md": "（本章綜覽尚未生成，稍候再回來。）",
    }
    return render(request, "core/slide_detail.html", {
        "doc": doc, "slide": ov, "concept": None,
        "prev_id": None, "next_id": None, "state": None,
    })


def analyze_progress(request, doc_id):
    """HTMX 輪詢端點：回傳分析/規劃進度條片段。"""
    doc = get_object_or_404(Document, pk=doc_id)
    return render(request, "core/_progress.html", {"status": _proc_status(doc)})


@require_POST
def analyze_start(request, doc_id):
    """HTMX：在背景啟動分析+規劃（已完成則不重跑）。"""
    doc = get_object_or_404(Document, pk=doc_id)
    status = _proc_status(doc)
    if status["phase"] in ("idle", "paused"):
        tasks.start_processing(doc.id)
    return render(request, "core/_progress.html", {"status": _proc_status(doc)})


# ---------- 章節深度投影片（逐張閱讀）----------

def slide_detail(request, concept_id):
    """渲染一張深度投影片：標題、頁碼、嵌入圖、Markdown 內容（含 LaTeX）、Prev/Next。

    Lazy 生成：若 Concept.deep_slide 尚未建立則即時呼叫 build_slide 並快取。
    Prev/Next 走 topological_concepts(doc) 的相鄰節點。
    """
    concept = get_object_or_404(Concept, pk=concept_id)
    slide = slides_agent.ensure_slide(concept)
    ordered = topological_concepts(concept.document)
    ids = [c.id for c in ordered]
    try:
        idx = ids.index(concept.id)
    except ValueError:
        idx = -1
    prev_id = ids[idx - 1] if idx > 0 else None
    next_id = ids[idx + 1] if 0 <= idx < len(ids) - 1 else None
    state = getattr(concept, "state", None)
    return render(request, "core/slide_detail.html", {
        "concept": concept, "slide": slide, "doc": concept.document,
        "prev_id": prev_id, "next_id": next_id, "state": state,
    })


# ---------- 章節快速測驗（跨概念交錯抽題）----------

def chapter_test_page(request, doc_id):
    doc = get_object_or_404(Document, pk=doc_id)
    return render(request, "core/chapter_test.html", {"doc": doc})


@require_POST
def chapter_test_start(request, doc_id):
    """從本章各概念的題庫抽題、交錯成一份測驗（瞬間、免 LLM）。"""
    doc = get_object_or_404(Document, pk=doc_id)
    per = config.CHAPTER_TEST_PER_CONCEPT
    buckets = []
    for c in topological_concepts(doc):
        bank = c.quiz_bank or []
        if not bank:
            continue
        picks = random.sample(bank, min(per, len(bank)))
        buckets.append([{**q, "concept_id": c.id} for q in picks])
    interleaved = []
    depth = 0
    while buckets and len(interleaved) < config.CHAPTER_TEST_N:
        advanced = False
        for b in buckets:
            if depth < len(b):
                interleaved.append(b[depth])
                advanced = True
                if len(interleaved) >= config.CHAPTER_TEST_N:
                    break
        if not advanced:
            break
        depth += 1
    request.session[f"chtest_{doc_id}"] = interleaved
    request.session.modified = True
    return render(request, "core/_chapter_test_form.html",
                  {"doc": doc, "questions": interleaved})


@require_POST
def chapter_test_grade(request, doc_id):
    """確定性批改（比對選項），逐概念更新掌握度+複習排程。"""
    doc = get_object_or_404(Document, pk=doc_id)
    questions = request.session.get(f"chtest_{doc_id}") or []
    results, n_correct = [], 0
    by_concept: dict[int, list] = {}
    for i, q in enumerate(questions):
        try:
            choice = int(request.POST.get(f"q_{i}"))
        except (TypeError, ValueError):
            choice = -1
        correct = choice == q.get("answer_index")
        n_correct += int(correct)
        results.append({"q": q, "choice": choice, "correct": correct})
        by_concept.setdefault(q.get("concept_id"), []).append(1.0 if correct else 0.0)
    updates = []
    with transaction.atomic():
        for cid, scores in by_concept.items():
            if not cid:
                continue
            state, _ = LearnerState.objects.get_or_create(concept_id=cid)
            state.record_result(sum(scores) / len(scores))
            updates.append({"name": state.concept.name, "pct": int(state.mastery * 100),
                            "status": state.get_status_display()})
    request.session.pop(f"chtest_{doc_id}", None)
    request.session.modified = True
    return render(request, "core/_chapter_test_result.html",
                  {"doc": doc, "results": results, "n_correct": n_correct,
                   "total": len(questions), "updates": updates})


# ---------- 網頁測驗（Quiz）----------

def quiz_page(request, concept_id):
    concept = get_object_or_404(Concept, pk=concept_id)
    return render(request, "core/quiz.html", {"concept": concept})


@require_POST
def quiz_start(request, concept_id):
    """HTMX：出題（LLM），題目存 session，回傳作答表單。"""
    concept = get_object_or_404(Concept, pk=concept_id)
    questions = quiz_agent.generate_quiz(concept, config.QUIZ_DEFAULT_N)
    request.session[f"quiz_{concept_id}"] = questions
    request.session.modified = True
    return render(
        request, "core/_quiz_form.html",
        {"concept": concept, "questions": questions},
    )


@require_POST
def quiz_grade(request, concept_id):
    """HTMX：MCQ 確定性批改（比對選項，不用 LLM）、更新掌握度，回傳結果。"""
    concept = get_object_or_404(Concept, pk=concept_id)
    questions = request.session.get(f"quiz_{concept_id}") or []
    results, n_correct = [], 0
    for i, q in enumerate(questions):
        try:
            choice = int(request.POST.get(f"q_{i}"))
        except (TypeError, ValueError):
            choice = -1
        correct = choice == q.get("answer_index")
        n_correct += int(correct)
        results.append({"q": q, "choice": choice, "correct": correct})
    avg = n_correct / len(questions) if questions else 0.0
    state, _ = LearnerState.objects.get_or_create(concept=concept)
    state.record_result(avg)
    request.session.pop(f"quiz_{concept_id}", None)
    request.session.modified = True
    return render(
        request, "core/_quiz_result.html",
        {"concept": concept, "results": results, "n_correct": n_correct,
         "total": len(questions), "state": state},
    )


# ---------- 網頁費曼（Feynman）----------
# 角色相反：人類當老師、AI 當新手。session 暫存 feynman 對話的 session_id。

def _fey_sid_key(cid):
    return f"fey_sid_{cid}"


def feynman_page(request, concept_id):
    concept = get_object_or_404(Concept, pk=concept_id)
    msgs = concept.messages.filter(agent="feynman")
    return render(request, "core/feynman.html", {"concept": concept, "messages": msgs})


@require_POST
def feynman_start(request, concept_id):
    concept = get_object_or_404(Concept, pk=concept_id)
    new = []
    if not concept.messages.filter(agent="feynman").exists():
        res = feynman_agent.start_feynman(concept)
        request.session[_fey_sid_key(concept_id)] = res.session_id or ""
        request.session.modified = True
        new = [Message.objects.create(
            concept=concept, role="tutor", agent="feynman", text=res.text)]
    return render(request, "core/_fey_messages.html", {"messages": new})


@require_POST
def feynman_send(request, concept_id):
    concept = get_object_or_404(Concept, pk=concept_id)
    text = (request.POST.get("text") or "").strip()
    if not text:
        return render(request, "core/_fey_messages.html", {"messages": []})
    learner_msg = Message.objects.create(
        concept=concept, role="learner", agent="feynman", text=text)
    sid = request.session.get(_fey_sid_key(concept_id)) or ""
    if not sid:
        res0 = feynman_agent.start_feynman(concept)
        sid = res0.session_id or ""
    res = feynman_agent.respond(sid, text)
    request.session[_fey_sid_key(concept_id)] = res.session_id or sid
    request.session.modified = True
    tutor_msg = Message.objects.create(
        concept=concept, role="tutor", agent="feynman", text=res.text)
    return render(request, "core/_fey_messages.html",
                  {"messages": [learner_msg, tutor_msg]})


# ---------- 課本習題練習 ----------

def exercises_page(request, doc_id):
    doc = get_object_or_404(Document, pk=doc_id)
    if doc.is_chapter:  # 章節：顯示本章的課本真題（不分組）
        exs = list(Exercise.objects.filter(
            document__course=doc.course, chapter_label=doc.chapter_label
        ).order_by("order"))
        chapters = [{"name": f"{doc.chapter_label} {doc.chapter_title}", "items": exs}] if exs else []
        total = len(exs)
    else:  # 整本（如課本）：依章分組
        by_chapter: dict[str, list] = {}
        for ex in doc.exercises.all().order_by("chapter_label", "order"):
            by_chapter.setdefault(ex.chapter_label or ex.chapter or "其他", []).append(ex)
        chapters = [{"name": k, "items": v} for k, v in sorted(by_chapter.items())]
        total = doc.exercises.count()
    return render(request, "core/exercises.html",
                  {"doc": doc, "chapters": chapters, "total": total})


@require_POST
def exercise_grade(request, exercise_id):
    ex = get_object_or_404(Exercise, pk=exercise_id)
    ans = (request.POST.get("text") or "").strip()
    if not ans:
        return render(request, "core/_exercise_result.html", {"ex": ex, "result": None})
    result = exercises_agent.grade_exercise(ex, ans)
    return render(request, "core/_exercise_result.html", {"ex": ex, "result": result})


@require_POST
def feynman_assess(request, concept_id):
    """跳出角色評估，更新掌握度。"""
    concept = get_object_or_404(Concept, pk=concept_id)
    sid = request.session.get(_fey_sid_key(concept_id)) or ""
    result = feynman_agent.assess(sid) if sid else None
    if result:
        state, _ = LearnerState.objects.get_or_create(concept=concept)
        state.record_result(result.get("mastery", 0), result.get("misconceptions"))
    else:
        state = LearnerState.objects.filter(concept=concept).first()
    return render(request, "core/_fey_assess.html",
                  {"concept": concept, "result": result, "state": state})
