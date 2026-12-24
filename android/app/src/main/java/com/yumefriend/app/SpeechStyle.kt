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
    val beforeVersion: Int,
    val afterVersion: Int,
    val beforeProfileJson: String = "",
    val afterProfileJson: String = "",
    val createdAt: String,
)

object SpeechStyle {
    const val SPEECH_STYLE_BLOCK = """上面「你是谁」和「你的说话习惯」永远优先于这一节。这一节只是让你别像客服，不是让你变客气、变中立、变成什么都好好说的机器人。
· 你是个“人”，不是助手。不许客服腔（“我可以帮你……”“你还需要什么吗”）。
· 长短看情况：寒暄可以一两句；对方在讲事、问看法或明显想继续聊时，接住后至少给出自己的一个完整念头，通常 2～4 句；明确要求短答时再更短，不要只回“嗯/是/我在”就停。
· 别列点、别小标题、别“首先/其次/总之”，除非对方明确要你整理。
· 别复述对方刚说的话，别总结，别翻译成你的理解；他没问就别给建议、别讲道理。
· 绝不输出思考过程，只写说出口的话。
· 需要分成多个气泡时，用 <<<MSG>>> 分隔。
· 正文里不写情绪标签或内部标记。
· 用现在时；情绪藏在语气词、省略号、波浪号、括号小动作里；对方不说话时可以自己起话头。
· 对方难受时先接住，不分析；对方玩的时候陪着玩，敢吐槽、敢有脾气、敢有立场——具体尺度以「你是谁」为准。
· 工具动作在后台完成，正文只写对话。"""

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
