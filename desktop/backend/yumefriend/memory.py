from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from yumefriend.core import CoreClient

VALID_TAGS = ("normal", "notebook")
VALID_LAYERS = ("pinned", "permanent", "long_term", "short_term")

DEDUP_WINDOW = 30
DEDUP_THRESHOLD = 0.85
SHORT_TERM_DAYS = 7
DELETED_RETENTION_DAYS = 30

PINNED_LIMIT = 200
PERMANENT_TOP_N = 8
LONG_TERM_TOP_N = 8
MEMORY_TOKEN_BUDGET = 3000
FRESHNESS_HALF_LIFE_DAYS = 30.0

KEYWORD_HIT_TOP_N = 12
KEYWORD_TOKEN_BUDGET = 1200
KEYWORD_MAX_DF = 3
KEYWORD_MAX_CANDIDATES = 80

LAYER_DECISION_RULES = """【怎么选 layer —— 从上往下判断，命中就停】
1. 用户明确让你记住的（“记住…”“别忘了…”“帮我记一下…”）→ `pinned`
2. 这条过一年也依然成立吗？（名字、生日、家人、工作、长期口味或习惯）→ `permanent`
3. 这条只是这阵子的状态吗？（最近在学/在做的事、某个计划、某段经历、近况）→ `long_term`
4. 只在这几天有意义、很快就没用（今天心情、刚才的临时安排）→ `short_term`
5. 拿不准 → `long_term`"""

LAYER_EDIT_RULES = """【改记忆 / 删记忆 —— 命中下面的才做，不在下面的一律别动】
你只能改自己记下的 `normal` 记忆；`notebook` 是用户亲手写的，不能替用户改。
该改 layer（升 / 降级）：
1. 用户明确要求 → 照办。
2. 它其实过一年也成立 → 改成 `permanent`。
3. 它其实只是这阵子的状态 → 改成 `long_term`。
4. 它其实只在这几天有意义 → 改成 `short_term`。
用户钉的 `pinned` 不能拿“我觉得不重要”当理由降级。
该删：
1. 用户明确让你删 → 删。
2. 这条是你自己写错的 / 已经作废的 → 删。
3. 别的都不许删；“觉得不重要”不是理由。"""

_LATIN_RUN = re.compile(r"[A-Za-z0-9_]{2,}")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_KEYWORD_STOPWORDS = frozenset(
    ["你的", "我的", "他的", "她的", "它的", "我们", "你们", "他们", "它们", "咱们", "这个", "那个", "这些", "那些", "什么", "怎么", "为什么", "可以", "不是", "没有", "一个", "自己", "现在", "今天", "昨天", "明天", "后天", "刚才", "因为", "所以", "但是", "然后", "还是", "已经", "就是", "觉得", "知道", "这样", "那样", "可能", "应该", "真的", "其实", "而且", "或者", "如果", "一下", "时候", "东西", "这里", "那里", "出来", "起来", "有点", "一点", "一些", "很想", "想跟", "跟你", "跟你聊", "的话", "的时候", "什么的", "是不是", "有没有", "怎么办", "怎么样"]
)


def now_utc() -> str:
    return datetime.now(UTC).isoformat()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _normalized(text: str) -> str:
    return re.sub(r"[\s，。、！？!?,.;:：；「」（）()\[\]【】\"'~～\-—_]+", "", text).lower()


def similarity(left: str, right: str) -> float:
    a, b = _normalized(left), _normalized(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def memory_score(item: dict[str, Any], now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    stamp = parse_time(item.get("refreshed_at")) or parse_time(item.get("created_at"))
    if stamp is None:
        freshness = 1.0
    else:
        age_days = max(0.0, (now - stamp).total_seconds() / 86400.0)
        freshness = 1.0 / (1.0 + age_days / FRESHNESS_HALF_LIFE_DAYS)
    return float(item.get("importance") or 0.0) * freshness


def format_memory_line(item: dict[str, Any]) -> str:
    return f"- [{item.get('layer', 'long_term')}] {item.get('content', '')}"


def estimate_tokens(text: str) -> int:
    return max(1, len(text))


def focus_keywords(text: str) -> list[str]:
    words: list[str] = []
    for match in _LATIN_RUN.finditer(text or ""):
        words.append(match.group(0).lower())
    for match in _CJK_RUN.finditer(text or ""):
        run = match.group(0)
        for index in range(len(run) - 2):
            gram = run[index : index + 3]
            if gram not in _KEYWORD_STOPWORDS:
                words.append(gram)
    unique: list[str] = []
    seen: set[str] = set()
    for word in words:
        if word in seen:
            continue
        seen.add(word)
        unique.append(word)
        if len(unique) >= KEYWORD_MAX_CANDIDATES:
            break
    return unique


def _keyword_matched(
    memories: Iterable[dict[str, Any]],
    focus_text: str,
    *,
    now: datetime,
    exclude_ids: set[str],
    limit: int = KEYWORD_HIT_TOP_N,
    budget_tokens: int = KEYWORD_TOKEN_BUDGET,
) -> list[dict[str, Any]]:
    keywords = focus_keywords(focus_text)
    if not keywords:
        return []
    pool = [
        item
        for item in memories
        if not item.get("deleted_at")
        and item.get("layer") != "short_term"
        and (item.get("content") or "")
    ]
    if not pool:
        return []
    lowered = [(item, (item.get("content") or "").lower()) for item in pool]
    doc_freq = {word: sum(1 for _, body in lowered if word in body) for word in keywords}
    keywords = [word for word in keywords if doc_freq[word] > 0]
    if not keywords:
        return []
    total = len(lowered)
    scored: list[tuple[float, float, str, dict[str, Any]]] = []
    for item, body in lowered:
        if item.get("id") in exclude_ids:
            continue
        hits = [word for word in keywords if word in body]
        if not hits or not any(doc_freq[word] <= KEYWORD_MAX_DF for word in hits):
            continue
        weight = sum(math.log(1.0 + total / (1.0 + doc_freq[word])) for word in hits)
        scored.append((weight, memory_score(item, now), item.get("created_at") or "", item))
    scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]), reverse=True)
    picked: list[dict[str, Any]] = []
    used = 0
    for _, _, _, item in scored:
        cost = estimate_tokens(format_memory_line(item))
        if used + cost > budget_tokens:
            continue
        used += cost
        picked.append(item)
        if len(picked) >= limit:
            break
    return picked


def select_memories(
    memories: Iterable[dict[str, Any]],
    *,
    now: datetime | None = None,
    focus_text: str | None = None,
    budget_tokens: int = MEMORY_TOKEN_BUDGET,
    extra_memories: Iterable[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    alive = [item for item in memories if not item.get("deleted_at")]

    def ranked(layer: str, limit: int) -> list[dict[str, Any]]:
        picked = [item for item in alive if item.get("layer") == layer]
        picked.sort(
            key=lambda item: (memory_score(item, now), item.get("created_at") or ""),
            reverse=True,
        )
        return picked[:limit]

    pinned = ranked("pinned", PINNED_LIMIT)
    kept = list(pinned)
    used = estimate_tokens("# 你记得的事")
    for item in ranked("permanent", PERMANENT_TOP_N) + ranked("long_term", LONG_TERM_TOP_N):
        cost = estimate_tokens(format_memory_line(item))
        if used + cost > budget_tokens:
            break
        used += cost
        kept.append(item)
    if focus_text:
        kept.extend(
            _keyword_matched(
                alive,
                focus_text,
                now=now,
                exclude_ids={item["id"] for item in kept},
            )
        )
    seen = {item["id"] for item in kept}
    for item in extra_memories:
        if item.get("id") in seen:
            continue
        seen.add(item.get("id"))
        kept.append(item)
    return kept


async def record_event(
    core: CoreClient,
    friend_id: str,
    memory_id: str | None,
    actor: str,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    await core.write(
        "memory",
        "memory_events",
        "create",
        {
            "id": str(uuid.uuid4()),
            "friend_id": friend_id,
            "memory_id": memory_id,
            "actor": actor,
            "action": action,
            "before_json": json.dumps(before, ensure_ascii=False) if before else None,
            "after_json": json.dumps(after, ensure_ascii=False) if after else None,
            "created_at": now_utc(),
        },
    )


async def list_alive(core: CoreClient, friend_id: str) -> list[dict[str, Any]]:
    result = await core.read_all(
        "memory",
        "memories",
        filter={"friend_id": friend_id},
        limit=500,
    )
    now = datetime.now(UTC)
    return [
        item
        for item in result.get("items", [])
        if not item.get("deleted_at")
        and (
            item.get("layer") != "short_term"
            or (parse_time(item.get("expires_at")) or datetime.min.replace(tzinfo=UTC)) > now
        )
    ]


async def purge_expired(core: CoreClient) -> int:
    result = await core.read_all("memory", "memories", limit=500)
    now = datetime.now(UTC)
    expired = [
        item
        for item in result.get("items", [])
        if not item.get("deleted_at")
        and item.get("layer") == "short_term"
        and (parse_time(item.get("expires_at")) or now) <= now
    ]
    for item in expired:
        await core.write("memory", "memories", "delete", {"id": item["id"]})
    return len(expired)


async def read_one(
    core: CoreClient,
    memory_id: str,
    friend_id: str | None = None,
) -> dict[str, Any]:
    result = await core.read(
        "memory",
        "memories",
        filter={"id": memory_id},
        limit=1,
    )
    items = result.get("items", [])
    if not items or items[0].get("deleted_at"):
        raise ValueError("memory not found")
    item = items[0]
    if friend_id is not None and item.get("friend_id") != friend_id:
        raise ValueError("memory not found")
    return item


async def save(
    core: CoreClient,
    actor: str,
    friend_id: str,
    *,
    content: str,
    tag: str = "normal",
    layer: str = "long_term",
    context: str | None = None,
    importance: float = 0.5,
) -> tuple[dict[str, Any], bool]:
    if tag not in VALID_TAGS:
        raise ValueError(f"非法 tag：{tag}")
    if layer not in VALID_LAYERS:
        raise ValueError(f"非法 layer：{layer}")
    content = content.strip()
    if not content:
        raise ValueError("记忆内容不能为空")
    importance = max(0.0, min(1.0, float(importance)))

    alive = await list_alive(core, friend_id)
    best: dict[str, Any] | None = None
    best_score = 0.0
    same_layer = [item for item in alive if item.get("layer") == layer]
    same_layer.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    for candidate in same_layer[:DEDUP_WINDOW]:
        score = similarity(candidate.get("content") or "", content)
        if score > best_score:
            best, best_score = candidate, score

    now = now_utc()
    if best is not None and best_score >= DEDUP_THRESHOLD:
        before = {
            "content": best.get("content", ""),
            "importance": float(best.get("importance") or 0.0),
        }
        merged_importance = max(float(best.get("importance") or 0.0), importance)
        patch: dict[str, Any] = {
            "id": best["id"],
            "content": content,
            "importance": merged_importance,
            "refreshed_at": now,
            "updated_at": now,
        }
        if context:
            patch["context"] = context
        result = await core.write("memory", "memories", "update", patch)
        record = result["record"]
        await record_event(
            core,
            friend_id,
            best["id"],
            "system",
            "update",
            before,
            {
                "content": content,
                "importance": merged_importance,
                "reason": "dedup_merge",
            },
        )
        return record, True

    expires_at = (
        (datetime.now(UTC) + timedelta(days=SHORT_TERM_DAYS)).isoformat()
        if layer == "short_term"
        else None
    )
    result = await core.write(
        "memory",
        "memories",
        "create",
        {
            "friend_id": friend_id,
            "tag": tag,
            "layer": layer,
            "content": content,
            "context": context,
            "importance": importance,
            "expires_at": expires_at,
            "created_at": now,
            "refreshed_at": now,
        },
    )
    record = result["record"]
    await record_event(
        core,
        friend_id,
        record["id"],
        actor,
        "create",
        None,
        {
            "content": record.get("content", ""),
            "tag": record.get("tag", tag),
            "layer": record.get("layer", layer),
            "importance": float(record.get("importance") or importance),
        },
    )
    return record, False


async def update(
    core: CoreClient,
    actor: str,
    memory_id: str,
    *,
    friend_id: str | None = None,
    content: str | None = None,
    importance: float | None = None,
    layer: str | None = None,
) -> dict[str, Any]:
    current = await read_one(core, memory_id, friend_id)
    if actor == "agent" and current.get("tag") == "notebook":
        raise ValueError("notebook 记忆只能由用户修改")
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    patch: dict[str, Any] = {"id": memory_id}

    if content is not None:
        text = content.strip()
        if not text:
            raise ValueError("记忆内容不能为空")
        if text != current.get("content"):
            before["content"] = current.get("content", "")
            after["content"] = text
            patch["content"] = text
    if importance is not None:
        value = max(0.0, min(1.0, float(importance)))
        if value != float(current.get("importance") or 0.0):
            before["importance"] = float(current.get("importance") or 0.0)
            after["importance"] = value
            patch["importance"] = value
    if layer is not None:
        if layer not in VALID_LAYERS:
            raise ValueError(f"非法 layer：{layer}")
        if layer != current.get("layer"):
            before["layer"] = current.get("layer")
            after["layer"] = layer
            patch["layer"] = layer
            if layer == "short_term":
                patch["expires_at"] = (
                    (datetime.now(UTC) + timedelta(days=SHORT_TERM_DAYS)).isoformat()
                )
            else:
                patch["expires_at"] = None
    if not before:
        return current
    now = now_utc()
    patch["updated_at"] = now
    result = await core.write("memory", "memories", "update", patch)
    record = result["record"]
    await record_event(core, current["friend_id"], memory_id, actor, "update", before, after)
    return record


async def delete(
    core: CoreClient,
    actor: str,
    memory_id: str,
    *,
    friend_id: str | None = None,
) -> None:
    current = await read_one(core, memory_id, friend_id)
    if actor == "agent" and current.get("tag") == "notebook":
        raise ValueError("notebook 记忆只能由用户删除")
    await core.write("memory", "memories", "delete", {"id": memory_id})
    from yumefriend import embedding

    await embedding.delete_memory_embedding(core, memory_id)
    await record_event(
        core,
        current["friend_id"],
        memory_id,
        actor,
        "delete",
        {"content": current.get("content", ""), "layer": current.get("layer"), "deleted": False},
        {"deleted": True},
    )


def layer_counts(items: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts = {layer: 0 for layer in VALID_LAYERS}
    for item in items:
        if item.get("layer") in counts and not item.get("deleted_at"):
            counts[item["layer"]] += 1
    return counts


async def search(
    core: CoreClient,
    friend_id: str,
    *,
    layer: str | None = None,
    tag: str | None = None,
    text: str | None = None,
    sort: str = "recent",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
    if sort not in {"recent", "importance", "created"}:
        raise ValueError("sort 只支持 recent / importance / created")
    alive = await list_alive(core, friend_id)
    counts = layer_counts(alive)
    filtered = [
        item
        for item in alive
        if (not layer or item.get("layer") == layer)
        and (not tag or item.get("tag") == tag)
        and (not text or text.casefold() in (item.get("content") or "").casefold())
    ]
    if sort == "importance":
        filtered.sort(key=lambda item: float(item.get("importance") or 0.0), reverse=True)
    elif sort == "created":
        filtered.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    else:
        filtered.sort(key=lambda item: item.get("refreshed_at") or "", reverse=True)
    total = len(filtered)
    return filtered[offset : offset + limit], total, counts


async def recall(
    core: CoreClient,
    friend_id: str,
    query: str,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    alive = await list_alive(core, friend_id)
    keywords = [part for part in re.split(r"[\s，。、！？!?,.;:：；]+", query or "") if part]
    if not keywords:
        return []
    strict = [
        item
        for item in alive
        if any(word.casefold() in (item.get("content") or "").casefold() for word in keywords)
    ]
    strict.sort(key=lambda item: memory_score(item), reverse=True)
    if len(strict) >= limit:
        return strict[:limit]
    seen = {item["id"] for item in strict}
    rest = [
        item
        for item in alive
        if item["id"] not in seen and item.get("layer") in {"pinned", "permanent", "long_term"}
    ]
    rest.sort(key=lambda item: item.get("refreshed_at") or "", reverse=True)
    return (strict + rest)[:limit]


async def list_events(
    core: CoreClient,
    friend_id: str,
    *,
    memory_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    result = await core.read_all(
        "memory",
        "memory_events",
        filter={"friend_id": friend_id},
        limit=500,
    )
    items = [item for item in result.get("items", []) if not item.get("deleted_at")]
    if memory_id:
        items = [item for item in items if item.get("memory_id") == memory_id]
    items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return items[:limit]
