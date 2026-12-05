import asyncio
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.requests import Request

from yumefriend.context import load_prompt_context
from yumefriend.core import CoreClient
from yumefriend.main import delete_friend_records, messages

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def host(tmp_path):
    jar = Path(os.getenv(
        "YUMECORE_HOST_JAR", str(ROOT.parent / "yumeCore/build/libs/yumeCoreHost.jar"),
    ))
    assert jar.is_file(), "先在 yumeCore 执行 hostJar，或设置 YUMECORE_HOST_JAR"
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
    write("memory", "memories", {"friend_id": "f", "kind": "fact", "layer": "long_term", "content": "allowed"})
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


def test_large_history_and_prompt_context_are_not_truncated(host):
    _, database, base = host
    with sqlite3.connect(database) as db:
        db.executemany(
            "INSERT INTO messages (id,friend_id,role,kind,content,proactive,status,created_at,updated_at,origin_device_id,origin_product_id) VALUES (?, 'f','user','chat','hello',0,'completed',?,?,'a','yumeFriend')",
            [(f"m{i:05}", f"2026-12-01T{i:05}", f"2026-12-01T{i:05}") for i in range(10025)],
        )
        db.executemany(
            "INSERT INTO memories (id,friend_id,kind,layer,content,importance,created_at,updated_at,origin_device_id,origin_product_id) VALUES (?, 'f','fact','pinned',?,0.5,?,?,'a','yumeFriend')",
            [(f"p{i:04}", f"pinned-{i}", str(i), str(i)) for i in range(525)],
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
            assert len(context.memories.splitlines()) == 525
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
