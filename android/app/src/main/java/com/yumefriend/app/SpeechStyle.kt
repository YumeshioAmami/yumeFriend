package com.yumefriend.app

import org.json.JSONObject
import java.time.Instant
import java.util.UUID

data class StyleLine(
    val id: String,
    val text: String,
    val hits: Int = 1,
)

data class StyleProfileData(
    val version: Int = 0,
    val sections: Map<String, List<StyleLine>> = emptyMap(),
) {
    fun lines(section: String): List<StyleLine> = sections[section].orEmpty()
}

data class StyleChangeInput(
    val action: String,
    val section: String,
    val targetId: String? = null,
    val lesson: String? = null,
    val why: String? = null,
)

data class StyleApplied(
    val action: String,
    val section: String,
    val lineId: String,
    val lesson: String,
    val hits: Int,
)

data class StyleEvent(
    val id: String,
    val eventType: String,
    val summary: String,
    val changesJson: String,
    val userText: String,
    val assistantExcerpt: String = "",
    val reason: String = "",
    val beforeVersion: Int,
    val afterVersion: Int,
    val beforeProfileJson: String = "",
    val afterProfileJson: String = "",
    val createdAt: String,
)

object SpeechStyle {
    const val SPEECH_STYLE_BLOCK = """上面「你是谁」和「你的说话习惯」永远优先于这一节。这一节只是让你别像客服，不是让你变客气、变中立、变成什么都好好说的机器人。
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
· 写数学式子、公式、符号时用 LaTeX：行内 `${'$'}...${'$'}`、单独一行 `${'$'}${'$'}...${'$'}${'$'}`。
· 工具动作在后台完成，正文只写对话。"""

    const val EXPRESSION_SAMPLE_RULES =
        "下面是以前的你说话的样子。学语气、句长、用词和态度；不要照抄内容，也不要每句都复读。" +
            "样本不是长度上限：日常寒暄可以短，但对方在讲一件事、问你看法、回忆共同经历或明显想继续聊时，" +
            "要给出完整的自己的话，不要只回一个反应就停。通常两到四句能把一个念头说清；没必要展开成小作文。"

    const val STYLE_PROFILE_RULES =
        "这些是你从对方的反馈里逐步学到、现在正在生效的说话方式。" +
            "不是这一轮的临时提醒，也不是要念给对方听的内容；按这里说，不要逐条复述。" +
            "前面方括号里的 id 只用于你自己整理档案，对方看不到。"

    fun reflectionPrompt(profileNote: String): String = """你是说话方式档案整理器。用户明确评价了朋友刚才的说话方式。
只返回 JSON 对象：{"changes":[...],"summary":"..."}。
changes 为 1~6 条，每条只能是 {"action":"add|update|remove","section":"length|tone|diction|structure|situations|keep","target_id":"已有条目 id（update / remove 必填）","lesson":"最多 60 字的可执行规则（add / update 必填）","why":"为什么改"}。
只能记录说话方式，不改人格，不写普通记忆。普通情绪、观点不同、内容偏好不算说话方式反馈，此时返回 {"changes":[]}。
当前说话方式档案：
${profileNote.ifBlank { "（空）" }}"""

    val SECTIONS = listOf("length", "tone", "diction", "structure", "situations", "keep")
    val LABELS = mapOf(
        "length" to "长度",
        "tone" to "语气",
        "diction" to "用词和口癖",
        "structure" to "解释和结构",
        "situations" to "不同场景",
        "keep" to "做得好的地方",
    )
    val LIMITS = mapOf(
        "length" to 3,
        "tone" to 4,
        "diction" to 4,
        "structure" to 3,
        "situations" to 4,
        "keep" to 3,
    )
    const val MAX_LESSON_CHARS = 60
    const val MAX_CHANGES = 6
    private const val SIMILARITY_MERGE = 0.82

    private val styleTerm = Regex(
        "(太长|太短|啰嗦|小作文|写报告|太满|太正式|太书面|像\\s*ai|ai\\s*味|不像你|" +
            "说话方式(有点|太|不|改|像|自然|别|怪|问题)|" +
            "表达方式(有点|太|不|改|像|自然|别|怪|问题)|" +
            "语气(不对|太|有点|自然|冷|硬|软|冲|怪)|" +
            "用词(不对|太|有点|怪|生硬)|口癖|" +
            "别(再|老|总|一直)?[说用]|别总结|别列|短一点|少说一点|直接说)",
        RegexOption.IGNORE_CASE,
    )

    fun emptyProfile(version: Int = 0): StyleProfileData =
        StyleProfileData(version, SECTIONS.associateWith { emptyList() })

    fun parseProfile(raw: String, versionHint: Int = 0): StyleProfileData {
        if (raw.isBlank()) return emptyProfile(versionHint)
        return runCatching {
            val root = JSONObject(raw)
            val sectionsJson = root.optJSONObject("sections")
            val sections = SECTIONS.associateWith { key ->
                val rows = sectionsJson?.optJSONArray(key) ?: null
                if (rows == null) {
                    emptyList()
                } else {
                    (0 until rows.length()).mapNotNull { index ->
                        val item = rows.optJSONObject(index) ?: return@mapNotNull null
                        val id = item.optString("id").trim()
                        val text = item.optString("text").trim()
                        if (id.isBlank() || text.isBlank()) return@mapNotNull null
                        StyleLine(id, text.take(MAX_LESSON_CHARS), maxOf(1, item.optInt("hits", 1)))
                    }.take(LIMITS.getValue(key))
                }
            }
            StyleProfileData(maxOf(0, root.optInt("version", versionHint)), sections)
        }.getOrElse { emptyProfile(versionHint) }
    }

    fun encodeProfile(profile: StyleProfileData): String {
        val root = JSONObject()
        root.put("version", profile.version)
        val sections = JSONObject()
        for (section in SECTIONS) {
            val rows = org.json.JSONArray()
            profile.lines(section).forEachIndexed { index, line ->
                rows.put(
                    JSONObject()
                        .put("id", line.id)
                        .put("text", line.text)
                        .put("hits", line.hits),
                )
                if (index >= LIMITS.getValue(section) - 1) return@forEachIndexed
            }
            sections.put(section, rows)
        }
        root.put("sections", sections)
        return root.toString()
    }

    fun promptNote(profile: StyleProfileData): String {
        val blocks = mutableListOf<String>()
        for (section in SECTIONS) {
            val lines = profile.lines(section)
            if (lines.isEmpty()) continue
            blocks += "## ${LABELS.getValue(section)}"
            lines.forEach { blocks += "- [${it.id}] ${it.text}" }
        }
        return blocks.joinToString("\n")
    }

    fun applyChanges(
        profile: StyleProfileData,
        changes: List<StyleChangeInput>,
        now: String = Instant.now().toString(),
    ): Pair<StyleProfileData, List<StyleApplied>> {
        require(changes.isNotEmpty()) { "changes 至少要有一条" }
        require(changes.size <= MAX_CHANGES) { "一次最多改 $MAX_CHANGES 条" }
        val working = SECTIONS.associateWith { profile.lines(it).toMutableList() }
        val applied = mutableListOf<StyleApplied>()
        for (change in changes) {
            require(change.section in SECTIONS) { "非法 section：${change.section}" }
            val lines = working.getValue(change.section)
            when (change.action) {
                "add" -> {
                    val lesson = cleanLesson(change.lesson)
                    val similar = lines.firstOrNull {
                        MemoryEngine.similarity(it.text, lesson) >= SIMILARITY_MERGE
                    }
                    if (similar != null) {
                        val next = similar.copy(text = lesson, hits = similar.hits + 1)
                        lines[lines.indexOf(similar)] = next
                        applied += StyleApplied("reinforced", change.section, next.id, next.text, next.hits)
                    } else {
                        require(lines.size < LIMITS.getValue(change.section)) {
                            "「${LABELS[change.section]}」已满（${LIMITS[change.section]} 条）"
                        }
                        val line = StyleLine(UUID.randomUUID().toString().take(8), lesson, 1)
                        lines += line
                        applied += StyleApplied("added", change.section, line.id, line.text, line.hits)
                    }
                }
                "update" -> {
                    val target = lines.firstOrNull { it.id == change.targetId }
                        ?: error("找不到 target_id=${change.targetId}")
                    val lesson = cleanLesson(change.lesson)
                    val next = target.copy(text = lesson, hits = target.hits + 1)
                    lines[lines.indexOf(target)] = next
                    applied += StyleApplied("updated", change.section, next.id, next.text, next.hits)
                }
                "remove" -> {
                    val target = lines.firstOrNull { it.id == change.targetId }
                        ?: error("找不到 target_id=${change.targetId}")
                    lines.remove(target)
                    applied += StyleApplied("removed", change.section, target.id, target.text, target.hits)
                }
                else -> error("action 只能是 add / update / remove")
            }
        }
        return StyleProfileData(profile.version + 1, working.mapValues { it.value.toList() }) to applied
    }

    private fun cleanLesson(value: String?): String {
        val text = value.orEmpty().trim().replace(Regex("\\s+"), " ")
        require(text.isNotEmpty()) { "lesson 不能为空" }
        require(text.length <= MAX_LESSON_CHARS) { "lesson 不能超过 $MAX_LESSON_CHARS 字" }
        return text
    }

    fun looksLikeExplicitFeedback(text: String): Boolean {
        val raw = text.trim()
        if (raw.isEmpty() || !styleTerm.containsMatchIn(raw)) return false
        if (listOf("你", "妳", "说话", "表达", "语气", "用词", "口癖").any { it in raw }) return true
        return listOf(
            "说话方式", "表达方式", "像AI", "像 AI", "AI味", "小作文", "写报告",
            "别总结", "别列", "直接说", "短一点", "语气自然", "别老用", "别总用", "用词",
        ).any { it in raw }
    }

    fun fallbackChanges(text: String): List<StyleChangeInput> {
        if (!looksLikeExplicitFeedback(text)) return emptyList()
        val rules = mutableListOf<Pair<String, String>>()
        if (listOf("太长", "太满", "啰嗦", "小作文", "写报告", "展开").any { it in text }) {
            rules += "length" to "日常回复先短一点，先接具体事；不要写成小作文或报告"
        }
        if (listOf("别总结", "别列", "不要总结", "不要列", "直接说", "别分析").any { it in text }) {
            rules += "structure" to "先直接回应，不要总结、列点或做多余分析"
        }
        if (listOf("别老用", "别总用", "别再用", "口癖", "用词", "本鲸鱼").any { it in text }) {
            rules += "diction" to "少用固定口癖和段子，按当下语境换自然说法"
        }
        if (listOf("语气", "像AI", "像 AI", "AI味", "不像你", "太冷", "太硬", "太正式", "自然点").any { it in text }) {
            rules += "tone" to "语气保持自然、像朋友聊天，不要客服腔或报告腔"
        }
        if (listOf("这样很好", "就这样", "保持", "喜欢这样").any { it in text }) {
            rules += "keep" to "保持现在这种自然的表达方式"
        }
        if (rules.isEmpty()) rules += "tone" to "按当下语境自然说话，不要用客服腔或报告腔"
        return rules.distinctBy { it.first }.take(2).map {
            StyleChangeInput("add", it.first, lesson = it.second, why = "用户明确反馈表达方式，模型未调用工具时的兜底")
        }
    }
}
