package com.yumefriend.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

private val chatToolBlock = Regex("""<(tool_call|tool)>[\s\S]*?(?:</\1>|\z)""")
private val chatToolOpenings = listOf("<tool_call>", "<tool>")
private val chatNullLine = Regex("""(?m)^[ \t]*(?:null[ \t]*+)++\r?(?:\n|\z)""")
private val repeatedChatNullPrefix = Regex("""(?m)^[ \t]*(?:null){2,}+[ \t]*""")
private val pendingChatNullLine = Regex("""[ \t]*(?:null[ \t]*+)*+(?:n|nu|nul)?\r?""")

internal fun chatDialogue(content: String, streaming: Boolean = false): String {
    var dialogue = chatToolBlock.replace(content, "")
    if (streaming) {
        val tagStart = dialogue.lastIndexOf('<')
        if (tagStart >= 0 && chatToolOpenings.any { it.startsWith(dialogue.substring(tagStart)) }) {
            dialogue = dialogue.substring(0, tagStart)
        }
    }
    dialogue = repeatedChatNullPrefix.replace(chatNullLine.replace(dialogue, ""), "")
    if (streaming) {
        val lineStart = dialogue.lastIndexOf('\n') + 1
        if (pendingChatNullLine.matches(dialogue.substring(lineStart))) {
            dialogue = dialogue.substring(0, lineStart)
        }
    }
    return dialogue
}

data class LlmConfig(
    val baseUrl: String,
    val apiKey: String,
    val model: String,
)

class OpenAiClient {
    suspend fun streamChat(
        config: LlmConfig,
        messages: List<Pair<String, String>>,
        temperature: Double = 0.7,
        onDelta: (String) -> Unit,
    ): String = withContext(Dispatchers.IO) {
        val connection = request(config, messages, temperature, stream = true)
        val raw = StringBuilder()
        var dialogue = ""
        connection.inputStream.bufferedReader().use { reader ->
            while (true) {
                currentCoroutineContext().ensureActive()
                val line = reader.readLine() ?: break
                if (!line.startsWith("data:")) continue
                val data = line.removePrefix("data:").trim()
                if (data == "[DONE]") break
                val text = JSONObject(data)
                    .optJSONArray("choices")
                    ?.optJSONObject(0)
                    ?.optJSONObject("delta")
                    ?.contentOrEmpty()
                    .orEmpty()
                if (text.isNotEmpty()) {
                    raw.append(text)
                    val next = chatDialogue(raw.toString(), streaming = true)
                    if (next.length > dialogue.length) {
                        onDelta(next.substring(dialogue.length))
                        dialogue = next
                    }
                }
            }
        }
        connection.disconnect()
        val reply = chatDialogue(raw.toString())
        if (reply.length > dialogue.length) onDelta(reply.substring(dialogue.length))
        reply
    }

    suspend fun complete(
        config: LlmConfig,
        messages: List<Pair<String, String>>,
        temperature: Double = 0.2,
    ): String = withContext(Dispatchers.IO) {
        val connection = request(config, messages, temperature, stream = false)
        val body = connection.inputStream.bufferedReader().readText()
        connection.disconnect()
        JSONObject(body)
            .optJSONArray("choices")
            ?.optJSONObject(0)
            ?.optJSONObject("message")
            ?.contentOrEmpty()
            .orEmpty()
    }

    private fun JSONObject.contentOrEmpty(): String = if (isNull("content")) "" else optString("content")

    private fun request(
        config: LlmConfig,
        messages: List<Pair<String, String>>,
        temperature: Double,
        stream: Boolean,
    ): HttpURLConnection {
        val url = URL("${config.baseUrl.trimEnd('/')}/chat/completions")
        val connection = url.openConnection() as HttpURLConnection
        connection.requestMethod = "POST"
        connection.connectTimeout = 30_000
        connection.readTimeout = 180_000
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json; charset=UTF-8")
        connection.setRequestProperty("Authorization", "Bearer ${config.apiKey}")
        val payload = JSONObject()
            .put("model", config.model)
            .put("temperature", temperature)
            .put("stream", stream)
            .put(
                "messages",
                JSONArray().apply {
                    messages.forEach { (role, content) ->
                        put(JSONObject().put("role", role).put("content", content))
                    }
                },
            )
        connection.outputStream.use { it.write(payload.toString().toByteArray()) }
        if (connection.responseCode !in 200..299) {
            val code = connection.responseCode
            val detail = connection.errorStream?.bufferedReader()?.readText().orEmpty()
            connection.disconnect()
            error("模型请求失败：$code $detail")
        }
        return connection
    }
}
