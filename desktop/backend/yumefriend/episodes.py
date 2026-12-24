from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from yumefriend.core import CoreClient

VALID_KINDS = ("episode", "insight", "correction")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _json_list(value: Any, *, limit: int = 8) -> str:
    if not isinstance(value, (list, tuple)):
        return "[]"
    items: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in items:
            items.append(text[:300])
        if len(items) >= limit:
            break
    return json.dumps(items, ensure_ascii=False)


async def list_recent(
    core: CoreClient,
    friend_id: str,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    result = await core.read_all(
        "memory",
        "friend_episodes",
        filter={"friend_id": friend_id},
        limit=500,
    )
    items = [item for item in result.get("items", []) if not item.get("deleted_at")]
    items.sort(key=lambda item: item.get("occurred_at") or "", reverse=True)
    return items[:limit]


async def save(
    core: CoreClient,
    friend_id: str,
    *,
    kind: str,
    summary: str,
    meaning: str | None = None,
    tone: str | None = None,
    unresolved: str | None = None,
    importance: float = 0.5,
    confidence: float = 0.5,
    evidence: Any = None,
    source_message_ids: Any = None,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    if kind not in VALID_KINDS:
        raise ValueError(f"非法 episode kind：{kind}")
    summary = str(summary or "").strip()
    if not summary:
        raise ValueError("episode summary 不能为空")
    existing = await list_recent(core, friend_id, limit=500)
    for item in existing:
        if item.get("kind") == kind and item.get("summary") == summary:
            return item
    now = _now()
    result = await core.write(
        "memory",
        "friend_episodes",
        "create",
        {
            "friend_id": friend_id,
            "kind": kind,
            "summary": summary[:1000],
            "meaning": str(meaning or "").strip() or None,
            "tone": str(tone or "").strip()[:80] or None,
            "unresolved": str(unresolved or "").strip()[:500] or None,
            "importance": max(0.0, min(1.0, float(importance))),
            "confidence": max(0.0, min(1.0, float(confidence))),
            "evidence_json": _json_list(evidence),
            "source_message_ids_json": _json_list(source_message_ids),
            "occurred_at": occurred_at or now,
            "created_at": now,
        },
    )
    return result["record"]


async def prompt_sections(core: CoreClient, friend_id: str) -> dict[str, str]:
    rows = await list_recent(core, friend_id, limit=20)
    if not rows:
        return {"episodes": "", "understanding": "", "uncertain": ""}
    episodes = [row for row in rows if row.get("kind") == "episode"][:4]
    insights = [row for row in rows if row.get("kind") == "insight"]
    corrections = [row for row in rows if row.get("kind") == "correction"][:3]
    sure = [row for row in insights if float(row.get("confidence") or 0.0) >= 0.6][:4]
    unsure = [row for row in insights if float(row.get("confidence") or 0.0) < 0.6][:3]

    def line(row: dict[str, Any]) -> str:
        text = row.get("summary") or ""
        meaning = row.get("meaning")
        unresolved = row.get("unresolved")
        if meaning:
            text += f"（对你来说：{meaning}）"
        if unresolved:
            text += f"（还挂着：{unresolved}）"
        return f"- {text}"

    return {
        "episodes": "\n".join(line(row) for row in episodes),
        "understanding": "\n".join(line(row) for row in corrections + sure),
        "uncertain": "\n".join(line(row) for row in unsure),
    }
