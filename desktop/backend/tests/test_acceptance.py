import asyncio
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

import yumefriend.chat as chat_module
from yumefriend import embedding, episodes, memory_catchup, memory_reflection
from yumefriend import memory as memory_service
from yumefriend import style as style_service
from yumefriend.chat import build_prompt, load_tool_specs
from yumefriend.context import load_prompt_context
from yumefriend.core import CoreClient
from yumefriend.life import pause_life, read_life, resume_life
from yumefriend.life_engine import life_is_paused, life_step
from yumefriend.main import (
    FriendPatch,
    PersonaPolishDraft,
    delete_friend_records,
    friends,
    messages,
    patch_friend,
    pause_life_for_chat,
    polish_friend_persona,
)
from yumefriend.tools import execute_tool

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("entity,draft,patch", [
    ("memories", {"content": "原始记忆", "layer": "long_term"}, {"content": "修改后的记忆"}),
    ("schedules", {"title": "原始日程", "date_local": "2099-01-01", "time_local": "10:00"}, {"title": "修改后的日程"}),
    ("thoughts", {"content": "原始纸条"}, {"content": "修改后的纸条"}),
])
def test_panel_edit_and_delete_persist_through_real_api(host, entity, draft, patch):
    from fastapi import FastAPI

    from yumefriend.features import router

    _, database, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        api = FastAPI()
        api.state.core = core
        api.include_router(router)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://test/api/v1/") as client:
                created = await client.post(f"friends/f/{entity}", json=draft)
                created.raise_for_status()
                record_id = created.json()["id"]
                changed = await client.patch(f"{entity}/{record_id}", json=patch)
                changed.raise_for_status()
                listed = (await client.get(f"friends/f/{entity}")).json()["items"]
                assert all(listed[0][key] == value for key, value in patch.items())
                if entity == "schedules":
                    assert listed[0]["time_local"] == "10:00"
                    cleared = await client.patch(f"schedules/{record_id}", json={"time_local": None})
                    cleared.raise_for_status()
                    assert cleared.json()["time_local"] is None
                    assert (await client.get(f"schedules/{record_id}")).json()["time_local"] is None
                deleted = await client.delete(f"{entity}/{record_id}")
                assert deleted.status_code == 204, deleted.text
                assert (await client.get(f"friends/f/{entity}")).json()["items"] == []
                with sqlite3.connect(database) as db:
                    assert db.execute(f"SELECT deleted_at FROM {entity} WHERE id = ?", (record_id,)).fetchone()[0]
                    if entity in {"memories", "schedules"}:
                        table = "memory_events" if entity == "memories" else "schedule_events"
                        assert {row[0] for row in db.execute(f"SELECT action FROM {table}")} == {"create", "update", "delete"}
        finally:
            await core.close()
    asyncio.run(verify())


def test_other_panel_delete_routes_persist(host):
    from fastapi import FastAPI

    from yumefriend.features import router as features_router
    from yumefriend.knowledge import router as knowledge_router
    from yumefriend.media import router as media_router

    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        api = FastAPI()
        api.state.core = core
        for router in [features_router, knowledge_router, media_router]:
            api.include_router(router)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://test/api/v1/") as client:
                for module, entity, path, draft in [
                    ("expression", "expression_samples", "expression-samples", {"friend_id": "f", "text": "表达样本", "kind": "voice"}),
                    ("document", "documents", "documents", {"friend_id": "f", "name": "test.txt", "kind": "txt", "text": "正文", "status": "ready"}),
                    ("voice", "voices", "voices", {"name": "测试音色", "provider": "openai", "config_json": "{}"}),
                ]:
                    record = (await core.write(module, entity, "create", draft))["record"]
                    if entity == "documents":
                        for seq in range(2):
                            await core.write(module, "document_chunks", "create", {
                                "document_id": record["id"], "seq": seq, "friend_id": "f", "text": "待删除正文",
                            })
                        search = "friends/f/documents/search"
                        query = {"query": "待删除正文"}
                        assert len((await client.post(search, json=query)).json()["items"]) == 2
                    deleted = await client.delete(f"{path}/{record['id']}")
                    assert deleted.status_code == 204, deleted.text
                    assert (await core.read(module, entity, {"id": record["id"]}))["items"] == []
                    if entity == "documents":
                        assert (await client.post(search, json=query)).json()["items"] == []
        finally:
            await core.close()
    asyncio.run(verify())


def test_friend_list_previews_latest_message_instead_of_personality(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(core=core))})
        try:
            for friend_id in ["chat", "empty"]:
                await core.write("friend", "friends", "create", {
                    "id": friend_id, "name": friend_id, "personality": "不该显示的人设",
                })
            for message_id, role, content in [
                ("a", "user", "用户消息"), ("b", "assistant", "最新<<<MSG>>>回复\n 第二句"),
                ("c", "assistant", ""), ("d", "system", "系统消息"),
            ]:
                await core.write("chat", "messages", "create", {
                    "id": message_id, "friend_id": "chat", "role": role, "kind": "chat",
                    "content": content, "status": "completed", "proactive": 0,
                    "created_at": "2026-12-06T00:00:00Z",
                })
            rows = {item["id"]: item for item in (await friends(request))["items"]}
            assert rows["chat"]["last_message_preview"] == "最新 回复 第二句"
            assert rows["empty"]["last_message_preview"] == ""
            await core.write("chat", "messages", "create", {
                "id": "e", "friend_id": "chat", "role": "user", "kind": "chat",
                "content": "新的用户消息", "status": "completed", "proactive": 0,
                "created_at": "2026-12-06T00:00:01Z",
            })
            rows = {item["id"]: item for item in (await friends(request))["items"]}
            assert rows["chat"]["last_message_preview"] == "新的用户消息"
        finally:
            await core.close()
    asyncio.run(verify())


@pytest.mark.parametrize("case,activity_count,share_count", [
    ("share", 1, 1),
    ("rest", 0, 0),
    ("wrong_owner", 0, 0),
    ("no_body", 0, 0),
    ("network_error", 0, 0),
    ("no_connection", 1, 0),
    ("silence", 1, 0),
    ("cooldown", 1, 0),
    ("three_unanswered", 1, 0),
    ("chat_during_read", 1, 0),
])
def test_life_reads_body_before_recording_and_sharing(host, monkeypatch, case, activity_count, share_count):
    from yumefriend import life_engine
    from yumefriend.chat import ModelConfig

    _, _, base = host
    prompts = []
    reflection = {
        "observation": "正文中的实际观察", "reaction": "我想继续弄明白", "user_connection": "之前一起聊过",
        "last_thought": "下次看看另一个解释", "open_question": "原因是什么？", "share": True,
        "message": "刚读到一个有意思的解释<<<MSG>>>想起我们之前聊过的事",
    }
    if case == "no_connection":
        reflection["user_connection"] = ""
    if case == "silence":
        reflection["message"] = "[沉默]"
    responses = iter([
        {"action": "rest" if case == "rest" else "explore", "query": "一个具体的好奇", "topic": "好奇"},
        {"index": 0}, reflection,
    ])

    async def config(_):
        return ModelConfig("", "test-key", "test-model")

    async def complete(client, model, system, user):
        prompts.append(json.loads(user))
        return next(responses)

    async def search(query, limit):
        return [{"title": "候选", "url": "https://example.org/article", "snippet": "仅是搜索摘要"}]

    async def verify():
        nonlocal responses
        core = CoreClient(base + "/core/v1")
        try:
            async def read(url):
                if case == "network_error":
                    raise httpx.ConnectError("正文连接失败")
                if case == "chat_during_read":
                    await core.write("chat", "messages", "create", {
                        "friend_id": "other", "role": "user", "kind": "chat", "content": "在吗",
                        "proactive": 0, "status": "completed",
                    })
                return None if case == "no_body" else {
                    "url": url, "title": "原文", "text": "正文中的实际观察与原因，绝不是搜索摘要。",
                }

            monkeypatch.setattr(life_engine, "read_webpage", read)
            await core.write("settings", "settings", "create", {
                "scope": "product", "owner_id": "yumeFriend", "key": "life_owner_device_id",
                "value_json": json.dumps("other" if case == "wrong_owner" else "test-host"),
            })
            if case == "cooldown":
                await core.write("life", "friend_life", "create", {
                    "friend_id": "f", "last_share_at": datetime.now(UTC).isoformat(),
                })
            if case == "three_unanswered":
                for index in range(3):
                    await core.write("chat", "messages", "create", {
                        "friend_id": "f", "role": "assistant", "kind": "chat", "content": str(index),
                        "proactive": 1, "status": "completed",
                    })
            step = life_step(core, {"id": "f", "name": "朋友", "life_enabled": 1}, "test-host", {
                    "life_owner_device_id": "other" if case == "wrong_owner" else "test-host",
                    "life_share_chance": 1,
                })
            if case == "network_error":
                with pytest.raises(httpx.ConnectError):
                    await step
            else:
                await step
            activities = (await core.read_all("life", "life_activities"))["items"]
            shares = (await core.read_all("chat", "messages", {"friend_id": "f"}))["items"]
            assert len(activities) == activity_count
            assert len(shares) == share_count + (3 if case == "three_unanswered" else 0)
            if activity_count:
                assert prompts[-1]["full_webpage_text"] == "正文中的实际观察与原因，绝不是搜索摘要。"
                project = (await core.read_all("life", "life_projects"))["items"][0]
                assert project["content_depth"] == "full_text"
                assert project["step_count"] == 1
                assert project["open_question"] == "原因是什么？"
                evidence = json.loads(activities[0]["tool_calls_json"])
                assert evidence[-1]["tool"] == "read_webpage"
            if share_count:
                life = await read_life(core, "f")
                assert life["last_activity_at"] and life["last_share_at"]
                assert shares[0]["proactive"] == 1
                await core.write("settings", "settings", "create", {
                    "scope": "product", "owner_id": "yumeFriend", "key": "sync_pairing_enabled",
                    "value_json": "true",
                })
                pair = await core.http.post(base + "/peer/v1/pair/request", json={
                    "product_id": "yumeFriend", "device_id": "phone", "protocol_version": 1,
                })
                pair.raise_for_status()
                pull = await core.http.post(base + "/peer/v1/pull", headers={
                    "X-YF-Peer-Token": pair.json()["pair_secret"],
                }, json={"device_id": "phone", "module_ids": ["chat", "life"]})
                pull.raise_for_status()
                changes = pull.json()["changes"]
                assert {row["module_id"] for row in changes} == {"chat", "life"}
                assert shares[0]["id"] in json.dumps(changes)
                assert activities[0]["id"] in json.dumps(changes)
                responses = iter([
                    {"action": "continue", "project_id": project["id"]}, {"index": 0}, reflection,
                ])
                await core.write("chat", "messages", "create", {
                    "friend_id": "f", "role": "user", "kind": "chat", "content": "继续看看吧",
                    "proactive": 0, "status": "completed",
                })
                with sqlite3.connect(host[1]) as db:
                    for role, minutes in [("assistant", 32), ("user", 31)]:
                        db.execute("UPDATE messages SET created_at = ? WHERE role = ?", (
                            (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(), role,
                        ))
                await life_step(core, {"id": "f", "life_enabled": 1}, "test-host", {
                    "life_owner_device_id": "test-host", "life_share_chance": 0,
                })
                projects = (await core.read_all("life", "life_projects"))["items"]
                assert len(projects) == 1 and projects[0]["step_count"] == 2
                for action, status in [("rest", "resting"), ("finish", "completed")]:
                    responses = iter([{"action": action, "project_id": project["id"]}])
                    await life_step(core, {"id": "f", "life_enabled": 1}, "test-host", {
                        "life_owner_device_id": "test-host", "life_share_chance": 0,
                    })
                    assert (await core.read_all("life", "life_projects"))["items"][0]["status"] == status
        finally:
            await core.close()

    monkeypatch.setattr(life_engine, "load_model_config", config)
    monkeypatch.setattr(life_engine, "complete_json", complete)
    monkeypatch.setattr(life_engine, "bing_search", search)
    asyncio.run(verify())


def test_chat_quiet_period_is_30_minutes_and_preserves_manual_pause(host):
    _, database, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(core=core))})
        try:
            await pause_life(request, "manual")
            await pause_life_for_chat(core, "manual")
            manual = await read_life(core, "manual")
            assert manual["paused_until"] is None
            assert await life_is_paused(core, manual)
            await resume_life(request, "manual")
            assert not await life_is_paused(core, await read_life(core, "manual"))
            await pause_life_for_chat(core, "chat")
            chat = await read_life(core, "chat")
            assert 29 * 60 < (datetime.fromisoformat(chat["paused_until"]) - datetime.now(UTC)).total_seconds() <= 30 * 60
            await core.write("chat", "messages", "create", {
                "friend_id": "chat", "role": "user", "kind": "chat", "content": "你好",
                "proactive": 0, "status": "completed",
            })
            assert await life_is_paused(core, await read_life(core, "other"))
            with sqlite3.connect(database) as db:
                db.execute("UPDATE messages SET created_at = ?", ((datetime.now(UTC) - timedelta(minutes=31)).isoformat(),))
                db.execute("UPDATE friend_life SET paused_until = ? WHERE friend_id = 'chat'", ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),))
            assert not await life_is_paused(core, await read_life(core, "chat"))
            assert not await life_is_paused(core, await read_life(core, "other"))
        finally:
            await core.close()
    asyncio.run(verify())


@pytest.fixture
def host(tmp_path):
    jar = Path(os.getenv(
        "YUMECORE_HOST_JAR", str(ROOT / "desktop/resources/yumeCoreHost.jar"),
    ))
    assert jar.is_file(), "先在 desktop 执行 npm run prepare:core，或设置 YUMECORE_HOST_JAR"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    database = tmp_path / "acceptance.db"
    java = shutil.which("java") or str(Path(os.environ["JAVA_HOME"]) / "bin/java.exe")
    with (tmp_path / "host.log").open("w") as log:
        process = subprocess.Popen([
            java, "-jar", str(jar), "--db", str(database), "--modules", str(ROOT / "desktop/modules"),
            "--port", str(port), "--bind", "127.0.0.1", "--device-id", "test-host",
            "--product-id", "yumeFriend",
        ], stdout=log, stderr=subprocess.STDOUT)
        base = f"http://127.0.0.1:{port}"
        try:
            with httpx.Client(base_url=base, trust_env=False) as client:
                for _ in range(200):
                    try:
                        if client.get("/core/v1/modules").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    assert process.poll() is None, (tmp_path / "host.log").read_text()
                    time.sleep(0.1)
                else:
                    pytest.fail("yumeCore host 启动超时")
                yield client, database, base
        finally:
            process.terminate()
            process.wait(timeout=15)


def test_peer_pull_never_expands_empty_authorization_intersection(host):
    client, _, _ = host

    def write(module, entity, data):
        response = client.post("/core/v1/write", json={
            "module_id": module, "entity": entity, "op": "create", "data": data,
        })
        response.raise_for_status()

    write("settings", "settings", {
        "scope": "product", "owner_id": "yumeFriend", "key": "sync_pairing_enabled", "value_json": "true",
    })
    response = client.post("/peer/v1/pair/request", json={
        "product_id": "yumeFriend", "device_id": "test-peer", "protocol_version": 1,
    })
    response.raise_for_status()
    paired = response.json()
    peer_id = paired["peer_id"]
    for grant in client.get(f"/core/v1/peers/{peer_id}/grants").json():
        client.post(f"/core/v1/peers/{peer_id}/revoke", json=grant).raise_for_status()
    client.post(f"/core/v1/peers/{peer_id}/grant", json={
        "module_id": "memory", "permission": "read",
    }).raise_for_status()
    write("memory", "memories", {
        "friend_id": "f", "tag": "normal", "layer": "long_term",
        "content": "allowed", "refreshed_at": "2026-12-01T00:00:00Z",
    })
    write("chat", "messages", {"friend_id": "f", "role": "user", "kind": "chat", "content": "private", "proactive": 0, "status": "completed"})
    headers = {"X-YF-Peer-Token": paired["pair_secret"]}
    for requested, expected in [(["chat"], set()), (["chat", "memory"], {"memory"}), ([], {"memory"})]:
        response = client.post("/peer/v1/pull", headers=headers, json={
            "device_id": "test-peer", "module_ids": requested,
        })
        response.raise_for_status()
        data = response.json()
        assert {item["module_id"] for item in data["changes"]} == expected
        assert not data["tombstones"]


def test_memory_dedup_refreshes_and_keeps_layers_separate(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            first, merged = await memory_service.save(
                core,
                "user",
                "f",
                content="用户叫小明",
                tag="normal",
                layer="permanent",
                importance=0.5,
            )
            assert not merged
            second, merged = await memory_service.save(
                core,
                "user",
                "f",
                content="用户叫 小明。",
                tag="normal",
                layer="permanent",
                importance=0.8,
            )
            assert merged
            assert second["id"] == first["id"]
            assert second["content"] == "用户叫 小明。"
            assert second["importance"] == 0.8
            assert second["refreshed_at"] >= first["refreshed_at"]
            other_layer, merged = await memory_service.save(
                core,
                "user",
                "f",
                content="用户叫 小明。",
                tag="normal",
                layer="long_term",
            )
            assert not merged
            assert other_layer["id"] != first["id"]
            assert len(await memory_service.list_alive(core, "f")) == 2
            events = await memory_service.list_events(core, "f")
            merged_event = next(item for item in events if item["actor"] == "system")
            assert merged_event["action"] == "update"
            assert "dedup_merge" in merged_event["after_json"]
        finally:
            await core.close()

    asyncio.run(verify())


def test_memory_short_term_expiry_and_layer_changes(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            record, _ = await memory_service.save(
                core,
                "user",
                "f",
                content="今天有点累",
                tag="normal",
                layer="short_term",
            )
            assert record["expires_at"] is not None
            changed = await memory_service.update(core, "user", record["id"], layer="long_term")
            assert changed["expires_at"] is None
            changed = await memory_service.update(core, "user", record["id"], layer="short_term")
            assert changed["expires_at"] is not None
            await core.write("memory", "memories", "create", {
                "friend_id": "f",
                "tag": "normal",
                "layer": "short_term",
                "content": "已经过期",
                "importance": 0.5,
                "expires_at": "2000-01-01T00:00:00Z",
                "refreshed_at": "2000-01-01T00:00:00Z",
            })
            assert all(item["content"] != "已经过期" for item in await memory_service.list_alive(core, "f"))
            purged = await memory_service.purge_expired(core)
            assert purged >= 1
        finally:
            await core.close()

    asyncio.run(verify())


def test_memory_selection_quotas_freshness_and_keyword_hit():
    now = datetime(2026, 12, 24, tzinfo=UTC)
    memories = [
        {
            "id": f"p{i}",
            "layer": "pinned",
            "content": f"pinned-{i}",
            "importance": 0.5,
            "created_at": "2026-01-01T00:00:00Z",
            "refreshed_at": "2026-01-01T00:00:00Z",
        }
        for i in range(205)
    ]
    memories += [
        {
            "id": f"perm-{i}",
            "layer": "permanent",
            "content": f"permanent-{i}",
            "importance": 0.9 if i < 8 else 0.1,
            "created_at": f"2026-12-{i + 1:02d}T00:00:00Z",
            "refreshed_at": f"2026-12-{i + 1:02d}T00:00:00Z",
        }
        for i in range(9)
    ]
    memories += [
        {
            "id": f"long-{i}",
            "layer": "long_term",
            "content": f"long-{i}",
            "importance": 0.9,
            "created_at": "2026-12-01T00:00:00Z",
            "refreshed_at": "2026-12-01T00:00:00Z",
        }
        for i in range(8)
    ]
    memories += [
        {
            "id": "rare",
            "layer": "long_term",
            "content": "最近在准备 zephyr 项目",
            "importance": 0.1,
            "created_at": "2025-01-01T00:00:00Z",
            "refreshed_at": "2025-01-01T00:00:00Z",
        },
        {
            "id": "short",
            "layer": "short_term",
            "content": "zephyr today",
            "importance": 1.0,
            "created_at": "2026-12-24T00:00:00Z",
            "refreshed_at": "2026-12-24T00:00:00Z",
        },
    ]
    selected = memory_service.select_memories(memories, now=now, focus_text="zephyr")
    ids = [item["id"] for item in selected]
    assert sum(item["layer"] == "pinned" for item in selected) == 200
    assert sum(item["layer"] == "permanent" for item in selected) == 8
    assert "rare" in ids
    assert "short" not in ids
    assert "perm-8" not in ids


def test_memory_catchup_uses_watermark_known_memories_and_dedup(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
            await memory_service.save(
                core,
                "agent",
                "f",
                content="用户叫小明",
                tag="normal",
                layer="long_term",
            )
            await core.write("friend", "friend_states", "create", {"friend_id": "f"})
            await core.write("chat", "messages", "create", {
                "friend_id": "f",
                "role": "user",
                "kind": "chat",
                "content": "我叫小明，最近在学 Rust",
                "proactive": 0,
                "status": "completed",
                "created_at": "2026-12-24T11:50:00Z",
            })
            await core.write("chat", "messages", "create", {
                "friend_id": "f",
                "role": "assistant",
                "kind": "chat",
                "content": "记住了",
                "proactive": 0,
                "status": "completed",
                "created_at": "2026-12-24T11:51:00Z",
            })
            prompts: list[str] = []

            async def fake_complete(_config, messages):
                prompts.append(messages[0]["content"])
                return json.dumps([
                    {"content": "用户叫 小明。", "layer": "long_term", "importance": 0.5},
                    {"content": "用户最近在学 Rust", "layer": "long_term", "importance": 0.7},
                ], ensure_ascii=False)

            stats = await memory_catchup.run_for_friend(
                core,
                {"id": "f", "name": "测试"},
                SimpleNamespace(base_url="", api_key="test", model="test"),
                now=now,
                complete=fake_complete,
            )
            assert stats == {"scanned": 2, "saved": 2, "merged": 1}
            assert "用户叫小明" in prompts[0]
            alive = await memory_service.list_alive(core, "f")
            assert {item["content"] for item in alive} == {"用户叫 小明。", "用户最近在学 Rust"}
            state = (await core.read(
                "friend", "friend_states", filter={"friend_id": "f"}, limit=1,
            ))["items"][0]
            assert state["last_catchup_at"] == "2026-12-24T11:51:00Z"
            again = await memory_catchup.run_for_friend(
                core,
                {"id": "f", "name": "测试"},
                SimpleNamespace(base_url="", api_key="test", model="test"),
                now=now,
                complete=fake_complete,
            )
            assert again["scanned"] == 0
        finally:
            await core.close()

    asyncio.run(verify())


def test_memory_reflection_writes_episodes_updates_state_and_injects_notes(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
            await core.write("friend", "friend_states", "create", {
                "friend_id": "f",
                "energy": 0.4,
                "open_loops_json": "[\"旧的挂念\"]",
            })
            for index, (role, content, stamp) in enumerate([
                ("user", "我今天把拖了很久的事做完了", "2026-12-24T11:40:00Z"),
                ("assistant", "听起来你终于松了一口气", "2026-12-24T11:41:00Z"),
                ("user", "嗯，你刚才其实误会我意思了", "2026-12-24T11:42:00Z"),
                ("assistant", "抱歉，我理解偏了", "2026-12-24T11:43:00Z"),
            ]):
                await core.write("chat", "messages", "create", {
                    "id": f"reflect-{index}",
                    "friend_id": "f",
                    "role": role,
                    "kind": "chat",
                    "content": content,
                    "proactive": 0,
                    "status": "completed",
                    "created_at": stamp,
                })

            async def fake_complete(_config, messages):
                assert "reflect-2" in messages[1]["content"]
                return json.dumps({
                    "episodes": [{
                        "summary": "他完成了拖延很久的事",
                        "meaning": "他需要被肯定，不是被分析",
                        "tone": "轻松",
                        "unresolved": "",
                        "importance": 0.7,
                        "confidence": 0.8,
                        "evidence": ["终于松了一口气"],
                        "source_message_ids": ["reflect-0", "reflect-1"],
                    }],
                    "insights": [{
                        "summary": "被理解比被建议更重要",
                        "meaning": "先接住再回应",
                        "confidence": 0.7,
                        "evidence": ["你刚才其实误会我意思了"],
                        "source_message_ids": ["reflect-2"],
                    }],
                    "corrections": [{
                        "summary": "刚才把松一口气误解成需要建议",
                        "meaning": "下次先确认他的感受",
                        "confidence": 0.9,
                        "evidence": ["你刚才其实误会我意思了"],
                        "source_message_ids": ["reflect-2"],
                    }],
                    "state_delta": {
                        "energy": 0.65,
                        "intent": "靠近",
                        "inner_note": "以后先听他说完",
                        "relationship_note": "更靠近了一点",
                        "open_loops_add": ["问问他做完后的感受"],
                        "open_loops_resolve": ["旧的挂念"],
                    },
                }, ensure_ascii=False)

            stats = await memory_reflection.run_for_friend(
                core,
                {"id": "f", "name": "测试"},
                SimpleNamespace(base_url="", api_key="test", model="test"),
                now=now,
                complete=fake_complete,
            )
            assert stats == {"scanned": 4, "episodes": 1, "insights": 1, "corrections": 1}
            stored = (await core.read_all("memory", "friend_episodes", filter={"friend_id": "f"}))["items"]
            assert {item["kind"] for item in stored} == {"episode", "insight", "correction"}
            state = (await core.read(
                "friend", "friend_states", filter={"friend_id": "f"}, limit=1,
            ))["items"][0]
            assert state["energy"] == 0.65
            assert state["inner_note"] == "以后先听他说完"
            assert state["last_reflection_at"] == "2026-12-24T11:43:00Z"
            assert "旧的挂念" not in state["open_loops_json"]
            assert "问问他做完后的感受" in state["open_loops_json"]
            notes = await episodes.prompt_sections(core, "f")
            assert "他完成了拖延很久的事" in notes["episodes"]
            assert "被理解比被建议更重要" in notes["understanding"]
            again = await memory_reflection.run_for_friend(
                core,
                {"id": "f", "name": "测试"},
                SimpleNamespace(base_url="", api_key="test", model="test"),
                now=now,
                complete=fake_complete,
            )
            assert again["scanned"] == 0
        finally:
            await core.close()

    asyncio.run(verify())


def test_local_embedding_backfills_hybrid_recall_and_cleans_deleted_memory(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            target, _ = await memory_service.save(
                core,
                "agent",
                "f",
                content="用户最近在准备408考研资料",
                tag="normal",
                layer="long_term",
                importance=0.1,
            )
            for index in range(8):
                await memory_service.save(
                    core,
                    "agent",
                    "f",
                    content=f"无关的长期记忆 {index}",
                    tag="normal",
                    layer="long_term",
                    importance=0.9,
                )
            assert await embedding.backfill(core, limit=20) >= 1
            hits = await embedding.vector_hits(core, "f", "上次那个买资料的事")
            assert any(item["id"] == target["id"] for item in hits)
            rows = (await core.read_all("memory", "embeddings", filter={"friend_id": "f"}))["items"]
            assert len(rows) == len(await memory_service.list_alive(core, "f"))
            assert len(embedding.decode_vector(rows[0]["vector"])) == embedding.DIM
            await memory_service.delete(core, "user", target["id"])
            after = (await core.read_all("memory", "embeddings", filter={"friend_id": "f"}))["items"]
            assert all(item["owner_id"] != target["id"] for item in after)
        finally:
            await core.close()

    asyncio.run(verify())


def test_large_history_and_prompt_context_are_not_truncated(host):
    _, database, base = host
    with sqlite3.connect(database) as db:
        db.executemany(
            "INSERT INTO messages (id,friend_id,role,kind,content,proactive,status,created_at,updated_at,origin_device_id,origin_product_id) VALUES (?, 'f','user','chat','hello',0,'completed',?,?,'a','yumeFriend')",
            [(f"m{i:05}", f"2026-12-01T{i:05}", f"2026-12-01T{i:05}") for i in range(10025)],
        )
        db.executemany(
            "INSERT INTO memories (id,friend_id,tag,layer,content,importance,created_at,refreshed_at,updated_at,origin_device_id,origin_product_id) VALUES (?, 'f','normal','pinned',?,0.5,?,?,?,'a','yumeFriend')",
            [(f"p{i:04}", f"pinned-{i}", str(i), str(i), str(i)) for i in range(525)],
        )
        db.execute("INSERT INTO document_chunks (document_id,seq,friend_id,text,created_at) VALUES ('d',0,'f','needle knowledge','z')")

    async def verify():
        core = CoreClient(base + "/core/v1")
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(core=core))})
        try:
            page = await messages(request, "f")
            assert len(page["items"]) == 200
            assert page["items"][-1]["id"] == "m10024"
            previous = await messages(request, "f", page["next_cursor"])
            assert previous["items"][-1]["id"] == "m09824"
            assert not {row["id"] for row in page["items"]} & {row["id"] for row in previous["items"]}
            context = await load_prompt_context(core, "f", "needle")
            assert len(context.memories.splitlines()) == 200
            assert "needle knowledge" in context.knowledge
        finally:
            await core.close()
    asyncio.run(verify())


def test_delete_friend_cleans_all_owned_entities_and_keeps_other_friend(host):
    _client, database, base = host
    # Test fixtures use the real module schemas and real SQLite, including composite keys.
    with sqlite3.connect(database) as db:
        for manifest in (ROOT / "desktop/modules").glob("*.json"):
            for entity in json.loads(manifest.read_text(encoding="utf-8"))["entities"]:
                table = entity["name"]
                if "friend_id" not in entity["columns"]:
                    continue
                columns = db.execute(f'PRAGMA table_info("{table}")').fetchall()
                for friend in ["delete-me", "keep-me"]:
                    values = {}
                    for _, name, kind, required, default, primary in columns:
                        if name == "friend_id":
                            values[name] = friend
                        elif primary or (required and default is None):
                            values[name] = 0 if kind in {"INTEGER", "REAL"} else friend
                    names = ",".join(f'"{name}"' for name in values)
                    db.execute(f'INSERT INTO "{table}" ({names}) VALUES ({",".join("?" for _ in values)})', list(values.values()))
        for friend in ["delete-me", "keep-me"]:
            db.execute("INSERT INTO message_assets (message_id,asset_id,role,position,created_at) VALUES (?,?,'image',0,'now')", (friend, friend))

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            await delete_friend_records(core, "delete-me")
            for manifest in (ROOT / "desktop/modules").glob("*.json"):
                module = json.loads(manifest.read_text(encoding="utf-8"))
                for entity in module["entities"]:
                    if "friend_id" not in entity["columns"]:
                        continue
                    deleted = await core.read(module["module_id"], entity["name"], {"friend_id": "delete-me"})
                    assert not deleted["items"], entity["name"]
                    kept = await core.read(module["module_id"], entity["name"], {"friend_id": "keep-me"})
                    assert kept["items"], entity["name"]
            assert not (await core.read("chat", "message_assets", {"message_id": "delete-me"}))["items"]
            assert (await core.read("chat", "message_assets", {"message_id": "keep-me"}))["items"]
            with sqlite3.connect(database) as db:
                assert db.execute("SELECT COUNT(*) FROM sync_tombstones").fetchone()[0] > 0
        finally:
            await core.close()
    asyncio.run(verify())


def test_duplicate_timestamp_messages_are_paged_once_and_kept_in_order(host):
    _, database, base = host
    with sqlite3.connect(database) as db:
        db.executemany(
            "INSERT INTO messages (id,friend_id,role,kind,content,proactive,status,created_at,updated_at,origin_device_id,origin_product_id) VALUES (?, 'f','user','chat','hello',0,'completed','same','same','a','yumeFriend')",
            [(f"same-{index:04}",) for index in range(405)],
        )

    async def verify():
        core = CoreClient(base + "/core/v1")
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(core=core))})
        try:
            page = await messages(request, "f")
            previous = await messages(request, "f", page["next_cursor"])
            assert page["items"][-1]["id"] == "same-0404"
            assert previous["items"][-1]["id"] == "same-0204"
            assert not {row["id"] for row in page["items"]} & {row["id"] for row in previous["items"]}
        finally:
            await core.close()
    asyncio.run(verify())


def test_style_profile_changes_merge_rollback_reset(host):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            specs = await load_tool_specs(core)
            assert any(spec["function"]["name"] == "reflect_speech" for spec in specs)
            await core.write("friend", "friends", "create", {
                "id": "f",
                "name": "测试朋友",
                "personality": "人格原文",
                "custom_instructions": "",
            })
            request = Request({
                "type": "http",
                "app": SimpleNamespace(state=SimpleNamespace(core=core)),
            })
            patched = await patch_friend(
                request,
                "f",
                FriendPatch(avatar_description="短发，常穿深色外套。"),
            )
            assert patched["avatar_description"] == "短发，常穿深色外套。"
            assert patched["personality"] == "人格原文"
            await core.write("chat", "messages", "create", {
                "id": "feedback-user",
                "friend_id": "f",
                "role": "user",
                "kind": "chat",
                "content": "你刚才太长了，像写报告",
                "proactive": 0,
                "status": "completed",
                "created_at": "2026-12-24T11:59:00Z",
            })
            await core.write("chat", "messages", "create", {
                "id": "feedback-assistant",
                "friend_id": "f",
                "role": "assistant",
                "kind": "chat",
                "content": "第一段。第二段。第三段。",
                "proactive": 0,
                "status": "completed",
                "created_at": "2026-12-24T11:58:00Z",
            })
            first = await style_service.apply_changes(
                core,
                "f",
                [
                    {"action": "add", "section": "length", "lesson": "日常回复短一点，不要写小作文"},
                    {"action": "add", "section": "tone", "lesson": "语气自然，像朋友聊天"},
                ],
                summary="手动编辑",
                event_type="manual",
            )
            assert first["version"] == 1
            manual_event = next(
                item for item in await style_service.list_events(core, "f")
                if item["event_type"] == "manual"
            )
            assert manual_event["user_text"] == "你刚才太长了，像写报告"
            assert "第一段" in manual_event["assistant_excerpt"]
            tool_result, _ = await execute_tool(
                core,
                "reflect_speech",
                {
                    "changes": [
                        {
                            "action": "add",
                            "section": "length",
                            "lesson": "日常回复短一点，不要写小作文。",
                        }
                    ],
                    "summary": "补记反馈",
                },
                "f",
            )
            assert tool_result["ok"] is True
            assert tool_result["applied"][0]["action"] == "reinforced"
            assert tool_result["applied"][0]["hits"] == 2
            profile = await style_service.get_profile(core, "f")
            assert len(profile["sections"]["length"]) == 1
            assert profile["version"] == 2
            reflect_event = next(
                item for item in await style_service.list_events(core, "f")
                if item["event_type"] == "reflect"
            )
            rolled = await style_service.rollback_event(core, "f", reflect_event["id"])
            assert rolled["version"] == 3
            restored = await style_service.get_profile(core, "f")
            assert restored["sections"]["length"][0]["hits"] == 1
            events = await style_service.list_events(core, "f")
            assert [item["event_type"] for item in events[:3]] == ["rollback", "reflect", "manual"]
            reset = await style_service.reset_profile(core, "f")
            assert reset["version"] == 4
            assert all(not rows for rows in (await style_service.get_profile(core, "f"))["sections"].values())
            assert style_service.looks_like_explicit_feedback("你说话太像AI了，也太长")
            assert not style_service.looks_like_explicit_feedback("这个视频太长")
        finally:
            await core.close()

    asyncio.run(verify())


def test_prompt_keeps_persona_priority_samples_style_and_final_anchor():
    from yumefriend.context import PromptContext

    context = PromptContext(
        memories="- [pinned] 用户不吃香菜",
        expression="- 今天也辛苦了，先把饭吃了再说。",
        style="## 长度\n- [abcd1234] 日常回复短一点",
    )
    friend = {
        "name": "小Y",
        "personality": "人格正文：嘴硬心软，说话短。",
        "custom_instructions": "说话习惯：叫她小Y，不用客服腔。",
        "avatar_description": "短发，常穿深色外套。",
        "temperature": 0.9,
    }
    system = build_prompt(
        friend,
        [],
        context,
        tool_specs=[{"type": "function", "function": {"name": "reflect_speech", "description": "说话方式"}}],
    )[0]["content"]
    assert "永远优先于这一节" in system
    assert "对话不是问答反射" in system
    assert "学语气、句长、用词和态度" in system
    assert "不是这一轮的临时提醒" in system
    assert "section 只能用" in system
    order = [
        "# 你是谁",
        "# 你的说话习惯",
        "# 你说话的规矩",
        "# 你的样子",
        "# 你的表达样本",
        "# 你学到的说话方式",
        "# 你记得的事",
        "# 后台能力",
        "# 最后记住",
        "# 现在",
    ]
    positions = [system.index(marker) for marker in order]
    assert positions == sorted(positions)
    assert "人设永远优先于上面那些事务性规则" in system
    tool_specs = [{"type": "function", "function": {"name": "reflect_speech", "description": "说话方式"}}]
    reminded = build_prompt(
        friend,
        [{"role": "user", "content": "你说话太长了，短一点"}],
        context,
        tool_specs=tool_specs,
    )
    assert reminded[-1]["role"] == "user"
    assert reminded[-2]["role"] == "system"
    assert "reflect_speech" in reminded[-2]["content"]
    plain = build_prompt(
        friend,
        [{"role": "user", "content": "今天好累"}],
        context,
        tool_specs=tool_specs,
    )
    assert plain[-1]["role"] == "user"


def test_persona_polish_uses_model_and_does_not_save(host, monkeypatch):
    _, _, base = host

    async def verify():
        core = CoreClient(base + "/core/v1")
        try:
            await core.write("friend", "friends", "create", {
                "id": "persona-friend",
                "name": "小Y",
                "personality": "原人格",
                "custom_instructions": "",
            })
            for key, value in [
                ("llm_base_url", "http://127.0.0.1:1/v1"),
                ("llm_api_key", "test"),
                ("llm_model", "test-model"),
            ]:
                await core.write("settings", "settings", "create", {
                    "scope": "product",
                    "owner_id": "yumeFriend",
                    "key": key,
                    "value_json": json.dumps(value),
                })
            captured: dict[str, object] = {}

            class FakeCompletions:
                async def create(self, **kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(content="# 身份背景\n测试润色")
                            )
                        ]
                    )

            class FakeClient:
                def __init__(self, **_kwargs):
                    self.chat = SimpleNamespace(completions=FakeCompletions())
                    self.closed = False

                async def close(self):
                    self.closed = True

            clients: list[FakeClient] = []

            def fake_openai(**_kwargs):
                client = FakeClient()
                clients.append(client)
                return client

            monkeypatch.setattr(chat_module, "AsyncOpenAI", fake_openai)
            request = Request({
                "type": "http",
                "app": SimpleNamespace(state=SimpleNamespace(core=core)),
            })
            result = await polish_friend_persona(
                request,
                "persona-friend",
                PersonaPolishDraft(name="小Y", draft="嘴硬心软，爱吐槽"),
            )
            assert result["personality"] == "# 身份背景\n测试润色"
            assert captured["temperature"] == 0.6
            messages = captured["messages"]
            assert "# 身份背景" in messages[0]["content"]
            assert "# 性格" in messages[0]["content"]
            assert "# 说话习惯" in messages[0]["content"]
            assert "# 你对对方的态度" in messages[0]["content"]
            assert "# 示例对话" in messages[0]["content"]
            assert "500～1500" in messages[0]["content"]
            assert "2000" in messages[0]["content"]
            assert "小Y" in messages[1]["content"]
            assert "嘴硬心软，爱吐槽" in messages[1]["content"]
            assert clients[0].closed
            saved = (await core.read(
                "friend", "friends", filter={"id": "persona-friend"}, limit=1
            ))["items"][0]
            assert saved["personality"] == "原人格"
            with pytest.raises(HTTPException) as error:
                await polish_friend_persona(
                    request,
                    "persona-friend",
                    PersonaPolishDraft(name="小Y", draft="   "),
                )
            assert error.value.status_code == 400
        finally:
            await core.close()

    asyncio.run(verify())
