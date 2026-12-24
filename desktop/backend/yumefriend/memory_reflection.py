from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from openai import AsyncOpenAI

from yumefriend import episodes
from yumefriend.core import CoreClient

REFLECTION_POLL_SECONDS = 30
REFLECTION_IDLE_SECONDS = 5 * 60
REFLECTION_MAX_MESSAGES = 80
REFLECTION_MIN_MESSAGES = 4

REFLECTION_SYSTEM = """你在帮一个 AI 朋友整理刚才和 TA 的对话。
你不是在写摘要；你是在形成她真正会带进下一次对话的“经历”和“理解”。

只输出一个 JSON 对象，不要 markdown 代码围栏、不要解释、不要正文：
{
  "episodes": [
    {"summary":"发生了什么（带情境，不要逐句摘要）","meaning":"这对她/你们意味着什么","tone":"情绪底色","unresolved":"还挂着什么（可空）","importance":0.6,"confidence":0.8,"evidence":["对话里的短引文"],"source_message_ids":["消息 id"]}
  ],
  "insights": [
    {"summary":"关于 TA 或你们关系的一条理解","meaning":"为什么这么判断","confidence":0.6,"evidence":["短引文"],"source_message_ids":["消息 id"]}
  ],
  "corrections": [
    {"summary":"我上次误解了什么；TA 怎么纠正的","meaning":"下次应该怎么改","confidence":0.8,"evidence":["短引文"],"source_message_ids":["消息 id"]}
  ],
  "state_delta": {
    "energy": 0.55,
    "intent":"靠近/逗/哄/观察/沉默/问清楚/躲开",
    "inner_note":"她私下的第一人称短句",
    "relationship_note":"她此刻对你们关系的感受",
    "open_loops_add":["还没说完/没解决的事"],
    "open_loops_resolve":["已经放下的事"]
  }
}

规则：
· 只写真实发生过的事；没有证据就不要写。
· evidence 用对话里的短引文；source_message_ids 用给你的消息 id。
· 不确定的写低 confidence；宁可少写，也不要编。
· 不要写“用户是一个敏感的人”这种标签；写具体行为/情境。
· 不要重复已经记过的内容。
· 没有 episodes/insights/corrections 时给空数组。"""

def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.rstrip().endswith("```"):
            raw = raw.rstrip()[:-3].rstrip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload, _ = json.JSONDecoder().raw_decode(raw)
    if not isinstance(payload, dict):
        raise TypeError("反思输出必须是 JSON 对象")
    return payload


def _state_note(state: dict[str, Any]) -> str:
    labels = {
        "affect_json": "情绪",
        "energy": "精力",
        "concerns_json": "在意的事",
        "intent": "意图",
        "inner_note": "内心备注",
        "relationship_note": "关系状态",
        "open_loops_json": "没结束的话题",
        "active_thread": "当前主话题",
    }
    return "\n".join(
        f"- {label}: {state.get(key)}"
        for key, label in labels.items()
        if state.get(key) not in (None, "", "[]", "{}")
    )


def build_reflection_messages(
    state: dict[str, Any],
    messages: list[dict[str, Any]],
    known: list[str],
) -> list[dict[str, str]]:
    transcript = "\n".join(
        f"[id={item.get('id')}] {'TA' if item.get('role') == 'user' else '你'}：{item.get('content', '')}"
        for item in messages
    )
    known_text = "\n".join(f"- {item}" for item in known[:20]) or "（还没有）"
    return [
        {"role": "system", "content": REFLECTION_SYSTEM},
        {
            "role": "user",
            "content": (
                f"【当前状态】\n{_state_note(state) or '（无）'}\n\n"
                f"【已经记过的（不要重复）】\n{known_text}\n\n"
                f"【刚才的对话】\n{transcript}"
            ),
        },
    ]


async def _complete(config: Any, messages: list[dict[str, str]]) -> str:
    client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
    try:
        response = await client.chat.completions.create(
            model=config.model,
            messages=messages,
            temperature=0.2,
        )
        return (response.choices[0].message.content or "").strip()
    finally:
        await client.close()


async def _apply_state_delta(
    core: CoreClient,
    state: dict[str, Any],
    delta: dict[str, Any],
    occurred_at: str,
) -> dict[str, Any]:
    patch: dict[str, Any] = {
        "friend_id": state["friend_id"],
        "last_reflection_at": occurred_at,
    }
    if isinstance(delta.get("energy"), (int, float)):
        patch["energy"] = max(0.0, min(1.0, float(delta["energy"])))
    for key in ("intent", "inner_note", "relationship_note"):
        value = delta.get(key)
        if isinstance(value, str) and value.strip():
            patch[key] = value.strip()
    try:
        loops = json.loads(state.get("open_loops_json") or "[]")
        if not isinstance(loops, list):
            loops = []
    except json.JSONDecodeError:
        loops = []
    for item in delta.get("open_loops_add") or []:
        text = str(item or "").strip()
        if text and text not in loops:
            loops.append(text)
    for item in delta.get("open_loops_resolve") or []:
        text = str(item or "").strip()
        if text in loops:
            loops.remove(text)
    if "open_loops_add" in delta or "open_loops_resolve" in delta:
        patch["open_loops_json"] = json.dumps(loops, ensure_ascii=False)
    await core.write("friend", "friend_states", "update", patch)
    return patch


async def run_for_friend(
    core: CoreClient,
    friend: dict[str, Any],
    config: Any,
    *,
    now: datetime | None = None,
    idle_seconds: int = REFLECTION_IDLE_SECONDS,
    complete: Callable[[Any, list[dict[str, str]]], Awaitable[str]] | None = None,
) -> dict[str, int]:
    now = now or datetime.now(UTC)
    friend_id = friend["id"]
    state_result = await core.read(
        "friend",
        "friend_states",
        filter={"friend_id": friend_id},
        limit=1,
    )
    state = (state_result.get("items") or [{}])[0]
    if not state:
        return {"scanned": 0, "episodes": 0, "insights": 0, "corrections": 0}
    watermark = state.get("last_reflection_at")
    result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=1_000_000,
    )
    messages = sorted(
        [
            item
            for item in result.get("items", [])
            if item.get("role") in {"user", "assistant"} and (item.get("content") or "").strip()
        ],
        key=lambda item: (item.get("created_at") or "", item.get("id") or ""),
    )
    if not messages:
        return {"scanned": 0, "episodes": 0, "insights": 0, "corrections": 0}
    last = messages[-1]
    last_at = _parse_time(last.get("created_at"))
    if last_at is None or (now - last_at).total_seconds() < idle_seconds:
        return {"scanned": 0, "episodes": 0, "insights": 0, "corrections": 0}
    watermark_at = _parse_time(watermark)
    if watermark_at is not None and last_at <= watermark_at:
        return {"scanned": 0, "episodes": 0, "insights": 0, "corrections": 0}
    selected = (
        [item for item in messages if item.get("created_at", "") > watermark]
        if watermark
        else messages[-REFLECTION_MAX_MESSAGES:]
    )[:REFLECTION_MAX_MESSAGES]
    if len(selected) < REFLECTION_MIN_MESSAGES:
        return {"scanned": len(selected), "episodes": 0, "insights": 0, "corrections": 0}
    known = [item.get("summary", "") for item in await episodes.list_recent(core, friend_id, limit=20)]
    prompt = build_reflection_messages(state, selected, known)
    payload = _json(await (complete or _complete)(config, prompt))
    occurred_at = selected[-1]["created_at"]
    counts = {"episodes": 0, "insights": 0, "corrections": 0}
    for kind, field in (
        ("episode", "episodes"),
        ("insight", "insights"),
        ("correction", "corrections"),
    ):
        items = payload.get(field)
        if not isinstance(items, list):
            continue
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            try:
                await episodes.save(
                    core,
                    friend_id,
                    kind=kind,
                    summary=str(item.get("summary") or ""),
                    meaning=str(item.get("meaning") or ""),
                    tone=str(item.get("tone") or ""),
                    unresolved=str(item.get("unresolved") or ""),
                    importance=float(item.get("importance") or (0.7 if kind != "episode" else 0.5)),
                    confidence=float(item.get("confidence") or 0.5),
                    evidence=item.get("evidence") or [],
                    source_message_ids=item.get("source_message_ids") or [],
                    occurred_at=occurred_at,
                )
                counts[field] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("反思条目写入失败（{}）：{}", kind, exc)
    delta = payload.get("state_delta")
    if isinstance(delta, dict):
        await _apply_state_delta(core, state, delta, occurred_at)
    else:
        await core.write(
            "friend",
            "friend_states",
            "update",
            {"friend_id": friend_id, "last_reflection_at": occurred_at},
        )
    return {"scanned": len(selected), **counts}


async def tick(
    core: CoreClient,
    *,
    config: Any | None = None,
    now: datetime | None = None,
    complete: Callable[[Any, list[dict[str, str]]], Awaitable[str]] | None = None,
) -> int:
    if config is None:
        from yumefriend.chat import load_model_config

        config = await load_model_config(core)
    if config is None:
        return 0
    friends = await core.read_all("friend", "friends", limit=500)
    handled = 0
    for friend in friends.get("items", []):
        try:
            stats = await run_for_friend(
                core,
                friend,
                config,
                now=now,
                complete=complete,
            )
            if stats["scanned"]:
                handled += 1
                logger.info(
                    "停歇反思：朋友={} 看了 {} 条，情节 {} / 理解 {} / 纠正 {}",
                    friend.get("name", friend["id"]),
                    stats["scanned"],
                    stats["episodes"],
                    stats["insights"],
                    stats["corrections"],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("停歇反思失败（下轮重试）: {}", exc)
    return handled


async def loop(core: CoreClient) -> None:
    while True:
        try:
            await tick(core)
        except Exception:  # noqa: BLE001
            logger.exception("停歇反思检查失败")
        await asyncio.sleep(REFLECTION_POLL_SECONDS)
