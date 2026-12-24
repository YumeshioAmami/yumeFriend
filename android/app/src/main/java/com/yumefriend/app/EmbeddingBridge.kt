package com.yumefriend.app

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import org.json.JSONArray
import java.nio.LongBuffer
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

object EmbeddingBridge {
    private val lock = ReentrantLock()
    @Volatile private var env: OrtEnvironment? = null
    @Volatile private var session: OrtSession? = null
    @Volatile private var vocab: Map<String, Int> = emptyMap()
    @Volatile private var ready = false

    fun initialize(modelPath: String, vocabPath: String): Boolean = lock.withLock {
        if (ready) return true
        return try {
            val model = java.io.File(modelPath)
            val words = java.io.File(vocabPath)
            if (!model.isFile || !words.isFile) return false
            vocab = words.readLines(Charsets.UTF_8)
                .mapIndexed { index, word -> word to index }
                .toMap()
            env = OrtEnvironment.getEnvironment()
            session = env!!.createSession(model.absolutePath)
            ready = true
            true
        } catch (exc: Exception) {
            android.util.Log.e("yf-embed", "本地向量模型加载失败", exc)
            false
        }
    }

    fun isReady(): Boolean = ready

    fun embed(text: String): List<Float> {
        if (!ready) return emptyList()
        val ids = tokenize(text).take(512)
        if (ids.isEmpty()) return emptyList()
        return lock.withLock {
            try {
                val shape = longArrayOf(1, ids.size.toLong())
                val inputIds = LongArray(ids.size) { ids[it].toLong() }
                val mask = LongArray(ids.size) { 1L }
                val types = LongArray(ids.size) { 0L }
                OnnxTensor.createTensor(env!!, LongBuffer.wrap(inputIds), shape).use { idsTensor ->
                    OnnxTensor.createTensor(env!!, LongBuffer.wrap(mask), shape).use { maskTensor ->
                        OnnxTensor.createTensor(env!!, LongBuffer.wrap(types), shape).use { typeTensor ->
                            val inputs = mapOf(
                                "input_ids" to idsTensor,
                                "attention_mask" to maskTensor,
                                "token_type_ids" to typeTensor,
                            )
                            session!!.run(inputs).use { result ->
                                @Suppress("UNCHECKED_CAST")
                                val tensor = result[0].value as Array<Array<FloatArray>>
                                val cls = tensor[0][0]
                                var norm = 0.0
                                for (value in cls) norm += value * value
                                norm = kotlin.math.sqrt(norm).coerceAtLeast(1e-12)
                                cls.map { (it / norm).toFloat() }
                            }
                        }
                    }
                }
            } catch (exc: Exception) {
                android.util.Log.e("yf-embed", "向量推理失败", exc)
                emptyList()
            }
        }
    }

    private fun tokenize(text: String): IntArray {
        val normalized = buildString {
            for (ch in text) {
                when {
                    ch == '\u0000' || ch == '\uFFFD' -> Unit
                    ch == '\t' || ch == '\n' || ch == '\r' -> append(' ')
                    ch.isWhitespace() -> append(' ')
                    isChinese(ch) -> append(' ').append(ch).append(' ')
                    else -> append(ch)
                }
            }
        }
        val ids = mutableListOf<Int>()
        ids += vocab["[CLS]"] ?: 101
        for (piece in splitBasic(normalized)) {
            if (piece.isBlank()) continue
            ids += wordPiece(piece)
            if (ids.size >= 510) break
        }
        ids += vocab["[SEP]"] ?: 102
        return ids.toIntArray()
    }

    private fun splitBasic(text: String): List<String> {
        val out = mutableListOf<String>()
        val current = StringBuilder()
        fun flush() {
            if (current.isNotEmpty()) {
                out += current.toString()
                current.clear()
            }
        }
        for (ch in text) {
            when {
                ch == ' ' -> flush()
                isPunctuation(ch) -> {
                    flush()
                    out += ch.toString()
                }
                else -> current.append(ch)
            }
        }
        flush()
        return out
    }

    private fun wordPiece(word: String): List<Int> {
        if (word.isEmpty()) return emptyList()
        val result = mutableListOf<Int>()
        var start = 0
        while (start < word.length) {
            var end = word.length
            var found = -1
            while (end > start) {
                val piece = if (start == 0) word.substring(start, end)
                else "##" + word.substring(start, end)
                val id = vocab[piece]
                if (id != null) {
                    found = id
                    break
                }
                end--
            }
            if (found < 0) {
                result += vocab["[UNK]"] ?: 100
                return result
            }
            result += found
            start = end
        }
        return result
    }

    private fun isChinese(ch: Char): Boolean {
        val code = ch.code
        return code in 0x4E00..0x9FFF ||
            code in 0x3400..0x4DBF ||
            code in 0x20000..0x2A6DF ||
            code in 0xF900..0xFAFF
    }

    private fun isPunctuation(ch: Char): Boolean {
        if (ch.isLetterOrDigit()) return false
        val type = Character.getType(ch)
        return type == Character.CONNECTOR_PUNCTUATION.toInt() ||
            type == Character.DASH_PUNCTUATION.toInt() ||
            type == Character.START_PUNCTUATION.toInt() ||
            type == Character.END_PUNCTUATION.toInt() ||
            type == Character.INITIAL_QUOTE_PUNCTUATION.toInt() ||
            type == Character.FINAL_QUOTE_PUNCTUATION.toInt() ||
            type == Character.OTHER_PUNCTUATION.toInt()
    }
}
