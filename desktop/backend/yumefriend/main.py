from __future__ import annotations

import asyncio
import json
import os
import random
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from loguru import logger
from openai import AsyncOpenAI
from pydantic import BaseModel

from yumefriend import DATA_DIR, __version__, embedding, memory_catchup, memory_reflection
from yumefriend import memory as memory_service
from yumefriend.assets import asset_data_url, cleanup_audio_assets
from yumefriend.assets import router as assets_router
from yumefriend.chat import (
    StreamRegistry,
    classify_message_moods,
    generate_reply,
    load_model_config,
    polish_persona_text,
)
from yumefriend.context import load_prompt_context
from yumefriend.core import CoreClient
from yumefriend.features import router
from yumefriend.knowledge import router as knowledge_router
from yumefriend.life import read_life, read_life_settings
from yumefriend.life import router as life_router
from yumefriend.life_engine import life_step
from yumefriend.live2d_runtime import router as live2d_runtime_router
from yumefriend.media import attach_asset, message_with_assets
from yumefriend.media import router as media_router
from yumefriend.study_summary import delete_friend_summaries
from yumefriend.study_summary import router as study_summary_router
from yumefriend.sync import router as sync_router
from yumefriend.tools import router as tools_router
from yumefriend.visual import model_id_for_url
from yumefriend.visual import router as visual_router


class FriendDraft(BaseModel):
    name: str
    personality: str = ""
    custom_instructions: str = ""


class MessageDraft(BaseModel):
    content: str
    asset_ids: list[str] = []
    reply: bool = True


class PersonaPolishDraft(BaseModel):
    name: str = ""
    draft: str


class SettingWrite(BaseModel):
    scope: str
    owner_id: str
    key: str
    value_json: str


class ModelTest(BaseModel):
    base_url: str
    api_key: str
    model: str


class FriendPatch(BaseModel):
    name: str | None = None
    personality: str | None = None
    custom_instructions: str | None = None
    avatar_description: str | None = None
    avatar_asset_id: str | None = None
    voice_id: str | None = None
    visual_mode: str | None = None
    visual_pack_id: str | None = None
    portrait_transform_json: str | None = None
    life_enabled: int | None = None
    presence: int | None = None
    voice_reply_enabled: int | None = None
    temperature: float | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    core = CoreClient(os.getenv("YUMECORE_URL", "http://127.0.0.1:47895/core/v1"))
    await core.wait_ready()
    app.state.core = core
    app.state.streams = StreamRegistry()
    app.state.tasks = set()
    app.state.reply_tasks = {}
    await seed_default_visuals(core)
    await memory_service.purge_expired(core)
    logger.info("yumeFriend backend started")
    reminder = asyncio.create_task(reminder_loop(core))
    life = asyncio.create_task(life_loop(core))
    cleanup = asyncio.create_task(cleanup_voice_loop(core))
    catchup = asyncio.create_task(memory_catchup.loop(core))
    reflection = asyncio.create_task(memory_reflection.loop(core))
    embedding_backfill = asyncio.create_task(embedding.backfill_loop(core))
    yield
    reminder.cancel()
    life.cancel()
    cleanup.cancel()
    catchup.cancel()
    reflection.cancel()
    embedding_backfill.cancel()
    await core.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
app.include_router(assets_router)
app.include_router(knowledge_router)
app.include_router(tools_router)
app.include_router(media_router)
app.include_router(visual_router)
app.include_router(life_router)
app.include_router(live2d_runtime_router)
app.include_router(sync_router)
app.include_router(study_summary_router)

LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "yumefriend.log"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logger.add(LOG_FILE, rotation="5 MB", retention=3, encoding="utf-8")


def get_core(request: Request) -> CoreClient:
    return request.app.state.core


async def seed_default_visuals(core: CoreClient) -> None:
    result = await core.read_all("visual", "visual_packs", limit=100)
    packs = {item.get("name"): item for item in result.get("items", [])}
    yui_manifest = json.dumps(
        {
            "preview_url": "./live2d/yui/preview.png",
            "model_url": "./live2d/yui/yui-origin.model3.json",
            "model_id": model_id_for_url("./live2d/yui/yui-origin.model3.json"),
        },
        ensure_ascii=False,
    )
    moods = [
        "高兴",
        "兴奋",
        "平静",
        "正常",
        "害羞",
        "羞耻",
        "心动",
        "担心",
        "伤心",
        "无奈",
        "生气",
        "厌恶",
        "惊讶",
        "害怕",
        "慌张",
        "紧张",
        "疑惑",
        "认真",
        "自信",
        "调皮",
    ]
    portrait_manifest = json.dumps(
        {
            "directory": "./portraits/yui",
            "preview_url": "./portraits/yui/正常.png",
            "expressions": {
                mood: f"./portraits/yui/{mood}.png"
                for mood in moods
            },
        },
        ensure_ascii=False,
    )
    if "YUI" not in packs:
        await core.write(
            "visual",
            "visual_packs",
            "create",
            {
                "kind": "live2d",
                "name": "YUI",
                "manifest_json": yui_manifest,
            },
        )
    elif packs["YUI"].get("manifest_json") != yui_manifest:
        await core.write(
            "visual",
            "visual_packs",
            "update",
            {"id": packs["YUI"]["id"], "manifest_json": yui_manifest},
        )
    if "默认立绘" not in packs:
        await core.write(
            "visual",
            "visual_packs",
            "create",
            {
                "kind": "portrait",
                "name": "默认立绘",
                "manifest_json": portrait_manifest,
            },
        )
    elif packs["默认立绘"].get("manifest_json") != portrait_manifest:
        await core.write(
            "visual",
            "visual_packs",
            "update",
            {"id": packs["默认立绘"]["id"], "manifest_json": portrait_manifest},
        )


async def reminder_loop(core: CoreClient) -> None:
    while True:
        try:
            await check_reminders(core)
        except Exception:  # noqa: BLE001
            logger.exception("提醒扫描失败")
        await asyncio.sleep(30)


async def check_reminders(core: CoreClient) -> None:
    result = await core.read_all("schedule", "schedules", limit=500)
    now = datetime.now()
    for schedule in result.get("items", []):
        if schedule.get("state") not in {"pending", "active"} or not schedule.get("time_local"):
            continue
        try:
            due = datetime.fromisoformat(
                f"{schedule['date_local']}T{schedule['time_local']}"
            ) - timedelta(minutes=int(schedule.get("advance_minutes", 0)))
        except ValueError:
            continue
        if due > now or due < now - timedelta(hours=24):
            continue
        events = await core.read_all(
            "schedule",
            "schedule_events",
            filter={"schedule_id": schedule["id"]},
            limit=50,
        )
        if any(item.get("action") == "remind" for item in events.get("items", [])):
            continue
        await core.write(
            "chat",
            "messages",
            "create",
            {
                "friend_id": schedule["friend_id"],
                "role": "system",
                "kind": "notice",
                "content": f"日程提醒：{schedule['title']}",
                "proactive": 0,
                "status": "completed",
            },
        )
        await core.write(
            "schedule",
            "schedule_events",
            "create",
            {
                "friend_id": schedule["friend_id"],
                "schedule_id": schedule["id"],
                "actor": "system",
                "action": "remind",
                "after_json": json.dumps(schedule, ensure_ascii=False),
            },
        )


async def life_loop(core: CoreClient) -> None:
    next_run = 0.0
    while True:
        try:
            settings = await read_life_settings(core)
            minutes = float(settings.get("life_heartbeat_minutes", 30))
            interval = max(10, int(minutes * 60))
            now = time.monotonic()
            if now >= next_run:
                next_run = now + interval * random.uniform(0.5, 1.5)
                device_id = os.getenv("YUMEFRIEND_DEVICE_ID", "")
                if not device_id or settings.get("life_owner_device_id") != device_id:
                    await asyncio.sleep(10)
                    continue

                friends = await core.read("friend", "friends", limit=200)
                for friend in friends.get("items", []):
                    if int(friend.get("life_enabled", 0)) == 1:
                        try:
                            await life_step(core, friend, device_id, settings)
                        except Exception:  # noqa: BLE001
                            logger.exception("朋友 {} 的生活活动失败", friend["id"])
            await asyncio.sleep(10)
        except Exception:  # noqa: BLE001
            logger.exception("生活线循环失败")
            await asyncio.sleep(30)


async def cleanup_voice_loop(core: CoreClient) -> None:
    while True:
        try:
            await memory_service.purge_expired(core)
            await cleanup_voice_once(core)
        except Exception:  # noqa: BLE001
            logger.exception("语音清理失败")
        await asyncio.sleep(24 * 60 * 60)


async def cleanup_voice_once(core: CoreClient) -> None:
    settings = await core.read_all("settings", "settings", limit=200)
    values: dict[str, Any] = {}
    for item in settings.get("items", []):
        try:
            values[item["key"]] = json.loads(item["value_json"])
        except (json.JSONDecodeError, KeyError):
            pass
    days = int(values.get("voice_retention_days", 30))
    if days <= 0:
        return
    asset_ids = cleanup_audio_assets(datetime.now(UTC) - timedelta(days=days))
    message_ids: set[str] = set()
    for asset_id in asset_ids:
        relations = await core.read_all(
            "chat",
            "message_assets",
            filter={"asset_id": asset_id},
            limit=1000,
        )
        for item in relations.get("items", []):
            await core.write(
                "chat",
                "message_assets",
                "delete",
                {
                    "message_id": item["message_id"],
                    "role": item["role"],
                    "position": item["position"],
                },
            )
            message_ids.add(item["message_id"])
    for message_id in message_ids:
        remaining = await core.read_all(
            "chat",
            "message_assets",
            filter={"message_id": message_id},
            limit=50,
        )
        if any(item.get("role") == "voice" for item in remaining.get("items", [])):
            continue
        await core.write(
            "chat",
            "messages",
            "update",
            {
                "id": message_id,
                "voice_status": "missing",
                "voice_error": "语音已清理",
            },
        )


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/version")
def version() -> dict[str, str | int]:
    return {
        "app": __version__,
        "python": __version__,
        "yumeCore": "0.2.0",
        "protocol": 1,
    }


@app.get("/api/v1/logs")
def logs() -> dict[str, list[str]]:
    if not LOG_FILE.exists():
        return {"items": []}
    return {"items": LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-500:]}


@app.delete("/api/v1/logs", status_code=204)
def clear_logs() -> Response:
    if LOG_FILE.exists():
        LOG_FILE.write_text("", encoding="utf-8")
    return Response(status_code=204)


@app.get("/api/v1/friends")
async def friends(request: Request) -> dict[str, Any]:
    core = get_core(request)
    result = await core.read_all("friend", "friends", limit=200)
    items = sorted(result.get("items", []), key=lambda item: item.get("created_at", ""))
    enriched = []
    for item in items:
        messages = await core.read_all(
            "chat",
            "messages",
            filter={"friend_id": item["id"]},
            limit=1000,
        )
        item["unread_count"] = sum(
            1
            for message in messages.get("items", [])
            if message.get("role") != "user" and not message.get("read_at")
        )
        latest = max(
            (message for message in messages.get("items", [])
             if message.get("role") in {"user", "assistant"}
             and message.get("content", "").strip()),
            key=lambda message: (message.get("created_at", ""), message.get("id", "")),
            default={},
        )
        item["last_message_preview"] = " ".join(
            latest.get("content", "").replace("<<<MSG>>>", " ").split()
        )
        enriched.append(await message_with_assets(core, item))
    return {"items": enriched, "next_cursor": None}


@app.post("/api/v1/friends")
async def create_friend(request: Request, draft: FriendDraft) -> dict[str, Any]:
    core = get_core(request)
    friend = await core.write(
        "friend",
        "friends",
        "create",
        {
            "name": draft.name,
            "personality": draft.personality,
            "custom_instructions": draft.custom_instructions,
        },
    )
    record = friend["record"]
    await core.write(
        "friend",
        "friend_states",
        "create",
        {"friend_id": record["id"]},
    )
    return record


@app.get("/api/v1/friends/{friend_id}")
async def get_friend(request: Request, friend_id: str) -> dict[str, Any]:
    result = await get_core(request).read(
        "friend",
        "friends",
        filter={"id": friend_id},
        limit=1,
    )
    if not result.get("items"):
        raise HTTPException(status_code=404, detail="friend not found")
    return result["items"][0]


@app.post("/api/v1/friends/{friend_id}/read")
async def mark_friend_read(request: Request, friend_id: str) -> dict[str, int]:
    core = get_core(request)
    result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=1000,
    )
    updated = 0
    now = datetime.now(UTC).isoformat()
    for message in result.get("items", []):
        if message.get("role") == "user" or message.get("read_at"):
            continue
        await core.write(
            "chat",
            "messages",
            "update",
            {"id": message["id"], "read_at": now},
        )
        updated += 1
    return {"updated": updated}


@app.patch("/api/v1/friends/{friend_id}")
async def patch_friend(
    request: Request,
    friend_id: str,
    draft: FriendPatch,
) -> dict[str, Any]:
    core = get_core(request)
    result = await core.read("friend", "friends", filter={"id": friend_id}, limit=1)
    if not result.get("items"):
        raise HTTPException(status_code=404, detail="friend not found")
    patch = draft.model_dump(exclude_unset=True)
    if not patch:
        return result["items"][0]
    updated = await core.write(
        "friend",
        "friends",
        "update",
        {"id": friend_id, **patch},
    )
    return updated["record"]


@app.post("/api/v1/friends/{friend_id}/persona/polish")
async def polish_friend_persona(
    request: Request,
    friend_id: str,
    draft: PersonaPolishDraft,
) -> dict[str, str]:
    core = get_core(request)
    result = await core.read("friend", "friends", filter={"id": friend_id}, limit=1)
    if not result.get("items"):
        raise HTTPException(status_code=404, detail="friend not found")
    text = draft.draft.strip()
    if not text:
        raise HTTPException(status_code=400, detail="先写一点人物设定，AI 再帮你补全")
    config = await load_model_config(core)
    if config is None:
        raise HTTPException(status_code=400, detail="请先在设置里填写模型")
    friend_name = draft.name.strip() or str(result["items"][0].get("name") or "")
    try:
        personality = await polish_persona_text(config, friend_name, text)
    except Exception as error:
        logger.warning("人格润色失败：{}", error)
        raise HTTPException(status_code=502, detail="AI 润色失败，请检查模型配置后重试") from error
    if not personality:
        raise HTTPException(status_code=502, detail="AI 润色结果为空，请重试")
    return {"personality": personality}


async def delete_friend_records(core: CoreClient, friend_id: str) -> None:
    await delete_friend_summaries(core, friend_id)
    await embedding.delete_friend_embeddings(core, friend_id)
    friend_entities = [
        ("friend", "friend_states", "friend_id"),
        ("chat", "messages", "id"),
        ("memory", "memories", "id"),
        ("memory", "memory_events", "id"),
        ("memory", "friend_episodes", "id"),
        ("schedule", "schedules", "id"),
        ("schedule", "schedule_events", "id"),
        ("thought", "thoughts", "id"),
        ("expression", "expression_samples", "id"),
        ("expression", "style_profiles", "friend_id"),
        ("expression", "style_events", "id"),
        ("document", "documents", "id"),
        ("life", "life_projects", "id"),
        ("life", "life_activities", "id"),
        ("life", "friend_life", "friend_id"),
    ]
    messages = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=10000,
    )
    documents = await core.read_all(
        "document",
        "documents",
        filter={"friend_id": friend_id},
        limit=10000,
    )
    for message in messages.get("items", []):
        assets = await core.read_all(
            "chat",
            "message_assets",
            filter={"message_id": message["id"]},
            limit=10000,
        )
        for asset in assets.get("items", []):
            await core.write(
                "chat",
                "message_assets",
                "delete",
                {
                    "message_id": asset["message_id"],
                    "role": asset["role"],
                    "position": asset["position"],
                },
            )
    for document in documents.get("items", []):
        chunks = await core.read_all(
            "document",
            "document_chunks",
            filter={"document_id": document["id"]},
            limit=10000,
        )
        for chunk in chunks.get("items", []):
            await core.write(
                "document",
                "document_chunks",
                "delete",
                {"document_id": chunk["document_id"], "seq": chunk["seq"]},
            )
    for module_id, entity, key in friend_entities:
        result = await core.read_all(
            module_id,
            entity,
            filter={"friend_id": friend_id},
            limit=10000,
        )
        for item in result.get("items", []):
            await core.write(module_id, entity, "delete", {key: item[key]})


@app.delete("/api/v1/friends/{friend_id}", status_code=204)
async def delete_friend(request: Request, friend_id: str) -> Response:
    core = get_core(request)
    result = await core.read("friend", "friends", filter={"id": friend_id}, limit=1)
    if not result.get("items"):
        raise HTTPException(status_code=404, detail="friend not found")
    await delete_friend_records(core, friend_id)
    await core.write("friend", "friends", "delete", {"id": friend_id})
    return Response(status_code=204)


async def start_reply(
    request: Request,
    friend_id: str,
    user_content: str,
    *,
    history: list[dict[str, Any]] | None = None,
    image_urls: list[str] | None = None,
) -> dict[str, Any]:
    core = get_core(request)
    reply = await core.write(
        "chat",
        "messages",
        "create",
        {
            "friend_id": friend_id,
            "role": "assistant",
            "kind": "chat",
            "content": "",
            "proactive": 0,
            "status": "streaming",
        },
    )
    assistant = reply["record"]
    friend_result = await core.read(
        "friend",
        "friends",
        filter={"id": friend_id},
        limit=1,
    )
    if history is None:
        history_result = await core.read_all(
            "chat",
            "messages",
            filter={"friend_id": friend_id},
            limit=80,
        )
        history = sorted(
            history_result.get("items", []),
            key=lambda item: item.get("created_at", ""),
        )
    friend = friend_result["items"][0]
    context = await load_prompt_context(core, friend_id, user_content)
    config = await load_model_config(core)
    streams: StreamRegistry = request.app.state.streams
    streams.create(assistant["id"])
    if config is None:
        await core.write(
            "chat",
            "messages",
            "update",
            {"id": assistant["id"], "status": "error", "error_text": "模型未配置"},
        )
        streams.push(
            assistant["id"],
            {"type": "error", "data": {"code": "model_error", "message": "模型未配置"}},
        )
        streams.finish(assistant["id"])
        return assistant
    task = asyncio.create_task(
        generate_reply(
            core,
            streams,
            assistant["id"],
            friend,
            history,
            context,
            config,
            image_urls,
        )
    )
    request.app.state.tasks.add(task)
    request.app.state.reply_tasks[assistant["id"]] = task

    def cleanup(_: asyncio.Task) -> None:
        request.app.state.tasks.discard(task)
        request.app.state.reply_tasks.pop(assistant["id"], None)

    task.add_done_callback(cleanup)
    return assistant


@app.get("/api/v1/friends/{friend_id}/messages")
async def messages(request: Request, friend_id: str, cursor: str | None = None) -> dict[str, Any]:
    core = get_core(request)
    result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=10000,
    )
    all_items = sorted(
        result.get("items", []),
        key=lambda item: (item.get("created_at", ""), item.get("id", "")),
    )
    end = len(all_items)
    if cursor:
        end = next(
            (index for index, item in enumerate(all_items) if item.get("id") == cursor),
            end,
        )
    start = max(0, end - 200)
    page = all_items[start:end]
    items = [await message_with_assets(core, item) for item in page]
    next_cursor = page[0]["id"] if start > 0 and page else None
    return {"items": items, "next_cursor": next_cursor}


@app.post("/api/v1/friends/{friend_id}/messages")
async def send_message(
    request: Request,
    friend_id: str,
    draft: MessageDraft,
) -> dict[str, Any]:
    core = get_core(request)
    if not draft.content.strip():
        raise HTTPException(status_code=400, detail="content is empty")

    user = await core.write(
        "chat",
        "messages",
        "create",
        {
            "friend_id": friend_id,
            "role": "user",
            "kind": "chat",
            "content": draft.content,
            "proactive": 0,
            "status": "completed",
        },
    )
    for index, asset_id in enumerate(draft.asset_ids):
        await attach_asset(core, user["record"]["id"], asset_id, "image", index)
    await pause_life_for_chat(core, friend_id)
    image_urls = [asset_data_url(asset_id) for asset_id in draft.asset_ids]
    if draft.reply:
        assistant = await start_reply(
            request,
            friend_id,
            draft.content,
            image_urls=image_urls,
        )
    else:
        assistant = None

    return {
        "user_message": await message_with_assets(core, user["record"]),
        "reply_message": assistant,
    }


async def pause_life_for_chat(core: CoreClient, friend_id: str) -> None:
    life = await read_life(core, friend_id)
    if life.get("paused_by_chat") and life.get("paused_until") is None:
        return
    await core.write(
        "life",
        "friend_life",
        "update" if life.get("created_at") else "create",
        {
            "friend_id": friend_id,
            "paused_by_chat": 1,
            "paused_until": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
        },
    )


@app.get("/api/v1/messages/{message_id}/stream")
async def message_stream(request: Request, message_id: str) -> StreamingResponse:
    streams: StreamRegistry = request.app.state.streams
    queue = streams.queue(message_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="stream not found")

    async def events() -> AsyncIterator[str]:
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield (
                    f"event: {event['type']}\n"
                    f"data: {json.dumps(event['data'], ensure_ascii=False)}\n\n"
                )
        finally:
            streams.remove(message_id)

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/api/v1/messages/{message_id}/stop")
async def stop_message(request: Request, message_id: str) -> dict[str, bool]:
    task = request.app.state.reply_tasks.get(message_id)
    if task is None:
        raise HTTPException(status_code=404, detail="stream not found")
    task.cancel()
    return {"ok": True}


@app.post("/api/v1/messages/{message_id}/retry")
async def retry_message(request: Request, message_id: str) -> dict[str, Any]:
    core = get_core(request)
    result = await core.read("chat", "messages", filter={"id": message_id}, limit=1)
    if not result.get("items"):
        raise HTTPException(status_code=404, detail="message not found")
    source = result["items"][0]
    if source.get("role") != "assistant":
        raise HTTPException(status_code=400, detail="message is not an assistant reply")
    friend_id = str(source["friend_id"])
    history_result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=500,
    )
    history = sorted(
        history_result.get("items", []),
        key=lambda item: item.get("created_at", ""),
    )
    assistant_index = next(
        (index for index, item in enumerate(history) if item.get("id") == message_id),
        len(history),
    )
    user_message = next(
        (
            item
            for item in reversed(history[:assistant_index])
            if item.get("role") == "user"
        ),
        None,
    )
    if user_message is None:
        raise HTTPException(status_code=400, detail="previous user message not found")
    user_index = next(
        index for index, item in enumerate(history) if item.get("id") == user_message["id"]
    )
    assets = await core.read_all(
        "chat",
        "message_assets",
        filter={"message_id": user_message["id"]},
        limit=20,
    )
    image_urls = [
        asset_data_url(item["asset_id"])
        for item in assets.get("items", [])
        if item.get("role") == "image"
    ]
    reply = await start_reply(
        request,
        friend_id,
        str(user_message.get("content", "")),
        history=history[: user_index + 1],
        image_urls=image_urls,
    )
    return {"reply_message": reply}


@app.post("/api/v1/messages/{message_id}/moods")
async def message_moods(request: Request, message_id: str) -> dict[str, Any]:
    try:
        return await classify_message_moods(get_core(request), message_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/v1/settings")
async def settings(request: Request) -> dict[str, Any]:
    result = await get_core(request).read_all("settings", "settings", limit=200)
    return result


@app.post("/api/v1/settings/test")
async def test_model(draft: ModelTest) -> dict[str, str]:
    client = AsyncOpenAI(base_url=draft.base_url or None, api_key=draft.api_key)
    try:
        response = await client.chat.completions.create(
            model=draft.model,
            messages=[{"role": "user", "content": "请只回复：连通正常"}],
            temperature=0,
        )
    finally:
        await client.close()
    return {"reply": (response.choices[0].message.content or "").strip()}


@app.put("/api/v1/settings")
async def write_setting(request: Request, draft: SettingWrite) -> dict[str, Any]:
    core = get_core(request)
    existing = await core.read(
        "settings",
        "settings",
        filter={
            "scope": draft.scope,
            "owner_id": draft.owner_id,
            "key": draft.key,
        },
        limit=1,
    )
    data = {
        "scope": draft.scope,
        "owner_id": draft.owner_id,
        "key": draft.key,
        "value_json": draft.value_json,
    }
    result = await core.write(
        "settings",
        "settings",
        "update" if existing.get("items") else "create",
        data,
    )
    return result


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("YUMEFRIEND_PORT", "47891")))
