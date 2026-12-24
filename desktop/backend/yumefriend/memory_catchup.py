from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from openai import AsyncOpenAI

from yumefriend import memory as memory_service
from yumefriend.core import CoreClient

CATCHUP_POLL_SECONDS = 30
CATCHUP_IDLE_SECONDS = 5 * 60
CATCHUP_MAX_MESSAGES = 60
CATCHUP_MAX_WRITES = 10
CATCHUP_KNOWN_LIMIT = 80


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def build_extraction_messages(
    messages: list[dict[str, Any]],
    known: list[str],
) -> list[dict[str, str]]:
    dialogue = "\n".join(
        f"{'用户' if item.get('role') == 'user' else '朋友'}：{item.get('content', '')}"
        for item in messages
    )
    known_text = "\n".join(f"- {item}" for item in known[:CATCHUP_KNOWN_LIMIT]) or "（无）"
    system = (
        "从对话里提取值得记住的事实、偏好、计划或约定。"
        "只返回 JSON 数组，每项格式 "
        '{"content":"...","layer":"pinned|permanent|long_term|short_term","importance":0.5}。'
        "没有可记的就返回 []。不要编造。\n\n"
        + memory_service.LAYER_DECISION_RULES
        + "\n\n【它已经记过这些了，不要重复输出】\n"
        + known_text
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "[对话开始]\n" + dialogue + "\n[对话结束]"},
    ]


def parse_extraction(text: str) -> list[dict[str, Any]]:
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end < start:
        return []
    value = json.loads(text[start : end + 1])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


async def _complete(config: Any, messages: list[dict[str, str]]) -> str:
    client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
    try:
        response = await client.chat.completions.create(
            model=config.model,
            messages=messages,
            temperature=0.3,
        )
        return (response.choices[0].message.content or "").strip()
    finally:
        await client.close()


async def run_for_friend(
    core: CoreClient,
    friend: dict[str, Any],
    config: Any,
    *,
    now: datetime | None = None,
    idle_seconds: int = CATCHUP_IDLE_SECONDS,
    complete: Callable[[Any, list[dict[str, str]]], Awaitable[str]] | None = None,
) -> dict[str, int]:
    now = now or datetime.now(UTC)
    friend_id = friend["id"]
    states = await core.read(
        "friend",
        "friend_states",
        filter={"friend_id": friend_id},
        limit=1,
    )
    state = (states.get("items") or [{}])[0]
    watermark = state.get("last_catchup_at")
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
        return {"scanned": 0, "saved": 0, "merged": 0}
    last = messages[-1]
    last_at = _parse_time(last.get("created_at"))
    if last_at is None or (now - last_at).total_seconds() < idle_seconds:
        return {"scanned": 0, "saved": 0, "merged": 0}
    watermark_at = _parse_time(watermark)
    if watermark_at is not None and last_at <= watermark_at:
        return {"scanned": 0, "saved": 0, "merged": 0}
    if watermark:
        selected = [item for item in messages if item.get("created_at", "") > watermark]
    else:
        selected = messages[-CATCHUP_MAX_MESSAGES:]
    selected = selected[:CATCHUP_MAX_MESSAGES]
    if not selected:
        return {"scanned": 0, "saved": 0, "merged": 0}

    known = [item.get("content", "") for item in await memory_service.list_alive(core, friend_id)]
    prompt = build_extraction_messages(selected, known)
    text = await (complete or _complete)(config, prompt)
    saved = 0
    merged = 0
    for item in parse_extraction(text)[:CATCHUP_MAX_WRITES]:
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        layer = str(item.get("layer") or "long_term")
        if layer not in memory_service.VALID_LAYERS:
            layer = "long_term"
        try:
            importance = float(item.get("importance", 0.5))
        except (TypeError, ValueError):
            importance = 0.5
        _, was_merged = await memory_service.save(
            core,
            "agent",
            friend_id,
            content=content,
            tag="normal",
            layer=layer,
            importance=importance,
        )
        saved += 1
        if was_merged:
            merged += 1
    await core.write(
        "friend",
        "friend_states",
        "update",
        {"friend_id": friend_id, "last_catchup_at": selected[-1]["created_at"]},
    )
    return {"scanned": len(selected), "saved": saved, "merged": merged}


async def tick(
    core: CoreClient,
    *,
    config: Any | None = None,
    now: datetime | None = None,
    idle_seconds: int = CATCHUP_IDLE_SECONDS,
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
                idle_seconds=idle_seconds,
                complete=complete,
            )
            if stats["scanned"]:
                handled += 1
                logger.info(
                    "记忆补漏：朋友={} 看了 {} 条，写入 {} 条（合并 {}）",
                    friend.get("name", friend["id"]),
                    stats["scanned"],
                    stats["saved"],
                    stats["merged"],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("记忆补漏失败（下轮重试）: {}", exc)
    return handled


async def loop(core: CoreClient) -> None:
    while True:
        try:
            await tick(core)
        except Exception:  # noqa: BLE001
            logger.exception("记忆补漏检查失败")
        await asyncio.sleep(CATCHUP_POLL_SECONDS)
