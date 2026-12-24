from __future__ import annotations

import copy
import difflib
import json
import re
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from yumefriend.core import CoreClient

SECTION_ORDER = ("length", "tone", "diction", "structure", "situations", "keep")
SECTION_LABELS = {
    "length": "长度",
    "tone": "语气",
    "diction": "用词和口癖",
    "structure": "解释和结构",
    "situations": "不同场景",
    "keep": "做得好的地方",
}
SECTION_LIMITS = {
    "length": 3,
    "tone": 4,
    "diction": 4,
    "structure": 3,
    "situations": 4,
    "keep": 3,
}
MAX_LESSON_CHARS = 60
MAX_CHANGES_PER_CALL = 6
SIMILARITY_MERGE = 0.82

_PUNCT_RE = re.compile(r"[\s，。！？!?、；;：:\"'“”‘’（）()\[\]【】~～…\-—]+")
_STYLE_TERM_RE = re.compile(
    r"(太长|太短|啰嗦|小作文|写报告|太满|太正式|太书面|像\s*ai|ai\s*味|不像你|"
    r"说话方式(?:有点|太|不|改|像|自然|别|怪|问题)|"
    r"表达方式(?:有点|太|不|改|像|自然|别|怪|问题)|"
    r"语气(?:不对|太|有点|自然|冷|硬|软|冲|怪)|"
    r"用词(?:不对|太|有点|怪|生硬)|口癖|"
    r"别(?:再|老|总|一直)?[说用]|别总结|别列|短一点|少说一点|直接说)",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def empty_profile(version: int = 0) -> dict[str, Any]:
    return {
        "version": int(version),
        "sections": {key: [] for key in SECTION_ORDER},
    }


def _normalized(text: str) -> str:
    return _PUNCT_RE.sub("", str(text or "").lower())


def _similarity(left: str, right: str) -> float:
    a, b = _normalized(left), _normalized(right)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def looks_like_explicit_feedback(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw or not _STYLE_TERM_RE.search(raw):
        return False
    if any(word in raw for word in ("你", "妳", "说话", "表达", "语气", "用词", "口癖")):
        return True
    return any(
        phrase in raw
        for phrase in (
            "说话方式",
            "表达方式",
            "像AI",
            "像 AI",
            "AI味",
            "小作文",
            "写报告",
            "别总结",
            "别列",
            "直接说",
            "短一点",
            "语气自然",
            "别老用",
            "别总用",
            "用词",
        )
    )


def fallback_changes(text: str) -> list[dict[str, str]]:
    raw = str(text or "").strip()
    if not looks_like_explicit_feedback(raw):
        return []
    rules: list[tuple[str, str]] = []
    if any(word in raw for word in ("太长", "太满", "啰嗦", "小作文", "写报告", "展开")):
        rules.append(("length", "日常回复先短一点，先接具体事；不要写成小作文或报告"))
    if any(word in raw for word in ("别总结", "别列", "不要总结", "不要列", "直接说", "别分析")):
        rules.append(("structure", "先直接回应，不要总结、列点或做多余分析"))
    if any(word in raw for word in ("别老用", "别总用", "别再用", "口癖", "用词", "本鲸鱼")):
        rules.append(("diction", "少用固定口癖和段子，按当下语境换自然说法"))
    if any(
        word in raw
        for word in ("语气", "像AI", "像 AI", "AI味", "不像你", "太冷", "太硬", "太正式", "自然点")
    ):
        rules.append(("tone", "语气保持自然、像朋友聊天，不要客服腔或报告腔"))
    if any(word in raw for word in ("这样很好", "就这样", "保持", "喜欢这样")):
        rules.append(("keep", "保持现在这种自然的表达方式"))
    if not rules:
        rules.append(("tone", "按当下语境自然说话，不要用客服腔或报告腔"))
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for section, lesson in rules:
        if section in seen:
            continue
        seen.add(section)
        out.append(
            {
                "action": "add",
                "section": section,
                "lesson": lesson,
                "why": "用户明确反馈了表达方式，模型没有调用工具时的兜底",
            }
        )
    return out[:2]


def _clean_lesson(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        raise ValueError("lesson 不能为空")
    if len(text) > MAX_LESSON_CHARS:
        raise ValueError(f"lesson 不能超过 {MAX_LESSON_CHARS} 字")
    return text


def _clean_change(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TypeError("changes 里的每一项都必须是对象")
    action = str(raw.get("action") or "").strip().lower()
    section = str(raw.get("section") or "").strip().lower()
    if action not in ("add", "update", "remove"):
        raise ValueError("action 只能是 add / update / remove")
    if section not in SECTION_ORDER:
        raise ValueError(f"section 只能是：{', '.join(SECTION_ORDER)}")
    change = {
        "action": action,
        "section": section,
        "target_id": str(raw.get("target_id") or "").strip(),
        "why": " ".join(str(raw.get("why") or "").split()).strip()[:120],
    }
    if action in ("add", "update"):
        change["lesson"] = _clean_lesson(raw.get("lesson"))
    if action in ("update", "remove") and not change["target_id"]:
        raise ValueError(f"{action} 必须带 target_id")
    return change


def _load_profile(raw: str | None, version_hint: int = 0) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "")
    except (TypeError, ValueError):
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    sections_raw = parsed.get("sections")
    sections: dict[str, list[dict[str, Any]]] = {}
    for key in SECTION_ORDER:
        rows = sections_raw.get(key) if isinstance(sections_raw, dict) else []
        cleaned: list[dict[str, Any]] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            text = str(row.get("text") or "").strip()
            line_id = str(row.get("id") or "").strip()
            if not text or not line_id:
                continue
            cleaned.append(
                {
                    "id": line_id,
                    "text": text[:MAX_LESSON_CHARS],
                    "hits": max(1, int(row.get("hits") or 1)),
                    "created_at": str(row.get("created_at") or ""),
                    "updated_at": str(row.get("updated_at") or ""),
                }
            )
        sections[key] = cleaned[: SECTION_LIMITS[key]]
    try:
        version = max(0, int(parsed.get("version", version_hint)))
    except (TypeError, ValueError):
        version = max(0, int(version_hint))
    return {"version": version, "sections": sections}


def _dump(profile: dict[str, Any]) -> str:
    return json.dumps(profile, ensure_ascii=False, separators=(",", ":"))


def _find_line(profile: dict[str, Any], section: str, line_id: str) -> dict[str, Any] | None:
    return next((line for line in profile["sections"][section] if line["id"] == line_id), None)


def _section_lines_text(profile: dict[str, Any], section: str) -> str:
    lines = profile["sections"][section]
    if not lines:
        return "（空）"
    return "；".join(f"[{line['id']}] {line['text']}" for line in lines)


def _apply_one(profile: dict[str, Any], raw: Any, now: str) -> dict[str, Any]:
    change = _clean_change(raw)
    section = change["section"]
    lines = profile["sections"][section]
    action = change["action"]
    if action == "add":
        lesson = change["lesson"]
        similar = next(
            (line for line in lines if _similarity(line["text"], lesson) >= SIMILARITY_MERGE),
            None,
        )
        if similar is not None:
            similar["text"] = lesson
            similar["hits"] += 1
            similar["updated_at"] = now
            return {
                "action": "reinforced",
                "section": section,
                "line_id": similar["id"],
                "lesson": similar["text"],
                "hits": similar["hits"],
            }
        if len(lines) >= SECTION_LIMITS[section]:
            raise ValueError(
                f"「{SECTION_LABELS[section]}」已满（{SECTION_LIMITS[section]} 条）；"
                f"先 update 或 remove。当前：{_section_lines_text(profile, section)}"
            )
        line = {
            "id": secrets.token_hex(4),
            "text": lesson,
            "hits": 1,
            "created_at": now,
            "updated_at": now,
        }
        lines.append(line)
        return {
            "action": "added",
            "section": section,
            "line_id": line["id"],
            "lesson": lesson,
            "hits": 1,
        }
    target = _find_line(profile, section, change["target_id"])
    if target is None:
        raise ValueError(f"找不到 target_id={change['target_id']!r}")
    if action == "update":
        target["text"] = change["lesson"]
        target["hits"] += 1
        target["updated_at"] = now
        return {
            "action": "updated",
            "section": section,
            "line_id": target["id"],
            "lesson": target["text"],
            "hits": target["hits"],
        }
    lines.remove(target)
    return {
        "action": "removed",
        "section": section,
        "line_id": target["id"],
        "lesson": target["text"],
    }


async def _read_row(core: CoreClient, friend_id: str) -> dict[str, Any] | None:
    result = await core.read(
        "expression",
        "style_profiles",
        filter={"friend_id": friend_id},
        limit=1,
    )
    return (result.get("items") or [None])[0]


async def _latest_feedback_context(
    core: CoreClient,
    friend_id: str,
) -> tuple[str | None, str | None]:
    result = await core.read_all(
        "chat",
        "messages",
        filter={"friend_id": friend_id},
        limit=500,
    )
    rows = sorted(
        result.get("items", []),
        key=lambda item: (item.get("created_at") or "", item.get("id") or ""),
        reverse=True,
    )
    user_text = next(
        (item.get("content") for item in rows if item.get("role") == "user" and item.get("content")),
        None,
    )
    assistant_excerpt = next(
        (
            item.get("content")
            for item in rows
            if item.get("role") == "assistant" and item.get("content")
        ),
        None,
    )
    return user_text, assistant_excerpt


async def get_profile(core: CoreClient, friend_id: str) -> dict[str, Any]:
    row = await _read_row(core, friend_id)
    if row is None:
        return empty_profile()
    return _load_profile(row.get("profile_json"), int(row.get("version") or 0))


async def prompt_note(core: CoreClient, friend_id: str) -> str:
    profile = await get_profile(core, friend_id)
    blocks: list[str] = []
    for key in SECTION_ORDER:
        lines = profile["sections"][key]
        if not lines:
            continue
        blocks.append(f"## {SECTION_LABELS[key]}")
        blocks.extend(f"- [{line['id']}] {line['text']}" for line in lines)
    return "\n".join(blocks)


async def _record_event(
    core: CoreClient,
    friend_id: str,
    *,
    event_type: str,
    summary: str | None,
    changes: list[dict[str, Any]] | None,
    user_text: str | None,
    assistant_excerpt: str | None,
    reason: str | None,
    before_version: int,
    after_version: int,
    before_profile_json: str,
    after_profile_json: str,
) -> str:
    event_id = uuid.uuid4().hex
    await core.write(
        "expression",
        "style_events",
        "create",
        {
            "id": event_id,
            "friend_id": friend_id,
            "event_type": event_type,
            "summary": (summary or "").strip()[:400] or None,
            "changes_json": json.dumps(changes, ensure_ascii=False) if changes else None,
            "user_text": (user_text or "").strip()[:2000] or None,
            "assistant_excerpt": (assistant_excerpt or "").strip()[:2000] or None,
            "reason": (reason or "").strip()[:400] or None,
            "before_version": before_version,
            "after_version": after_version,
            "before_profile_json": before_profile_json,
            "after_profile_json": after_profile_json,
            "created_at": _now(),
        },
    )
    return event_id


async def apply_changes(
    core: CoreClient,
    friend_id: str,
    changes: Any,
    *,
    summary: str | None = None,
    user_text: str | None = None,
    assistant_excerpt: str | None = None,
    reason: str | None = None,
    event_type: str = "reflect",
) -> dict[str, Any]:
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes 至少要有一条")
    if len(changes) > MAX_CHANGES_PER_CALL:
        raise ValueError(f"一次最多改 {MAX_CHANGES_PER_CALL} 条")
    row = await _read_row(core, friend_id)
    before_json = (row or {}).get("profile_json", "")
    before_version = int((row or {}).get("version") or 0)
    before = _load_profile(before_json, before_version)
    working = copy.deepcopy(before)
    now = _now()
    applied = [_apply_one(working, item, now) for item in changes]
    if user_text is None or assistant_excerpt is None:
        auto_user, auto_assistant = await _latest_feedback_context(core, friend_id)
        user_text = user_text or auto_user
        assistant_excerpt = assistant_excerpt or auto_assistant
    after_version = before_version + 1
    working["version"] = after_version
    after_json = _dump(working)
    data = {
        "friend_id": friend_id,
        "profile_json": after_json,
        "version": after_version,
        "updated_at": now,
    }
    if row is None:
        data["created_at"] = now
        await core.write("expression", "style_profiles", "create", data)
    else:
        await core.write("expression", "style_profiles", "update", data)
    event_id = await _record_event(
        core,
        friend_id,
        event_type=event_type,
        summary=summary,
        changes=applied,
        user_text=user_text,
        assistant_excerpt=assistant_excerpt,
        reason=reason,
        before_version=before_version,
        after_version=after_version,
        before_profile_json=_dump(before),
        after_profile_json=after_json,
    )
    return {
        "version": after_version,
        "applied": applied,
        "profile": working,
        "profile_json": after_json,
        "event_id": event_id,
    }


async def reset_profile(
    core: CoreClient,
    friend_id: str,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    row = await _read_row(core, friend_id)
    before_json = (row or {}).get("profile_json", "")
    before_version = int((row or {}).get("version") or 0)
    before = _load_profile(before_json, before_version)
    after_version = before_version + 1
    after = empty_profile(after_version)
    after_json = _dump(after)
    now = _now()
    data = {
        "friend_id": friend_id,
        "profile_json": after_json,
        "version": after_version,
        "updated_at": now,
    }
    if row is None:
        data["created_at"] = now
        await core.write("expression", "style_profiles", "create", data)
    else:
        await core.write("expression", "style_profiles", "update", data)
    event_id = await _record_event(
        core,
        friend_id,
        event_type="reset",
        summary="清空说话方式档案",
        changes=None,
        user_text=None,
        assistant_excerpt=None,
        reason=reason,
        before_version=before_version,
        after_version=after_version,
        before_profile_json=_dump(before),
        after_profile_json=after_json,
    )
    return {"version": after_version, "event_id": event_id, "profile": after, "profile_json": after_json}


async def list_events(core: CoreClient, friend_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    result = await core.read_all(
        "expression",
        "style_events",
        filter={"friend_id": friend_id},
        limit=500,
    )
    items = sorted(result.get("items", []), key=lambda item: item.get("created_at", ""), reverse=True)
    return items[: max(1, min(200, limit))]


async def rollback_event(
    core: CoreClient,
    friend_id: str,
    event_id: str | None = None,
) -> dict[str, Any]:
    events = await list_events(core, friend_id, limit=200)
    source = None
    if event_id:
        source = next((item for item in events if item.get("id") == event_id), None)
    else:
        source = next((item for item in events if item.get("before_profile_json")), None)
    if source is None:
        raise ValueError("找不到这条学习记录")
    row = await _read_row(core, friend_id)
    before_json = (row or {}).get("profile_json", "")
    before_version = int((row or {}).get("version") or 0)
    before = _load_profile(before_json, before_version)
    restored = _load_profile(source.get("before_profile_json"), 0)
    after_version = before_version + 1
    restored["version"] = after_version
    after_json = _dump(restored)
    now = _now()
    data = {
        "friend_id": friend_id,
        "profile_json": after_json,
        "version": after_version,
        "updated_at": now,
    }
    if row is None:
        data["created_at"] = now
        await core.write("expression", "style_profiles", "create", data)
    else:
        await core.write("expression", "style_profiles", "update", data)
    new_event = await _record_event(
        core,
        friend_id,
        event_type="rollback",
        summary=f"撤销学习事件 {source.get('id')}",
        changes=None,
        user_text=None,
        assistant_excerpt=None,
        reason=f"rollback:{source.get('id')}",
        before_version=before_version,
        after_version=after_version,
        before_profile_json=_dump(before),
        after_profile_json=after_json,
    )
    return {
        "version": after_version,
        "event_id": new_event,
        "profile": restored,
        "profile_json": after_json,
    }
