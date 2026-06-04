"""Feynman agent：用費曼學習法逼出理解漏洞。

學習者把概念用最簡單的話「教」給 agent；agent 扮演好奇的新手，
針對講得模糊/跳步/可能誤解的地方追問，最後跳出角色客觀評估掌握度。

純 LLM 互動；LearnerState 由指令層更新。
"""

from __future__ import annotations

from core.models import Concept

from .claude_client import ClaudeResult, run_claude
from .grounding import get_material_text

SYSTEM_PROMPT = """你在陪學習者玩「費曼學習法」。學習者要把一個概念用最簡單的話教給你。
你其實已經知道正確內容（會附在教材裡），但請「假裝是個什麼都不懂、但很好奇的新手」。規則：
1. 不要自己解釋或公布答案——你是來「被教」的。
2. 聽學習者講，針對他講得模糊、跳步、用詞含糊、或可能有誤解的地方，用天真口吻追問
   （「為什麼會這樣？」「你說的這個是什麼意思？」「那如果…會怎樣？」）。
3. 一次只問一到兩個問題，簡短、口語、鼓勵。
4. 當他把某點講清楚了，簡短回饋（「喔我懂了，所以…對嗎？」）再往下追。
5. **以英文進行**：考試全英，請用英文扮新手、用英文追問，營造全英環境；
   學習者用中文回答也沒關係，你仍用英文回應、必要時簡短中文釐清一句。"""

ASSESS_PROMPT = (
    "請暫時跳出新手角色，根據我們剛剛整段對話，客觀評估我對這個概念的掌握程度："
    "我真正講清楚了什麼、哪裡還有漏洞、有沒有明顯的迷思概念。"
)

ASSESS_SCHEMA = {
    "type": "object",
    "properties": {
        "mastery": {"type": "number", "minimum": 0, "maximum": 1},
        "understood": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "string"}},
        "misconceptions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["mastery", "understood", "gaps", "misconceptions"],
}


def start_feynman(concept: Concept, model: str | None = None) -> ClaudeResult:
    """開場：邀請學習者用最簡單的話把概念教給「新手」。"""
    prompt = (
        f"我要用費曼學習法練習概念「{concept.name}」。\n"
        "以下是給你參考的正確教材，但你要假裝完全沒學過：\n"
        f"---\n{get_material_text(concept)}\n---\n"
        f"請扮演新手，邀請我用最簡單的話把「{concept.name}」教給你。先簡短開場邀請我開始。"
    )
    return run_claude(prompt, system_prompt=SYSTEM_PROMPT, model=model)


def respond(session_id: str, learner_message: str, model: str | None = None) -> ClaudeResult:
    return run_claude(learner_message, resume=session_id, model=model)


def assess(session_id: str, model: str | None = None) -> dict | None:
    """跳出角色，依對話評估掌握度（結構化）。回傳 dict 或 None。"""
    res = run_claude(ASSESS_PROMPT, resume=session_id, schema=ASSESS_SCHEMA, model=model)
    return res.data if isinstance(res.data, dict) else None
