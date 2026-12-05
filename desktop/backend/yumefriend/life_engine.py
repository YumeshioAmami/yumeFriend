from __future__ import annotations

import json
import os
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from openai import AsyncOpenAI

from yumefriend.chat import load_model_config
from yumefriend.context import load_prompt_context
from yumefriend.core import CoreClient
from yumefriend.life import read_life, read_life_settings
from yumefriend.tools import bing_search, read_webpage


async def life_step(
    core: CoreClient,
    friend: dict[str, Any],
    device_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> None:
    settings = settings if settings is not None else await read_life_settings(core)
    device_id = device_id if device_id is not None else os.getenv("YUMEFRIEND_DEVICE_ID", "")
    if not device_id or settings.get("life_owner_device_id") != device_id:
        return
    if int(friend.get("life_enabled", 0)) != 1:
        return

    now = datetime.now(UTC)
    life = await read_life(core, friend["id"])
    if await life_is_paused(core, life):
        return

    config = await load_model_config(core)
    if config is None:
        return

    context = await load_prompt_context(core, friend["id"])
    projects_result = await core.read_all(
        "life",
        "life_projects",
        filter={"friend_id": friend["id"]},
        limit=500,
    )
    projects = projects_result.get("items", [])
    messages_result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend["id"]},
        limit=500,
    )
    history = sorted(
        messages_result.get("items", []),
        key=lambda item: (item.get("created_at", ""), item.get("id", "")),
    )
    unanswered = consecutive_unanswered_shares(history)
    client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
    try:
        decision = await complete_json(
            client,
            config.model,
            """You are deciding what you personally want to do during this free moment. This is an opportunity, not an assigned task. There is no fixed interest list and no requirement to act. Your interests can grow from your personality, conversations, memories, schedule, projects, past activities, and new discoveries. You may rest, continue one existing project, finish one, or explore a new curiosity. Choose only web reading through the available Bing search/read path. Never default to generic news. Return only JSON: {\"action\":\"rest|continue|finish|explore\",\"project_id\":null,\"query\":\"\",\"topic\":\"\"}. Continue/finish must use an existing project_id. Explore must provide a specific query and a provisional topic. Rest is a valid choice.""",
            json.dumps(
                {
                    "friend": {
                        "name": friend.get("name", ""),
                        "personality": friend.get("personality", ""),
                        "custom_instructions": friend.get("custom_instructions", ""),
                    },
                    "memories": context.memories,
                    "schedules": context.schedules,
                    "thought": context.thought,
                    "friend_state": context.state,
                    "life_projects": [
                        {
                            "id": item.get("id"),
                            "topic": item.get("topic"),
                            "status": item.get("status"),
                            "last_thought": item.get("last_thought"),
                            "open_question": item.get("open_question"),
                        }
                        for item in projects
                    ],
                    "recent_chat": [
                        {"role": item.get("role"), "content": item.get("content", "")}
                        for item in history[-40:]
                    ],
                    "recent_activities": context.life,
                    "consecutive_unanswered_shares": unanswered,
                    "current_time": datetime.now().astimezone().isoformat(),
                },
                ensure_ascii=False,
            ),
        )
        if not decision:
            return

        action = decision.get("action")
        project_by_id = {item.get("id"): item for item in projects}
        project = project_by_id.get(decision.get("project_id"))
        if action == "rest":
            if project and project.get("status") == "active":
                await core.write(
                    "life", "life_projects", "update", {"id": project["id"], "status": "resting"},
                )
            return
        if action == "finish":
            if project and project.get("status") in {"active", "resting"}:
                await core.write(
                    "life",
                    "life_projects",
                    "update",
                    {"id": project["id"], "status": "completed"},
                )
            return
        if action == "continue":
            if not project or project.get("status") not in {"active", "resting"}:
                return
            query = str(decision.get("query") or project.get("topic") or "").strip()
            topic = str(project.get("topic") or query).strip()
        elif action == "explore":
            query = str(decision.get("query") or "").strip()
            topic = str(decision.get("topic") or query).strip()
            project = None
            if not query or not topic:
                return
        else:
            return

        results = await bing_search(query, 5)
        if not results:
            return
        shared_urls = unanswered_share_urls(history)
        candidates = [item for item in results if item.get("url") not in shared_urls]
        if not candidates:
            return

        selection = await complete_json(
            client,
            config.model,
            "You are selecting a page to read, not reporting that you have read it. Search titles and snippets are discovery hints only; do not make claims from them. Choose a page relevant to the friend's own curiosity and context, or decline. Return only JSON: {\"index\": integer or -1}.",
            json.dumps(
                {
                    "curiosity": query,
                    "existing_project": project.get("topic") if project else topic,
                    "friend_personality": friend.get("personality", ""),
                    "results": [
                        {"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("snippet", "")}
                        for item in candidates
                    ],
                },
                ensure_ascii=False,
            ),
        )
        if not selection:
            return
        index = selection.get("index")
        if not isinstance(index, int) or index < 0 or index >= len(candidates):
            return

        selected = candidates[index]
        page = await read_webpage(str(selected.get("url", "")))
        if not page or not page.get("text"):
            return
        page_text = page["text"]
        source_url = page.get("url") or selected.get("url", "")
        source_title = page.get("title") or selected.get("title", "")
        evidence = [
            {"tool": "bing_search", "query": query, "url": source_url, "title": source_title},
            {
                "tool": "read_webpage",
                "url": source_url,
                "title": source_title,
                "content_depth": "full_text",
                "content_chars": len(page_text),
            },
        ]
        reflection = await complete_json(
            client,
            config.model,
            """Read the supplied full webpage text and reflect as this friend. Do not claim experiences beyond the evidence. Give one concrete observation from the text, your own reaction, and an honest reason it connects to the user if one exists. Decide whether you want to share; silence is valid. If you share, the observation, your reaction, and user connection must all be present. Do not repeat an unanswered earlier share. If there are at least 3 consecutive unanswered shares, prefer silence or one very short, different observation. Return only JSON: {\"observation\":\"\",\"reaction\":\"\",\"user_connection\":\"\",\"last_thought\":\"\",\"open_question\":\"\",\"share\":false,\"message\":\"\"}. A shared message may contain at most three short bubbles separated by <<<MSG>>>.""",
            json.dumps(
                {
                    "friend": {
                        "name": friend.get("name", ""),
                        "personality": friend.get("personality", ""),
                        "custom_instructions": friend.get("custom_instructions", ""),
                    },
                    "user_context": {
                        "recent_chat": [
                            {"role": item.get("role"), "content": item.get("content", "")}
                            for item in history[-40:]
                        ],
                        "memories": context.memories,
                    },
                    "project": topic,
                    "previous_thought": project.get("last_thought", "") if project else "",
                    "previous_open_question": project.get("open_question", "") if project else "",
                    "consecutive_unanswered_shares": unanswered,
                    "source": {"title": source_title, "url": source_url},
                    "full_webpage_text": page_text,
                },
                ensure_ascii=False,
            ),
        )
        if not reflection:
            return
        observation = str(reflection.get("observation") or "").strip()
        reaction = str(reflection.get("reaction") or "").strip()
        if not observation or not reaction:
            return

        now_iso = datetime.now(UTC).isoformat()
        if project is None:
            project_result = await core.write(
                "life",
                "life_projects",
                "create",
                {
                    "friend_id": friend["id"],
                    "topic": topic,
                    "status": "active",
                    "source": "bing",
                    "step_count": 1,
                    "content_depth": "full_text",
                    "last_thought": str(reflection.get("last_thought") or reaction),
                    "open_question": str(reflection.get("open_question") or ""),
                    "reading_excerpt": page_text[:1500],
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "last_activity_at": now_iso,
                },
            )
            project = project_result["record"]
        else:
            await core.write(
                "life",
                "life_projects",
                "update",
                {
                    "id": project["id"],
                    "status": "active",
                    "step_count": int(project.get("step_count", 0)) + 1,
                    "content_depth": "full_text",
                    "reading_excerpt": page_text[:1500],
                    "last_thought": str(reflection.get("last_thought") or reaction),
                    "open_question": str(reflection.get("open_question") or ""),
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "last_activity_at": now_iso,
                },
            )

        activity_result = await core.write(
            "life",
            "life_activities",
            "create",
            {
                "friend_id": friend["id"],
                "project_id": project["id"],
                "device_id": device_id,
                "kind": "web_read",
                "title": source_title,
                "status": "completed",
                "started_at": now.isoformat(),
                "finished_at": now_iso,
                "summary": observation,
                "observations_json": json.dumps([observation, reaction], ensure_ascii=False),
                "tool_calls_json": json.dumps(evidence, ensure_ascii=False),
            },
        )
        activity = activity_result["record"]
        life = await upsert_life(
            core,
            friend["id"],
            life,
            {
                "current_activity_id": activity["id"],
                "last_activity_at": now_iso,
                "last_observation": observation,
            },
        )

        message = str(reflection.get("message") or "").strip()
        connection = str(reflection.get("user_connection") or "").strip()
        should_share = reflection.get("share") is True
        bubbles = [part.strip() for part in message.split("<<<MSG>>>") if part.strip()]
        share_chance = float(settings.get("life_share_chance", 0.35))
        cooldown_minutes = float(settings.get("life_cooldown_minutes", 120))
        last_share = parse_time(life.get("last_share_at"))
        in_cooldown = last_share is not None and last_share > now - timedelta(minutes=cooldown_minutes)
        if (
            should_share
            and connection
            and message
            and message != "[沉默]"
            and 1 <= len(bubbles) <= 3
            and (unanswered < 3 or (len(bubbles) == 1 and len(bubbles[0]) <= 80))
            and not in_cooldown
            and random.random() <= share_chance
        ):
            latest_life = await read_life(core, friend["id"])
            latest_settings = await read_life_settings(core)
            if (
                latest_settings.get("life_owner_device_id") != device_id
                or await life_is_paused(core, latest_life)
            ):
                return
            await core.write(
                "chat",
                "messages",
                "create",
                {
                    "friend_id": friend["id"],
                    "role": "assistant",
                    "kind": "chat",
                    "content": "<<<MSG>>>".join(bubbles),
                    "proactive": 1,
                    "status": "completed",
                    "sources_json": json.dumps(
                        [{"title": source_title, "url": source_url, "snippet": observation}],
                        ensure_ascii=False,
                    ),
                    "tool_calls_json": json.dumps(evidence, ensure_ascii=False),
                },
            )
            await upsert_life(
                core,
                friend["id"],
                latest_life,
                {"pending_share": "<<<MSG>>>".join(bubbles), "last_share_at": now_iso},
            )
    finally:
        await client.close()


async def life_is_paused(core: CoreClient, life: dict[str, Any]) -> bool:
    now = datetime.now(UTC)
    if life.get("paused_by_chat"):
        until = parse_time(life.get("paused_until"))
        if until is None or until > now:
            return True
    messages = await core.read_all("chat", "messages", filter={"role": "user"}, limit=500)
    cutoff = now - timedelta(minutes=30)
    return any(
        (created := parse_time(item.get("created_at"))) is not None and created > cutoff
        for item in messages.get("items", [])
    )


async def upsert_life(
    core: CoreClient,
    friend_id: str,
    life: dict[str, Any],
    fields: dict[str, Any],
) -> dict[str, Any]:
    result = await core.write(
        "life",
        "friend_life",
        "update" if life.get("created_at") else "create",
        {"friend_id": friend_id, **fields},
    )
    return result["record"]


async def complete_json(
    client: AsyncOpenAI,
    model: str,
    system: str,
    user: str,
) -> dict[str, Any] | None:
    response = await client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.4,
    )
    raw = (response.choices[0].message.content or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def consecutive_unanswered_shares(messages: list[dict[str, Any]]) -> int:
    count = 0
    for item in reversed(messages):
        if item.get("role") == "user":
            break
        if item.get("role") == "assistant" and int(item.get("proactive", 0)) == 1:
            count += 1
    return count


def unanswered_share_urls(messages: list[dict[str, Any]]) -> set[str]:
    result: set[str] = set()
    for item in reversed(messages):
        if item.get("role") == "user":
            break
        if item.get("role") != "assistant" or int(item.get("proactive", 0)) != 1:
            continue
        try:
            sources = json.loads(item.get("sources_json") or "[]")
        except json.JSONDecodeError:
            sources = []
        result.update(
            str(source.get("url"))
            for source in sources
            if isinstance(source, dict) and source.get("url")
        )
    return result


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)
