package com.yumefriend.app

import java.time.Instant
import java.time.OffsetDateTime
import kotlin.math.ln

object MemoryEngine {
    val TAGS = listOf("normal", "notebook")
    val LAYERS = listOf("pinned", "permanent", "long_term", "short_term")

    const val DEDUP_WINDOW = 30
    const val DEDUP_THRESHOLD = 0.85
    const val SHORT_TERM_DAYS = 7L
    const val PINNED_LIMIT = 200
    const val PERMANENT_TOP_N = 8
    const val LONG_TERM_TOP_N = 8
    const val MEMORY_TOKEN_BUDGET = 3000
    const val FRESHNESS_HALF_LIFE_DAYS = 30.0
    const val KEYWORD_HIT_TOP_N = 12
    const val KEYWORD_TOKEN_BUDGET = 1200
    const val KEYWORD_MAX_DF = 3
    const val KEYWORD_MAX_CANDIDATES = 80

    const val LAYER_DECISION_RULES = """【怎么选 layer —— 从上往下判断，命中就停】
1. 用户明确让你记住的（“记住…”“别忘了…”“帮我记一下…”）→ `pinned`
2. 这条过一年也依然成立吗？（名字、生日、家人、工作、长期口味或习惯）→ `permanent`
3. 这条只是这阵子的状态吗？（最近在学/在做的事、某个计划、某段经历、近况）→ `long_term`
4. 只在这几天有意义、很快就没用（今天心情、刚才的临时安排）→ `short_term`
5. 拿不准 → `long_term`"""

    const val LAYER_EDIT_RULES = """【改记忆 / 删记忆 —— 命中下面的才做，不在下面的一律别动】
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

    private val normalizedNoise = Regex("[\\s，。、！？!?,.;:：；「」（）()\\[\\]【】\"'~～\\-—_]+")
    private val latinRun = Regex("[A-Za-z0-9_]{2,}")
    private val cjkRun = Regex("[\\u4e00-\\u9fff]+")
    private val stopwords = setOf(
        "你的", "我的", "他的", "她的", "它的", "我们", "你们", "他们", "它们", "咱们", "这个", "那个",
        "这些", "那些", "什么", "怎么", "为什么", "可以", "不是", "没有", "一个", "自己", "现在", "今天",
        "昨天", "明天", "后天", "刚才", "因为", "所以", "但是", "然后", "还是", "已经", "就是", "觉得",
        "知道", "这样", "那样", "可能", "应该", "真的", "其实", "而且", "或者", "如果", "一下", "时候",
        "东西", "这里", "那里", "出来", "起来", "有点", "一点", "一些", "很想", "想跟", "跟你", "跟你聊",
        "的话", "的时候", "什么的", "是不是", "有没有", "怎么办", "怎么样",
    )

    fun parseTime(value: String?): Instant? {
        if (value.isNullOrBlank()) return null
        return runCatching { OffsetDateTime.parse(value).toInstant() }.getOrNull()
    }

    fun memoryScore(memory: Memory, now: Instant = Instant.now()): Double {
        val stamp = parseTime(memory.refreshedAt) ?: parseTime(memory.createdAt)
        val freshness = if (stamp == null) {
            1.0
        } else {
            val ageDays = maxOf(0.0, (now.epochSecond - stamp.epochSecond) / 86400.0)
            1.0 / (1.0 + ageDays / FRESHNESS_HALF_LIFE_DAYS)
        }
        return memory.importance * freshness
    }

    fun formatMemoryLine(memory: Memory): String = "- [${memory.layer}] ${memory.content}"

    private fun normalized(text: String): String = normalizedNoise.replace(text, "").lowercase()

    fun similarity(left: String, right: String): Double {
        val a = normalized(left)
        val b = normalized(right)
        if (a.isEmpty() || b.isEmpty()) return 0.0
        val matched = matchingCharacters(a, 0, a.length, b, 0, b.length)
        return 2.0 * matched / (a.length + b.length)
    }

    private fun matchingCharacters(
        a: String,
        aStart: Int,
        aEnd: Int,
        b: String,
        bStart: Int,
        bEnd: Int,
    ): Int {
        var bestA = aStart
        var bestB = bStart
        var bestSize = 0
        val width = bEnd - bStart
        var previous = IntArray(width + 1)
        for (i in aStart until aEnd) {
            val current = IntArray(width + 1)
            for (j in bStart until bEnd) {
                if (a[i] == b[j]) {
                    val size = previous[j - bStart] + 1
                    current[j - bStart + 1] = size
                    if (size > bestSize) {
                        bestSize = size
                        bestA = i - size + 1
                        bestB = j - size + 1
                    }
                }
            }
            previous = current
        }
        if (bestSize == 0) return 0
        return bestSize +
            matchingCharacters(a, aStart, bestA, b, bStart, bestB) +
            matchingCharacters(a, bestA + bestSize, aEnd, b, bestB + bestSize, bEnd)
    }

    fun focusKeywords(text: String): List<String> {
        val words = mutableListOf<String>()
        latinRun.findAll(text).forEach { words += it.value.lowercase() }
        cjkRun.findAll(text).forEach { match ->
            val run = match.value
            for (index in 0..(run.length - 3)) {
                val gram = run.substring(index, index + 3)
                if (gram !in stopwords) words += gram
            }
        }
        return words.distinct().take(KEYWORD_MAX_CANDIDATES)
    }

    private fun keywordMatched(
        memories: List<Memory>,
        focusText: String,
        now: Instant,
        excludeIds: Set<String>,
    ): List<Memory> {
        val keywords = focusKeywords(focusText)
        if (keywords.isEmpty()) return emptyList()
        val pool = memories.filter {
            it.layer != "short_term" && it.content.isNotBlank()
        }
        if (pool.isEmpty()) return emptyList()
        val lowered = pool.map { it to it.content.lowercase() }
        val docFreq = keywords.associateWith { word -> lowered.count { word in it.second } }
            .filterValues { it > 0 }
        if (docFreq.isEmpty()) return emptyList()
        val total = lowered.size
        val scored = mutableListOf<Pair<Double, Memory>>()
        for ((memory, body) in lowered) {
            if (memory.id in excludeIds) continue
            val hits = docFreq.keys.filter { it in body }
            if (hits.isEmpty() || hits.none { docFreq.getValue(it) <= KEYWORD_MAX_DF }) continue
            val weight = hits.sumOf { ln(1.0 + total / (1.0 + docFreq.getValue(it))) }
            scored += weight to memory
        }
        val ordered = scored.sortedWith(
            compareByDescending<Pair<Double, Memory>> { it.first }
                .thenByDescending { memoryScore(it.second, now) }
                .thenByDescending { it.second.createdAt },
        )
        val picked = mutableListOf<Memory>()
        var used = 0
        for ((_, memory) in ordered) {
            val cost = formatMemoryLine(memory).length.coerceAtLeast(1)
            if (used + cost > KEYWORD_TOKEN_BUDGET) continue
            used += cost
            picked += memory
            if (picked.size >= KEYWORD_HIT_TOP_N) break
        }
        return picked
    }

    fun selectMemories(
        memories: List<Memory>,
        focusText: String? = null,
        now: Instant = Instant.now(),
        extraMemories: List<Memory> = emptyList(),
    ): List<Memory> {
        fun ranked(layer: String, limit: Int): List<Memory> = memories
            .filter { it.layer == layer }
            .sortedWith(
                compareByDescending<Memory> { memoryScore(it, now) }
                    .thenByDescending { it.createdAt },
            )
            .take(limit)

        val kept = ranked("pinned", PINNED_LIMIT).toMutableList()
        var used = "# 你记得的事".length
        for (memory in ranked("permanent", PERMANENT_TOP_N) + ranked("long_term", LONG_TERM_TOP_N)) {
            val cost = formatMemoryLine(memory).length.coerceAtLeast(1)
            if (used + cost > MEMORY_TOKEN_BUDGET) break
            used += cost
            kept += memory
        }
        if (!focusText.isNullOrBlank()) {
            kept += keywordMatched(memories, focusText, now, kept.map { it.id }.toSet())
        }
        val seen = kept.map { it.id }.toSet().toMutableSet()
        for (memory in extraMemories) {
            if (seen.add(memory.id)) kept += memory
        }
        return kept
    }
}
