"""可重用的教學「階段」函式：講解 / 費曼 / 測驗，以及把它們串起來的 learn_session。

設計成接收 write(輸出一行) 與 read(prompt→字串) 兩個函式，
所以同一套邏輯可被 CLI 指令使用，也能注入假 read 做非互動測試。
read 回傳 None 代表中止（EOF/Ctrl-C）。
"""

from __future__ import annotations

from collections.abc import Callable

from django.utils import timezone

from core import config
from core.agents import feynman as feynman_agent
from core.agents import quiz as quiz_agent
from core.agents.explainer import respond as explain_respond
from core.agents.explainer import start_concept
from core.models import Concept, LearnerState

QUIT = {"/quit", "/q"}
NEXT = {"/next", "/n"}
DONE = {"/done", "/d"}
MASTER = {"/mastered", "/m"}
SKIP = {"/skip", "/s"}

Write = Callable[[str], object]
Read = Callable[[str], "str | None"]


def _read(read: Read, prompt: str) -> str | None:
    try:
        val = read(prompt)
    except (EOFError, KeyboardInterrupt):
        return None
    return val


def explain_phase(
    concept: Concept, state: LearnerState, *, write: Write, read: Read,
    model: str | None = None, restart: bool = False,
) -> str:
    """蘇格拉底式講解迴圈。回傳 'next'（完成/略過）或 'quit'（中止）。"""
    write(f"\n========== 講解：{concept.name} ==========")
    if restart:
        state.session_id = ""
    if state.session_id:
        try:
            res = explain_respond(state.session_id, "我們接續上次的進度繼續。", model)
        except Exception:
            res = start_concept(concept, model)
    else:
        res = start_concept(concept, model)
    state.status = "learning"
    state.session_id = res.session_id or ""
    state.last_reviewed = timezone.now()
    state.save()
    write(f"\n老師 > {res.text}\n")

    while True:
        user = _read(read, "你 > ")
        if user is None:
            return "quit"
        user = user.strip()
        if not user:
            continue
        if user in QUIT:
            return "quit"
        if user in NEXT or user in DONE:
            return "next"
        if user in MASTER:
            state.record_result(config.MASTERED_THRESHOLD)
            write("（已標記為掌握。）")
            return "next"
        res = explain_respond(state.session_id, user, model)
        if res.session_id:
            state.session_id = res.session_id
            state.save(update_fields=["session_id", "updated_at"])
        write(f"\n老師 > {res.text}\n")


def _show_feynman(write: Write, r: dict) -> None:
    write(f"\n掌握度估計：{r.get('mastery', 0):.0%}")
    for label, key, mark in (("講清楚了", "understood", "✓"),
                             ("還有漏洞", "gaps", "!"),
                             ("迷思概念", "misconceptions", "✗")):
        items = r.get(key) or []
        if items:
            write(f"{label}：")
            for x in items:
                write(f"  {mark} {x}")


def feynman_phase(
    concept: Concept, state: LearnerState, *, write: Write, read: Read,
    model: str | None = None,
) -> str:
    write(f"\n===== 費曼：{concept.name}（用最簡單的話講給 AI 新手聽，/done 結束）=====")
    res = feynman_agent.start_feynman(concept, model)
    sid = res.session_id
    write(f"\n新手 > {res.text}\n")

    while True:
        user = _read(read, "你（老師）> ")
        if user is None:
            return "quit"
        user = user.strip()
        if not user:
            continue
        if user in QUIT:
            return "quit"
        if user in DONE or user in NEXT:
            break
        res = feynman_agent.respond(sid, user, model)
        sid = res.session_id or sid
        write(f"\n新手 > {res.text}\n")

    write("\n評估中…")
    a = feynman_agent.assess(sid, model)
    if a:
        _show_feynman(write, a)
        state.record_result(a.get("mastery", 0), a.get("misconceptions"))
        write(f"\n已更新掌握度：{state.mastery:.0%}（{state.get_status_display()}）")
    else:
        write("（評估失敗。）")
    return "next"


def quiz_phase(
    concept: Concept, state: LearnerState, *, write: Write, read: Read,
    model: str | None = None, n: int = config.QUIZ_DEFAULT_N,
) -> str:
    write(f"\n===== 測驗：{concept.name}（單選題）=====")
    write("出題中…")
    questions = quiz_agent.generate_quiz(concept, n, model)
    if not questions:
        write("出題失敗。")
        return "next"

    scores: list[float] = []
    for i, q in enumerate(questions, 1):
        write(f"\n第 {i} 題（{q.get('type', '')}）：{q['question']}")
        for j, opt in enumerate(q["options"]):
            write(f"  {j + 1}. {opt}")
        ans = _read(read, "你的選擇 (1-4) > ")
        if ans is None:
            return "quit"
        ans = ans.strip()
        if ans in QUIT:
            return "quit"
        try:
            choice = int(ans) - 1
        except ValueError:
            choice = -1
        correct = choice == q["answer_index"]
        scores.append(1.0 if correct else 0.0)
        write("　✓ 答對！" if correct else f"　✗ 答錯，正解是 {q['answer_index'] + 1}")
        write(f"　說明：{q.get('explanation', '')}")

    avg = sum(scores) / len(scores) if scores else 0.0
    state.record_result(avg)
    write(
        f"\n答對 {scores.count(1.0)}/{len(scores)} → 掌握度 {state.mastery:.0%}"
        f"（{state.get_status_display()}）"
    )
    return "next"


def learn_session(
    concepts: list[Concept], *, write: Write, read: Read,
    model: str | None = None, n: int = config.QUIZ_DEFAULT_N,
) -> None:
    """Orchestrator：對每個概念依序跑 講解 → 費曼 → 測驗，任一階段中止則結束。"""
    total = len(concepts)
    for idx, concept in enumerate(concepts, 1):
        state, _ = LearnerState.objects.get_or_create(concept=concept)
        write(f"\n##### 概念 {idx}/{total}：{concept.name} #####")
        for phase in (explain_phase, feynman_phase, quiz_phase):
            if phase(concept, state, write=write, read=read, model=model) == "quit":
                write("\n（已儲存進度，先到這。）")
                return
        write(f"\n✓ 概念「{concept.name}」走完一輪，掌握度 {state.mastery:.0%}")
    write("\n所有概念都跑完了！可用 review 安排複習。")
