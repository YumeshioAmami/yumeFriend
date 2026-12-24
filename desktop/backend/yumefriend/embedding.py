from __future__ import annotations

import asyncio
import base64
import hashlib
import math
import struct
import unicodedata
from typing import Any

from loguru import logger

from yumefriend import RESOURCES_DIR
from yumefriend import memory as memory_service
from yumefriend.core import CoreClient

MODEL = "bge-small-zh-v1.5-int8"
DIM = 512
MIN_SIMILARITY = 0.45
VECTOR_TOP_K = 12
BACKFILL_BATCH = 64
BACKFILL_SECONDS = 120
BACKFILL_START_DELAY = 20

_model_root = RESOURCES_DIR / "embedding"
if not _model_root.is_dir():
    _model_root = RESOURCES_DIR / "resources" / "embedding"
_model_path = _model_root / "model_int8.onnx"
_vocab_path = _model_root / "vocab.txt"
_session: Any = None
_vocab: dict[str, int] | None = None
_load_failed = False


def content_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def encode_vector(vector: list[float]) -> str:
    raw = struct.pack(f"<{len(vector)}f", *vector)
    return base64.b64encode(raw).decode("ascii")


def decode_vector(value: str) -> list[float]:
    raw = base64.b64decode(value)
    return list(struct.unpack(f"<{len(raw) // 4}f", raw))


def _ready() -> bool:
    global _session, _vocab, _load_failed
    if _session is not None and _vocab is not None:
        return True
    if _load_failed:
        return False
    try:
        import onnxruntime as ort

        if not _model_path.is_file() or not _vocab_path.is_file():
            raise FileNotFoundError("缺少本地向量模型或词表")
        _vocab = {
            word: index
            for index, word in enumerate(
                _vocab_path.read_text(encoding="utf-8").splitlines()
            )
        }
        _session = ort.InferenceSession(
            str(_model_path),
            providers=["CPUExecutionProvider"],
        )
        return True
    except Exception as exc:  # noqa: BLE001
        _load_failed = True
        logger.warning("本地向量模型不可用，回忆退回关键词：{}", exc)
        return False


def _is_chinese(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x20000 <= code <= 0x2A6DF
        or 0xF900 <= code <= 0xFAFF
    )


def _is_punctuation(ch: str) -> bool:
    return ch == "_" or unicodedata.category(ch).startswith("P")


def _split_basic(text: str) -> list[str]:
    out: list[str] = []
    current: list[str] = []
    for ch in text:
        if ch == " ":
            if current:
                out.append("".join(current))
                current.clear()
        elif _is_punctuation(ch):
            if current:
                out.append("".join(current))
                current.clear()
            out.append(ch)
        else:
            current.append(ch)
    if current:
        out.append("".join(current))
    return out


def _word_piece(word: str, vocab: dict[str, int]) -> list[int]:
    if not word:
        return []
    result: list[int] = []
    start = 0
    while start < len(word):
        end = len(word)
        found = -1
        while end > start:
            piece = word[start:end] if start == 0 else "##" + word[start:end]
            item = vocab.get(piece)
            if item is not None:
                found = item
                break
            end -= 1
        if found < 0:
            result.append(vocab.get("[UNK]", 100))
            return result
        result.append(found)
        start = end
    return result


def _tokenize(text: str) -> list[int]:
    assert _vocab is not None
    normalized = []
    for ch in text:
        if ch in {"\u0000", "\uFFFD"}:
            continue
        if ch in {"\t", "\n", "\r"} or ch.isspace():
            normalized.append(" ")
        elif _is_chinese(ch):
            normalized.extend((" ", ch, " "))
        else:
            normalized.append(ch)
    ids = [_vocab.get("[CLS]", 101)]
    for piece in _split_basic("".join(normalized)):
        if not piece.strip():
            continue
        ids.extend(_word_piece(piece, _vocab))
        if len(ids) >= 510:
            break
    ids.append(_vocab.get("[SEP]", 102))
    return ids[:512]


def embed_text(text: str) -> list[float] | None:
    if not _ready():
        return None
    assert _session is not None
    ids = _tokenize(text)
    if not ids:
        return None
    try:
        import numpy as np

        input_ids = np.asarray([ids], dtype=np.int64)
        attention = np.ones_like(input_ids, dtype=np.int64)
        token_types = np.zeros_like(input_ids, dtype=np.int64)
        outputs = _session.run(
            ["last_hidden_state"],
            {
                "input_ids": input_ids,
                "attention_mask": attention,
                "token_type_ids": token_types,
            },
        )
        cls = [float(value) for value in outputs[0][0][0]]
        norm = math.sqrt(sum(value * value for value in cls)) or 1e-12
        return [value / norm for value in cls]
    except Exception as exc:  # noqa: BLE001
        logger.warning("本地向量推理失败：{}", exc)
        return None


async def backfill(core: CoreClient, *, limit: int = BACKFILL_BATCH) -> int:
    if not _ready():
        return 0
    memories = await core.read_all("memory", "memories", limit=1_000_000)
    rows = await core.read_all(
        "memory",
        "embeddings",
        filter={"owner_type": "memory", "model": MODEL},
        limit=1_000_000,
    )
    known = {item.get("owner_id"): item for item in rows.get("items", [])}
    changed = 0
    for memory in memories.get("items", []):
        if memory.get("deleted_at") or memory.get("layer") == "short_term":
            continue
        content = memory.get("content") or ""
        digest = content_hash(content)
        existing = known.get(memory["id"])
        if existing and existing.get("content_hash") == digest:
            continue
        vector = await asyncio.to_thread(embed_text, content)
        if vector is None:
            return changed
        data = {
            "owner_type": "memory",
            "owner_id": memory["id"],
            "friend_id": memory["friend_id"],
            "model": MODEL,
            "dim": len(vector),
            "content_hash": digest,
            "vector": encode_vector(vector),
        }
        if existing:
            await core.write("memory", "embeddings", "update", data)
        else:
            await core.write("memory", "embeddings", "create", data)
        changed += 1
        if changed >= limit:
            break
    return changed


async def delete_memory_embedding(core: CoreClient, memory_id: str) -> None:
    rows = await core.read_all(
        "memory",
        "embeddings",
        filter={"owner_type": "memory", "owner_id": memory_id, "model": MODEL},
        limit=10,
    )
    for row in rows.get("items", []):
        await core.write(
            "memory",
            "embeddings",
            "delete",
            {
                "owner_type": row["owner_type"],
                "owner_id": row["owner_id"],
                "model": row["model"],
            },
        )


async def delete_friend_embeddings(core: CoreClient, friend_id: str) -> None:
    rows = await core.read_all(
        "memory",
        "embeddings",
        filter={"friend_id": friend_id},
        limit=1_000_000,
    )
    for row in rows.get("items", []):
        await core.write(
            "memory",
            "embeddings",
            "delete",
            {
                "owner_type": row["owner_type"],
                "owner_id": row["owner_id"],
                "model": row["model"],
            },
        )


async def vector_hits(
    core: CoreClient,
    friend_id: str,
    query: str,
    *,
    exclude_ids: set[str] | None = None,
    limit: int = VECTOR_TOP_K,
    min_similarity: float = MIN_SIMILARITY,
) -> list[dict[str, Any]]:
    if not query.strip() or not _ready():
        return []
    query_vector = await asyncio.to_thread(embed_text, query)
    if query_vector is None:
        return []
    alive = [
        item
        for item in await memory_service.list_alive(core, friend_id)
        if item.get("layer") != "short_term"
    ]
    by_id = {item["id"]: item for item in alive}
    rows = await core.read_all(
        "memory",
        "embeddings",
        filter={"friend_id": friend_id, "owner_type": "memory", "model": MODEL},
        limit=1_000_000,
    )
    excluded = exclude_ids or set()
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows.get("items", []):
        owner_id = row.get("owner_id")
        memory = by_id.get(owner_id)
        if memory is None or owner_id in excluded:
            continue
        vector = decode_vector(row.get("vector") or "")
        if len(vector) != len(query_vector):
            continue
        score = sum(left * right for left, right in zip(query_vector, vector, strict=True))
        if score >= min_similarity:
            scored.append((score, memory))
    scored.sort(key=lambda entry: entry[0], reverse=True)
    return [memory for _, memory in scored[:limit]]


async def hybrid_recall(
    core: CoreClient,
    friend_id: str,
    query: str,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    keyword_hits = await memory_service.recall(core, friend_id, query, limit=limit)
    seen = {item["id"] for item in keyword_hits}
    merged = list(keyword_hits)
    for item in await vector_hits(core, friend_id, query, exclude_ids=seen, limit=VECTOR_TOP_K):
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        merged.append(item)
        if len(merged) >= limit:
            break
    return merged[:limit]


async def backfill_loop(core: CoreClient) -> None:
    await asyncio.sleep(BACKFILL_START_DELAY)
    while True:
        try:
            await backfill(core)
        except Exception as exc:  # noqa: BLE001
            logger.warning("记忆向量回填失败：{}", exc)
        await asyncio.sleep(BACKFILL_SECONDS)
