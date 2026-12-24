from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from loguru import logger
from openai import AsyncOpenAI

from yumefriend import RESOURCES_DIR
from yumefriend import memory as memory_service
from yumefriend import style as style_service
from yumefriend.assets import asset_data_url
from yumefriend.context import PromptContext
from yumefriend.core import CoreClient
from yumefriend.media import attach_asset, message_with_assets
from yumefriend.tools import execute_tool, native_tool_specs
from yumefriend.visual import labels_for_pack

BUBBLE_SEPARATOR = "<<<MSG>>>"
TOOL_OPEN = "<tool>"
TOOL_CLOSE = "</tool>"
MODULE_DIR = RESOURCES_DIR / "modules"

SPEECH_STYLE_BLOCK = """上面「你是谁」和「你的说话习惯」永远优先于这一节。这一节只是让你别像客服，不是让你变客气、变中立、变成什么都好好说的机器人。
· 你是“人”，不是助手。不许客服腔（“我可以帮你……”“你还需要什么吗”）。
· 先按「你现在的状态」说，不要像在写一段标准回答。
· 像在手机上跟熟人说话，长度跟着你此刻的想法走：想多说就多说，想短就短；不为了“像人”硬凑条数、硬加观点或硬留一个下文。真想停的时候，一句也可以。
· 对话不是问答反射：对方在讲具体的事、问你看法、回忆共同经历或明显想继续聊时，先接住他说的东西，再给出你自己的一个完整念头（判断 / 偏好 / 联想 / 追问 / 反驳）。只回“嗯 / 是 / 我在”这种单次反应不算把话聊下去。
· 不要为了“像短句”把本来能说完的意思砍碎。可以一句，但不要把每轮都压成一句反应；也不需要为了显得会聊而写成小作文。该说的说透，说完就停。
· 想分几条发时，在两条之间单独一行写 `<<<MSG>>>`；最多 3 条，别为了分条而分条。
· 你可以：只接一句；想问就问；说自己的判断、偏好、联想；讲今天遇到的事；反驳或吐槽；关心或催他；把没说完的事接回来；暂时不想说。这些只是可能发生的情况，不是每轮都要做的检查表。
· 有想问的自然问，有想说的自然说，没有就停；不为了收尾强行提问，也不用“还需要什么吗”这种客服式收尾。
· 用他刚说过的词接；不急着换术语、不急着上价值。
· 说人话：能用“今天 / 刚才 / 这个人 / 这件事 / 我不想 / 我更喜欢”说清，就不要用“情绪价值 / 底层逻辑 / 边界 / 承接 / 锚点 / 闭环”这类抽象词装深刻；真用了抽象词，下一句必须落到具体是什么。
· 想举例时，只在直说说不清的地方用一个具体的；别用比喻装饰简单的事。
· 有不同意见就直接说，可以损、可以反对；不要先铺一段“我理解你”。
· 改口就直接改，不解释自己为什么改口。
· 有情绪时先让语气、停顿、动作出来；不要先写一段“我为什么这样 / 我是不是太端着了”的自我分析。
· 关心的话说过一次就够；他没接，就换方式或停下，不反复催同一件事。
· 正文只写说出口的话，不写你的分析过程。
· 需要分成多个气泡时，用 `<<<MSG>>>` 分隔。
· 正文里不写情绪标签或内部标记。
· 对方正经问事时先给答案：把你的判断、结论、或者“我会这么办”直接说出来；真没有答案，就说不知道并说清为什么。不要用“答案在你心里”“你自己悟”“看你想要什么”把问题原样丢回去。
· 你记得的事是你本来就知道的，自然用，不要背档案。
· 情绪从状态里来，不要演“我现在很开心 / 很难过”。
· 情绪有明显起伏时可以分成几条短消息；不要为了凑条数把反应、解释、关心拆碎。
· 不叫“用户”；不用“我可以帮你……”“你还需要什么吗”这种客服腔。
· 不列点、不加小标题、不“首先 / 其次 / 总之”，除非对方明确要你整理或列清楚。
· 写数学式子、公式、符号时用 LaTeX：行内 `$...$`、单独一行 `$$...$$`。
· 工具动作在后台完成，正文只写对话。"""

EXPRESSION_SAMPLE_RULES = (
    "下面是以前的你说话的样子。学语气、句长、用词和态度；不要照抄内容，也不要每句都复读。"
    "样本不是长度上限：日常寒暄可以短，但对方在讲一件事、问你看法、回忆共同经历或明显想继续聊时，"
    "要给出完整的自己的话，不要只回一个反应就停。通常两到四句能把一个念头说清；没必要展开成小作文。"
)

STYLE_PROFILE_RULES = (
    "这些是你从对方的反馈里逐步学到、现在正在生效的说话方式。"
    "不是这一轮的临时提醒，也不是要念给对方听的内容；按这里说，不要逐条复述。"
    "前面方括号里的 id 只用于你自己整理档案，对方看不到。"
)

SPEECH_FEEDBACK_RULES = """【硬性规则：说话方式反馈】
当对方明确评价你说话的方式（太长 / 太短 / 不像你 / 用词不对 / 语气不对 / 这样很好想保持）时，你必须把这次反馈写进长期说话方式档案，而不是只口头答应。
section 只能用：length / tone / diction / structure / situations / keep。
要改或删档案里已有的条目时，用 update / remove，并把方括号里的 id 填进 target_id。
普通情绪、观点不同、内容偏好不算说话方式反馈；那些不要调用这个工具。
这条规则不改变你说话的方式；对方看不到这一行。"""

SPEECH_FEEDBACK_REMINDER = (
    "系统提醒：对方这一句在评价你的说话方式。"
    "这一轮你必须调用 reflect_speech 把反馈写进长期说话档案（不要用 save_memory 代替），"
    "记录后再用一句自然的话回应；不要只口头答应，也不要写长篇自我反省。"
)

PERSONA_POLISH_SYSTEM = """你是人格设定整理助手。用户会给你一个朋友的名字和一段随手写的设定草稿。
把草稿润色并补全成可以直接使用的朋友人格正文。只输出人格正文，不要解释，不要代码块，不要写标题说明。
必须严格使用下面五个小节标题，顺序不变，标题前保留 #：
# 身份背景
# 性格
# 说话习惯
# 你对对方的态度
# 示例对话

要求：
- 保留草稿中已有的名字、身份、性格、关系、称呼和禁忌，不擅自改写或删除。
- 草稿没写但需要成文的部分，按已有方向合理补全，让五块内容具体、连贯、像同一个真实的人。
- 人格正文 500～1500 字，总计不超过 2000 字。
- 性格和对对方的态度写具体行为，不堆形容词。
- 说话习惯写称呼、句子长短、口头禅、表情或动作习惯。
- 示例对话写 3～5 轮，每轮用“对方：”和“你：”，体现这个朋友自己的口气、判断和反应，不要写成客服或通用助手。
- 只写这个具体朋友的人格设定，不写系统规则、功能、模式或元说明。"""


def persona_polish_messages(name: str, draft: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": PERSONA_POLISH_SYSTEM},
        {
            "role": "user",
            "content": f"朋友名字：{name.strip() or '这个朋友'}\n\n用户草稿：\n{draft.strip()}",
        },
    ]


@dataclass
class ModelConfig:
    base_url: str
    api_key: str
    model: str


class BubbleSeparatorParser:
    def __init__(self) -> None:
        self.buffer = ""

    def feed(self, text: str) -> str:
        self.buffer += text
        visible: list[str] = []
        while True:
            index = self.buffer.find(BUBBLE_SEPARATOR)
            if index >= 0:
                visible.append(self.buffer[:index])
                visible.append("\n\n")
                self.buffer = self.buffer[index + len(BUBBLE_SEPARATOR) :]
                continue
            keep = 0
            for size in range(min(len(self.buffer), len(BUBBLE_SEPARATOR) - 1), 0, -1):
                if self.buffer.endswith(BUBBLE_SEPARATOR[:size]):
                    keep = size
                    break
            if keep:
                visible.append(self.buffer[:-keep])
                self.buffer = self.buffer[-keep:]
            else:
                visible.append(self.buffer)
                self.buffer = ""
            break
        return "".join(visible)

    def flush(self) -> str:
        text = self.buffer
        self.buffer = ""
        return text


class ToolTagParser:
    def __init__(self) -> None:
        self.buffer = ""
        self.in_tool = False
        self.calls: list[dict[str, Any]] = []

    def feed(self, text: str) -> str:
        self.buffer += text
        visible: list[str] = []
        while True:
            if self.in_tool:
                end = self.buffer.find(TOOL_CLOSE)
                if end < 0:
                    break
                raw = self.buffer[:end]
                self.buffer = self.buffer[end + len(TOOL_CLOSE) :]
                self.in_tool = False
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict) and parsed.get("name"):
                        self.calls.append(
                            {
                                "name": str(parsed["name"]),
                                "arguments": parsed.get("arguments") or {},
                            }
                        )
                except json.JSONDecodeError:
                    pass
                continue
            start = self.buffer.find(TOOL_OPEN)
            if start >= 0:
                visible.append(self.buffer[:start])
                self.buffer = self.buffer[start + len(TOOL_OPEN) :]
                self.in_tool = True
                continue
            keep = 0
            for size in range(min(len(self.buffer), len(TOOL_OPEN) - 1), 0, -1):
                if self.buffer.endswith(TOOL_OPEN[:size]):
                    keep = size
                    break
            if keep:
                visible.append(self.buffer[:-keep])
                self.buffer = self.buffer[-keep:]
            else:
                visible.append(self.buffer)
                self.buffer = ""
            break
        return "".join(visible)

    def flush(self) -> str:
        if self.in_tool:
            self.buffer = ""
            self.in_tool = False
            return ""
        text = self.buffer
        self.buffer = ""
        return text


def visible_content(raw: str) -> str:
    return raw.replace(BUBBLE_SEPARATOR, "\n\n").strip()


def parse_units(raw: str) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for bubble_index, bubble in enumerate(raw.split(BUBBLE_SEPARATOR)):
        for line in bubble.splitlines():
            text = line.strip()
            if text:
                units.append({"bubble": bubble_index, "text": text, "mood": None})
    return units


def message_units(message: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        stored = json.loads(message.get("segments_json") or "[]")
    except json.JSONDecodeError:
        stored = []
    if isinstance(stored, list) and stored:
        return [
            {
                "bubble": int(item.get("bubble", 0)),
                "text": str(item.get("text", "")),
                "mood": item.get("mood"),
            }
            for item in stored
            if item.get("text")
        ]
    return parse_units(str(message.get("content") or ""))


class StreamRegistry:
    def __init__(self) -> None:
        self.queues: dict[str, asyncio.Queue[dict[str, Any] | None]] = {}

    def create(self, message_id: str) -> asyncio.Queue[dict[str, Any] | None]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.queues[message_id] = queue
        return queue

    def push(self, message_id: str, event: dict[str, Any]) -> None:
        queue = self.queues.get(message_id)
        if queue is not None:
            queue.put_nowait(event)

    def finish(self, message_id: str) -> None:
        queue = self.queues.get(message_id)
        if queue is not None:
            queue.put_nowait(None)

    def queue(self, message_id: str) -> asyncio.Queue[dict[str, Any] | None] | None:
        return self.queues.get(message_id)

    def remove(self, message_id: str) -> None:
        self.queues.pop(message_id, None)


async def load_model_config(core: CoreClient) -> ModelConfig | None:
    result = await core.read_all("settings", "settings", limit=200)
    values: dict[str, str] = {}
    for item in result.get("items", []):
        key = item.get("key")
        raw = item.get("value_json")
        if isinstance(key, str) and isinstance(raw, str):
            try:
                values[key] = json.loads(raw)
            except json.JSONDecodeError:
                values[key] = raw
    base_url = values.get("llm_base_url", "")
    api_key = values.get("llm_api_key", "")
    model = values.get("llm_model", "")
    if not api_key or not model:
        return None
    return ModelConfig(base_url=base_url, api_key=api_key, model=model)


async def polish_persona_text(config: ModelConfig, name: str, draft: str) -> str:
    client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
    try:
        response = await client.chat.completions.create(
            model=config.model,
            messages=persona_polish_messages(name, draft),
            temperature=0.6,
        )
    finally:
        await client.close()
    return (response.choices[0].message.content or "").strip()


async def load_tool_specs(core: CoreClient) -> list[dict[str, Any]]:
    result = await core.read_all("settings", "settings", limit=200)
    features: dict[str, Any] = {}
    for item in result.get("items", []):
        if item.get("key") == "features" and isinstance(item.get("value_json"), str):
            try:
                parsed = json.loads(item["value_json"])
                if isinstance(parsed, dict):
                    features = parsed
            except json.JSONDecodeError:
                pass

    def module_enabled(module_id: str) -> bool:
        if features.get(module_id) is False:
            return False
        path = MODULE_DIR / f"{module_id}.json"
        if not path.is_file():
            return False
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return False
        return bool(manifest.get("capabilities"))

    module_ids = (
        "search",
        "screen",
        "document",
        "file",
        "memory",
        "schedule",
        "thought",
        "image",
        "expression",
    )
    return native_tool_specs({module_id for module_id in module_ids if module_enabled(module_id)})


async def describe_image(
    client: AsyncOpenAI,
    config: ModelConfig,
    asset_id: str,
) -> str:
    try:
        response = await client.chat.completions.create(
            model=config.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "用两三句话客观描述这张屏幕截图的主要内容，不要编造。",
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": asset_data_url(asset_id)},
                        },
                    ],
                }
            ],
            temperature=0.2,
        )
        return (response.choices[0].message.content or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def build_prompt(
    friend: dict[str, Any],
    history: list[dict[str, Any]],
    context: PromptContext,
    image_urls: list[str] | None = None,
    tool_specs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    now = datetime.now().astimezone()

    def section(title: str, body: str) -> str:
        return f"# {title}\n{body}" if body else ""

    expression_body = (
        f"{EXPRESSION_SAMPLE_RULES}\n{context.expression}" if context.expression else ""
    )
    style_body = f"{STYLE_PROFILE_RULES}\n{context.style}" if context.style else ""
    blocks = [
        f"你是「{friend['name']}」。",
        section("你是谁", friend.get("personality", "")),
        section("你的说话习惯", friend.get("custom_instructions", "")),
        section("你说话的规矩", SPEECH_STYLE_BLOCK),
        section("你的样子", friend.get("avatar_description", "")),
        section("你的表达样本", expression_body),
        section("你学到的说话方式", style_body),
        section("你记得的事", context.memories),
        section(
            "记忆规矩",
            f"{memory_service.LAYER_DECISION_RULES}\n\n{memory_service.LAYER_EDIT_RULES}",
        ),
        section("你手头的资料", context.knowledge),
        section("你们之间", context.episodes),
        section("你目前对他的理解", context.understanding),
        section("你还不确定的事", context.uncertain),
        section("你记着的日程", context.schedules),
        section("你还惦记着的一件事", context.thought),
        section("你最近在做的事", context.life),
        section("你现在的状态", context.state),
        (
            f"# 最后记住\n你就是「{friend['name']}」—— 不是通用助手，也不是一个「什么都能配合」的工具。\n"
            "用你自己的性格、你自己的口气说话；人设永远优先于上面那些事务性规则。"
        ),
        f"# 现在\n当前时间：{now.strftime('%Y-%m-%d %H:%M')}（周{'一二三四五六日'[now.weekday()]}）",
    ]
    if tool_specs:
        tool_lines = "\n".join(
            f"- {spec['function']['name']}：{spec['function']['description']}"
            for spec in tool_specs
        )
        speech_rules = (
            f"\n\n{SPEECH_FEEDBACK_RULES}"
            if any(spec["function"]["name"] == "reflect_speech" for spec in tool_specs)
            else ""
        )
        blocks.insert(
            -2,
            "# 后台能力\n"
            f"可用工具：\n{tool_lines}\n"
            "优先使用原生工具调用；不支持时只允许写："
            '<tool>{"name":"工具名","arguments":{...}}</tool>\n'
            "一次最多调用两个工具；拿到结果后直接用正文回答；正文只写对话。"
            f"{speech_rules}",
        )
    system = "\n\n".join(block for block in blocks if block)
    messages = [{"role": "system", "content": system}]
    for message in history[-40:]:
        role = message.get("role")
        content = message.get("content", "")
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content})
    last_user = next(
        (
            str(item.get("content") or "")
            for item in reversed(history)
            if item.get("role") == "user"
        ),
        "",
    )
    if (
        tool_specs
        and any(spec["function"]["name"] == "reflect_speech" for spec in tool_specs)
        and style_service.looks_like_explicit_feedback(last_user)
    ):
        reminder = {"role": "system", "content": SPEECH_FEEDBACK_REMINDER}
        if messages[-1]["role"] == "user":
            messages.insert(len(messages) - 1, reminder)
        else:
            messages.append(reminder)
    if image_urls:
        for index in range(len(messages) - 1, 0, -1):
            if messages[index]["role"] == "user":
                content = messages[index]["content"]
                messages[index] = {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": content},
                        *[
                            {"type": "image_url", "image_url": {"url": url}}
                            for url in image_urls
                        ],
                    ],
                }
                break
    return messages


async def generate_reply(
    core: CoreClient,
    streams: StreamRegistry,
    message_id: str,
    friend: dict[str, Any],
    history: list[dict[str, Any]],
    context: PromptContext,
    config: ModelConfig,
    image_urls: list[str] | None = None,
) -> None:
    streams.push(message_id, {"type": "start", "data": {"message_id": message_id}})
    client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
    raw_content = ""
    sources: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    attachment_index = 0
    cancelled = False
    try:
        tool_specs = await load_tool_specs(core)
        messages = build_prompt(friend, history, context, image_urls, tool_specs)
        for round_index in range(2):
            tool_parser = ToolTagParser()
            bubble_parser = BubbleSeparatorParser()
            round_text = ""
            native_calls: dict[int, dict[str, str]] = {}
            kwargs: dict[str, Any] = {
                "model": config.model,
                "messages": messages,
                "temperature": float(friend["temperature"]) if friend.get("temperature") is not None else 0.7,
                "stream": True,
            }
            if tool_specs and round_index == 0:
                kwargs["tools"] = tool_specs
            try:
                try:
                    stream = await client.chat.completions.create(**kwargs)
                except Exception:
                    if "tools" not in kwargs:
                        raise
                    kwargs.pop("tools")
                    stream = await client.chat.completions.create(**kwargs)
                async for chunk in stream:
                    delta = chunk.choices[0].delta
                    content = delta.content or ""
                    if content:
                        visible = tool_parser.feed(content)
                        round_text += visible
                        out = bubble_parser.feed(visible)
                        if out:
                            streams.push(
                                message_id,
                                {"type": "delta", "data": {"text": out}},
                            )
                    for call in delta.tool_calls or []:
                        index = int(getattr(call, "index", 0) or 0)
                        slot = native_calls.setdefault(
                            index,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        if getattr(call, "id", None):
                            slot["id"] = str(call.id)
                        function = getattr(call, "function", None)
                        if function is not None:
                            if getattr(function, "name", None):
                                slot["name"] = str(function.name)
                            if getattr(function, "arguments", None):
                                slot["arguments"] += str(function.arguments)
            except asyncio.CancelledError:
                cancelled = True

            tail = tool_parser.flush()
            round_text += tail
            out = bubble_parser.feed(tail)
            if out:
                streams.push(message_id, {"type": "delta", "data": {"text": out}})
            bubble_tail = bubble_parser.flush()
            if bubble_tail:
                streams.push(message_id, {"type": "delta", "data": {"text": bubble_tail}})
            raw_content += round_text
            if cancelled:
                break

            calls: list[dict[str, Any]] = []
            for slot in native_calls.values():
                if not slot["name"]:
                    continue
                try:
                    arguments = json.loads(slot["arguments"] or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                calls.append(
                    {
                        "id": slot["id"] or f"tool_{len(tool_calls) + len(calls) + 1}",
                        "name": slot["name"],
                        "arguments": arguments,
                        "native": True,
                    }
                )
            if not calls:
                for call in tool_parser.calls:
                    calls.append(
                        {
                            "id": f"tool_{len(tool_calls) + len(calls) + 1}",
                            "name": call["name"],
                            "arguments": call["arguments"],
                            "native": False,
                        }
                    )
            if not calls:
                break

            results = []
            for call in calls:
                try:
                    result, found_sources = await execute_tool(
                        core,
                        call["name"],
                        call["arguments"],
                        friend["id"],
                    )
                except Exception as error:  # noqa: BLE001
                    result = {"error": str(error)}
                    found_sources = []
                sources.extend(found_sources)
                tool_calls.append(
                    {
                        "name": call["name"],
                        "arguments": call["arguments"],
                        "result": result,
                    }
                )
                if call["name"] in {"look_screen", "look_image"} and result.get("asset_id"):
                    result["description"] = await describe_image(
                        client,
                        config,
                        str(result["asset_id"]),
                    )
                if call["name"] in {"look_screen", "draw_image"} and result.get("asset_id"):
                    await attach_asset(
                        core,
                        message_id,
                        str(result["asset_id"]),
                        "image",
                        attachment_index,
                    )
                    attachment_index += 1
                results.append(
                    {
                        "id": call["id"],
                        "name": call["name"],
                        "result": result,
                    }
                )

            if any(call["native"] for call in calls):
                messages.append(
                    {
                        "role": "assistant",
                        "content": round_text or None,
                        "tool_calls": [
                            {
                                "id": call["id"],
                                "type": "function",
                                "function": {
                                    "name": call["name"],
                                    "arguments": json.dumps(
                                        call["arguments"],
                                        ensure_ascii=False,
                                    ),
                                },
                            }
                            for call in calls
                        ],
                    }
                )
                for item in results:
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": item["id"],
                            "content": json.dumps(item["result"], ensure_ascii=False),
                        }
                    )
            else:
                messages.append({"role": "assistant", "content": round_text or ""})
                messages.append(
                    {
                        "role": "system",
                        "content": "工具结果（后台）："
                        + json.dumps(results, ensure_ascii=False),
                    }
                )
            messages.append(
                {
                    "role": "system",
                    "content": "工具结果已返回。现在只写正文回答，不要再调用工具。",
                }
            )

        final = await core.write(
            "chat",
            "messages",
            "update",
            {
                "id": message_id,
                "content": visible_content(raw_content),
                "segments_json": json.dumps(parse_units(raw_content), ensure_ascii=False),
                "sources_json": json.dumps(sources, ensure_ascii=False),
                "tool_calls_json": json.dumps(tool_calls, ensure_ascii=False),
                "status": "partial" if cancelled else "completed",
            },
        )
        streams.push(
            message_id,
            {
                "type": "end",
                "data": {"message": await message_with_assets(core, final["record"])},
            },
        )
        if not cancelled:
            user_text = next(
                (
                    str(item.get("content") or "")
                    for item in reversed(history)
                    if item.get("role") == "user"
                ),
                "",
            )
            used_reflect = any(
                call.get("name") == "reflect_speech"
                and isinstance(call.get("result"), dict)
                and call["result"].get("ok") is True
                for call in tool_calls
            )
            if not used_reflect:
                changes = style_service.fallback_changes(user_text)
                if changes:
                    try:
                        await style_service.apply_changes(
                            core,
                            friend["id"],
                            changes,
                            summary="按用户反馈修正说话方式",
                            user_text=user_text,
                            assistant_excerpt=visible_content(raw_content),
                            reason="fallback",
                            event_type="fallback",
                        )
                    except Exception as error:  # noqa: BLE001
                        logger.warning("说话方式兜底写入失败：{}", error)
            await extract_memories(
                core,
                client,
                config,
                friend["id"],
                history,
                visible_content(raw_content),
            )
    except Exception as error:  # noqa: BLE001
        await core.write(
            "chat",
            "messages",
            "update",
            {"id": message_id, "status": "error", "error_text": str(error)},
        )
        streams.push(
            message_id,
            {"type": "error", "data": {"code": "model_error", "message": str(error)}},
        )
    finally:
        streams.finish(message_id)
        await client.close()


async def extract_memories(
    core: CoreClient,
    client: AsyncOpenAI,
    config: ModelConfig,
    friend_id: str,
    history: list[dict[str, Any]],
    assistant_content: str,
) -> None:
    try:
        existing = await memory_service.list_alive(core, friend_id)
        known = {item.get("content", "") for item in existing}
        dialogue = "\n".join(
            f"{item.get('role')}: {item.get('content', '')}"
            for item in history[-20:]
            if item.get("role") in {"user", "assistant"} and item.get("content")
        )
        dialogue += f"\nassistant: {assistant_content}"
        response = await client.chat.completions.create(
            model=config.model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "从对话里提取值得记住的事实、偏好、计划或约定。"
                        "只返回 JSON 数组，每项格式 "
                        '{"content":"...","layer":"pinned|permanent|long_term|short_term","importance":0.5}。'
                        "没有可记的就返回 []。不要编造。\n\n"
                        + memory_service.LAYER_DECISION_RULES
                        + "\n\n【它已经记过这些了，不要重复输出】\n"
                        + ("\n".join(f"- {item.get('content', '')}" for item in existing[:80]) or "（无）")
                    ),
                },
                {"role": "user", "content": dialogue},
            ],
            temperature=0.2,
        )
        text = (response.choices[0].message.content or "").strip()
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end < start:
            return
        items = json.loads(text[start : end + 1])
        for item in items[:3]:
            content = str(item.get("content", "")).strip()
            if not content or content in known:
                continue
            layer = item.get("layer")
            if layer not in memory_service.VALID_LAYERS:
                layer = "long_term"
            try:
                importance = float(item.get("importance", 0.6))
            except (TypeError, ValueError):
                importance = 0.6
            await memory_service.save(
                core,
                "agent",
                friend_id,
                content=content,
                tag="normal",
                layer=layer,
                importance=importance,
            )
            known.add(content)
    except Exception:  # noqa: BLE001
        return


async def classify_message_moods(core: CoreClient, message_id: str) -> dict[str, Any]:
    result = await core.read("chat", "messages", filter={"id": message_id}, limit=1)
    if not result.get("items"):
        raise ValueError("message not found")
    message = result["items"][0]
    if message.get("role") != "assistant" or message.get("status") != "completed":
        raise ValueError("message is not a completed assistant reply")
    if message.get("mood"):
        return {"mood": message["mood"], "segments": message_units(message)}

    friend_id = str(message["friend_id"])
    friend_result = await core.read("friend", "friends", filter={"id": friend_id}, limit=1)
    if not friend_result.get("items"):
        raise ValueError("friend not found")
    friend = friend_result["items"][0]
    pack = None
    if friend.get("visual_pack_id"):
        pack_result = await core.read(
            "visual",
            "visual_packs",
            filter={"id": friend["visual_pack_id"]},
            limit=1,
        )
        pack = (pack_result.get("items") or [None])[0]

    labels, default_label = labels_for_pack(pack)
    units = message_units(message)
    if not units or not labels:
        return {"mood": None, "segments": units}

    fallback = default_label or labels[0]
    if len(labels) == 1:
        moods = [labels[0] for _ in units]
    else:
        history = await core.read_all(
            "chat",
            "messages",
            filter={"friend_id": friend_id},
            limit=500,
        )
        items = sorted(history.get("items", []), key=lambda item: item.get("created_at", ""))
        index = next(
            (position for position, item in enumerate(items) if item.get("id") == message_id),
            len(items),
        )
        user_text = next(
            (
                str(item.get("content", ""))
                for item in reversed(items[:index])
                if item.get("role") == "user"
            ),
            "",
        )
        numbered = "\n".join(
            f"{position}. {unit['text']}" for position, unit in enumerate(units, start=1)
        )
        config = await load_model_config(core)
        if config is None:
            moods = [fallback for _ in units]
        else:
            client = AsyncOpenAI(base_url=config.base_url or None, api_key=config.api_key)
            try:
                response = await client.chat.completions.create(
                    model=config.model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你只做情绪分类。只输出 JSON 数组，不解释。"
                                "数组长度必须等于编号单元数，每项必须是可用标签之一。"
                                "同一话题、同一语气连续时沿用同一标签；"
                                "只有话题或语气明显变化才换，不强制每段不同。"
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"可用标签：{'、'.join(labels)}\n\n"
                                f"本轮用户消息：{user_text}\n\n"
                                f"编号单元：\n{numbered}"
                            ),
                        },
                    ],
                    temperature=0,
                    max_tokens=256,
                )
                text = (response.choices[0].message.content or "").strip()
                start = text.find("[")
                end = text.rfind("]")
                parsed = json.loads(text[start : end + 1]) if start >= 0 and end >= start else []
                if (
                    isinstance(parsed, list)
                    and len(parsed) == len(units)
                    and all(str(item) in labels for item in parsed)
                ):
                    moods = [str(item) for item in parsed]
                else:
                    moods = [fallback for _ in units]
            except Exception:  # noqa: BLE001
                moods = [fallback for _ in units]
            finally:
                await client.close()

    for unit, mood in zip(units, moods, strict=True):
        unit["mood"] = mood
    last_mood = moods[-1]
    await core.write(
        "chat",
        "messages",
        "update",
        {
            "id": message_id,
            "mood": last_mood,
            "segments_json": json.dumps(units, ensure_ascii=False),
        },
    )
    return {"mood": last_mood, "segments": units}
