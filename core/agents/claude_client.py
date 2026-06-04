"""把本機 `claude` CLI（無頭模式）封裝成可在程式中呼叫的函式。

設計藍圖「路 B」：不用 claude-agent-sdk（它要 API key），改直接 subprocess
呼叫 `claude -p`。這支 binary 就是 `claude login` 登入的那支，沿用訂閱認證，
零額外付費。整個專案對 LLM 的呼叫都集中在這個檔，CLI 改版時只需改這裡。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass

from core import config


class ClaudeNotFound(RuntimeError):
    """PATH 上找不到 claude CLI。"""


class ClaudeCallError(RuntimeError):
    """claude 回傳非零或輸出無法解析。"""


@dataclass
class ClaudeResult:
    text: str  # 模型回覆的文字（schema 模式下為原始 JSON 字串）
    data: dict | list | None  # schema 模式下解析後的物件，否則 None
    session_id: str | None
    raw: dict  # claude --output-format json 的完整回傳


def _resolve_claude() -> list[str]:
    """回傳能執行 claude 的命令前綴。Windows 上常是 .cmd，需透過 cmd /c。"""
    path = shutil.which("claude")
    if not path:
        raise ClaudeNotFound(
            "PATH 上找不到 `claude`。請先安裝 Claude Code 並 `claude login`。"
        )
    if path.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", path]
    return [path]


def run_claude(
    prompt: str,
    *,
    system_prompt: str | None = None,
    schema: dict | None = None,
    resume: str | None = None,
    add_dir: str | None = None,
    model: str | None = None,
    timeout: int = 300,
    max_retries: int = 2,
    retry_wait: int = 4,
) -> ClaudeResult:
    """呼叫一次 `claude -p`。

    prompt        使用者訊息（透過 stdin 傳入，避免命令列長度/跳脫問題）。
    system_prompt 此 agent 的人設，對應 --append-system-prompt。
    schema        若提供，用 --json-schema 強制結構化輸出，並解析進 .data。
    resume        延續先前 session 的 id（--resume），維持教學上下文。
    add_dir       額外允許 claude 讀取的目錄（例如教材資料夾）。
    model         覆寫模型（如 'sonnet' / 'opus'）。
    """
    cmd = _resolve_claude() + ["-p", "--output-format", "json"]
    if system_prompt:
        cmd += ["--append-system-prompt", system_prompt]
    if schema is not None:
        cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
    if resume:
        cmd += ["--resume", resume]
    if add_dir:
        cmd += ["--add-dir", add_dir]
    model = model or config.DEFAULT_MODEL  # 未指定則用專案預設
    if model:
        cmd += ["--model", model]

    # 重試：claude CLI 偶發瞬斷（socket closed、逾時、過載）會回非零或 is_error。
    # 退避重試幾次，避免長批次（如整本書 analyze）被單次瞬斷整個中斷。
    raw = None
    last_error = ""
    for attempt in range(max_retries + 1):
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
            )
        except FileNotFoundError as e:
            raise ClaudeNotFound(str(e)) from e  # 永久性錯誤，不重試
        except subprocess.TimeoutExpired:
            last_error = f"逾時（{timeout}s）"
            proc = None

        if proc is not None and proc.returncode == 0:
            try:
                parsed = json.loads(proc.stdout)
            except json.JSONDecodeError as e:
                last_error = f"無法解析 JSON：{e}\n{proc.stdout[:400]}"
            else:
                if parsed.get("is_error"):
                    last_error = f"claude 回報錯誤：{parsed.get('result')}"
                else:
                    raw = parsed
                    break
        elif proc is not None:
            last_error = (
                f"claude 回傳 {proc.returncode}\nstderr:\n{proc.stderr}\n"
                f"stdout:\n{proc.stdout[:400]}"
            )

        if attempt < max_retries:
            time.sleep(retry_wait * (attempt + 1))  # 4s、8s…

    if raw is None:
        raise ClaudeCallError(f"重試 {max_retries} 次後仍失敗：{last_error}")

    text = raw.get("result", "")
    # --json-schema 模式下，已驗證的結構化結果放在 raw["structured_output"]，
    # 而 result 仍是對話文字。若該欄位缺漏（舊版/未產生），退而解析 text。
    data = None
    if schema is not None:
        data = raw.get("structured_output")
        if data is None and isinstance(text, str):
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None

    return ClaudeResult(
        text=text,
        data=data,
        session_id=raw.get("session_id"),
        raw=raw,
    )
