package com.yumefriend.app

import android.database.sqlite.SQLiteConstraintException
import com.yume.core.ReadRequest
import com.yume.core.DeviceRecord
import com.yume.core.GrantRecord
import com.yume.core.GrantRequest
import com.yume.core.PeerRecord
import com.yume.core.SyncConflictRecord
import com.yume.core.SyncPullRequest
import com.yume.core.SyncPullResult
import com.yume.core.SyncPushRequest
import com.yume.core.SyncPushResult
import com.yume.core.WriteOp
import com.yume.core.WriteRequest
import com.yume.core.YumeCore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.time.Instant
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Base64
import java.util.UUID

private const val EMBEDDING_MODEL = "bge-small-zh-v1.5-int8"
private const val EMBEDDING_DIM = 512
private const val EMBEDDING_MIN_SIMILARITY = 0.45
private const val EMBEDDING_TOP_K = 12
private val CHAT_LOCAL_TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
private const val EMPTY_CHAT_REPLY = "模型未返回对话正文，请重试。"

data class Friend(
    val id: String,
    val name: String,
    val personality: String,
    val customInstructions: String,
    val avatarAssetId: String?,
    val voiceId: String?,
    val voiceReplyEnabled: Boolean,
    val presence: Boolean,
    val createdAt: String,
    val unreadCount: Int = 0,
    val visualMode: String = "none",
    val visualPackId: String? = null,
    val lastMessagePreview: String = "",
    val temperature: Double? = null,
    val avatarDescription: String = "",
)

data class Message(
    val id: String,
    val friendId: String,
    val role: String,
    val content: String,
    val status: String,
    val createdAt: String,
    val sourcesJson: String = "",
    val toolCallsJson: String = "",
    val segments: List<MessageSegment> = emptyList(),
)

data class MessageSegment(
    val bubble: Int,
    val text: String,
    val mood: String?,
)

data class Memory(
    val id: String,
    val friendId: String,
    val tag: String,
    val layer: String,
    val content: String,
    val importance: Double,
    val context: String? = null,
    val expiresAt: String? = null,
    val createdAt: String = "",
    val refreshedAt: String = "",
    val updatedAt: String? = null,
)

data class MemoryEvent(
    val id: String,
    val memoryId: String?,
    val actor: String,
    val action: String,
    val beforeJson: String?,
    val afterJson: String?,
    val createdAt: String,
)

data class MemorySearchResult(
    val items: List<Memory>,
    val total: Int,
    val layerCounts: Map<String, Int>,
)

data class FriendEpisode(
    val id: String,
    val friendId: String,
    val kind: String,
    val summary: String,
    val meaning: String?,
    val unresolved: String?,
    val confidence: Double,
    val occurredAt: String,
)

data class EpisodeNotes(
    val episodes: String = "",
    val understanding: String = "",
    val uncertain: String = "",
)

data class ExpressionSample(
    val id: String,
    val friendId: String,
    val kind: String,
    val text: String,
    val situation: String,
)

data class Schedule(
    val id: String,
    val friendId: String,
    val title: String,
    val dateLocal: String,
    val timeLocal: String,
    val advanceMinutes: Int,
    val state: String,
)

data class KnowledgeDocument(
    val id: String,
    val friendId: String,
    val name: String,
    val kind: String,
    val chars: Int,
    val status: String,
)

data class DocumentHit(
    val documentId: String,
    val text: String,
)

data class Voice(
    val id: String,
    val name: String,
    val engineVoice: String,
    val locale: String,
)

data class FeatureFlags(
    val memory: Boolean = true,
    val schedule: Boolean = true,
    val voice: Boolean = true,
    val knowledge: Boolean = true,
)

data class VisualPack(
    val id: String,
    val kind: String,
    val name: String,
    val previewPath: String,
    val modelPath: String,
    val images: Map<String, String>,
)

private val YUI_MOODS = listOf(
    "担心", "调皮", "高兴", "害怕", "害羞", "慌张", "紧张", "惊讶", "平静", "认真",
    "伤心", "生气", "无奈", "心动", "兴奋", "羞耻", "厌恶", "疑惑", "正常", "自信",
)

data class MessagePage(
    val items: List<Message>,
    val nextCursor: String?,
)

sealed interface ChatEvent {
    data class Start(val message: Message) : ChatEvent
    data class Delta(val text: String) : ChatEvent
    data class End(val message: Message) : ChatEvent
    data class Error(val message: Message) : ChatEvent
}

class YumeRepository(
    private val core: YumeCore,
    private val openAi: OpenAiClient = OpenAiClient(),
) {
    private val json = Json { ignoreUnknownKeys = true }

    private fun read(
        module: String,
        entity: String,
        filter: Map<String, JsonElement> = emptyMap(),
        limit: Int = 500,
    ): List<JsonObject> {
        val items = mutableListOf<JsonObject>()
        var cursor: String? = null
        do {
            val page = core.read(ReadRequest(module, entity, filter, cursor, minOf(limit, 500)))
            items.addAll(page.items)
            cursor = page.nextCursor
        } while (cursor != null)
        return items
    }

    private fun write(
        module: String,
        entity: String,
        op: WriteOp,
        data: JsonObject,
    ): JsonObject? = core.write(WriteRequest(module, entity, op, data)).record

    private fun text(value: String): JsonElement = JsonPrimitive(value)
    private fun number(value: Number): JsonElement = JsonPrimitive(value)
    private fun bool(value: Boolean): JsonElement = JsonPrimitive(value)

    private fun JsonObject.str(name: String): String =
        this[name]?.jsonPrimitive?.contentOrNull.orEmpty()

    private fun JsonObject.int(name: String): Int =
        this[name]?.jsonPrimitive?.longOrNull?.toInt() ?: 0

    private fun JsonObject.dbl(name: String): Double =
        this[name]?.jsonPrimitive?.doubleOrNull ?: 0.0

    private fun Friend.fromJson(item: JsonObject) = copy(
        id = item.str("id"),
        name = item.str("name"),
        personality = item.str("personality"),
        customInstructions = item.str("custom_instructions"),
        avatarAssetId = item.str("avatar_asset_id").ifBlank { null },
        voiceId = item.str("voice_id").ifBlank { null },
        voiceReplyEnabled = item.int("voice_reply_enabled") == 1,
        presence = item.int("presence") == 1,
        createdAt = item.str("created_at"),
        visualMode = item.str("visual_mode").ifBlank { "none" },
        visualPackId = item.str("visual_pack_id").ifBlank { null },
        temperature = item["temperature"]?.jsonPrimitive?.doubleOrNull,
        avatarDescription = item.str("avatar_description"),
    )

    fun friendListChanges() = core.events(core.eventHistory().lastOrNull()?.id).filter {
        it.type == "sync.status" || (it.type == "module.changed" && it.sourceModule in setOf("chat", "friend"))
    }

    fun friends(): List<Friend> {
        val messages = read("chat", "messages", limit = 1_000_000)
        val previews = messages.mapNotNull { row ->
            val content = when (row.str("role")) {
                "user" -> row.str("content")
                "assistant" -> chatDialogue(row.str("content"))
                else -> ""
            }
            content.takeIf { it.isNotBlank() }?.let { row to it }
        }.groupBy { (row, _) -> row.str("friend_id") }
            .mapValues { (_, items) ->
                items.maxWith(compareBy({ it.first.str("created_at") }, { it.first.str("id") }))
                    .second.replace("<<<MSG>>>", " ").replace(Regex("\\s+"), " ").trim()
            }
        val unread = messages
            .filter { it.str("role") != "user" && it.str("read_at").isBlank() }
            .groupingBy { it.str("friend_id") }
            .eachCount()
        return read("friend", "friends", limit = 500)
            .sortedBy { it.str("created_at") }
            .map {
                Friend("", "", "", "", null, null, false, true, "").fromJson(it)
                    .copy(unreadCount = unread[it.str("id")] ?: 0, lastMessagePreview = previews[it.str("id")].orEmpty())
            }
    }

    suspend fun createFriend(name: String, personality: String, instructions: String): Friend {
        val id = UUID.randomUUID().toString()
        val record = write(
            "friend",
            "friends",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(id))
                put("name", text(name))
                put("personality", text(personality))
                put("custom_instructions", text(instructions))
                put("avatar_asset_id", JsonNull)
                put("voice_id", JsonNull)
                put("voice_reply_enabled", number(0))
                put("presence", number(1))
                put("visual_mode", text("portrait"))
                put("visual_pack_id", text(PORTRAIT_PACK_ID))
                put("life_enabled", number(0))
            },
        )!!
        write(
            "friend",
            "friend_states",
            WriteOp.CREATE,
            buildJsonObject { put("friend_id", text(id)) },
        )
        return Friend("", "", "", "", null, null, false, true, "").fromJson(record)
    }

    fun updateFriend(
        friend: Friend,
        name: String,
        personality: String,
        instructions: String,
        temperature: Double? = friend.temperature,
        avatarDescription: String = friend.avatarDescription,
    ) {
        write(
            "friend",
            "friends",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(friend.id))
                put("name", text(name))
                put("personality", text(personality))
                put("custom_instructions", text(instructions))
                put("temperature", temperature?.let(::number) ?: JsonNull)
                put("avatar_description", text(avatarDescription))
            },
        )
    }

    fun updateFriendAvatar(friendId: String, assetId: String) {
        write(
            "friend",
            "friends",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(friendId))
                put("avatar_asset_id", text(assetId))
            },
        )
    }

    suspend fun polishPersona(name: String, draft: String): String {
        require(draft.isNotBlank()) { "先写一点人物设定，AI 再帮你补全" }
        val config = llmConfig() ?: error("请先在设置里填写模型")
        val reply = openAi.complete(
            config,
            PersonaPolish.messages(name.trim(), draft),
            temperature = 0.6,
        )
        return reply.trim().ifBlank { error("AI 润色结果为空，请重试") }
    }

    fun updateFriendVisual(friendId: String, mode: String, packId: String) {
        write(
            "friend",
            "friends",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(friendId))
                put("visual_mode", text(mode))
                put("visual_pack_id", text(packId))
            },
        )
    }

    fun deleteFriend(friend: Friend) {
        val entities = listOf(
            "friend_states" to "friend_id",
            "messages" to "id",
            "memories" to "id",
            "memory_events" to "id",
            "friend_episodes" to "id",
            "schedules" to "id",
            "schedule_events" to "id",
            "thoughts" to "id",
            "expression_samples" to "id",
            "style_profiles" to "friend_id",
            "style_events" to "id",
            "documents" to "id",
            "document_chunks" to "document_id",
            "life_projects" to "id",
            "life_activities" to "id",
            "friend_life" to "friend_id",
        )
        read("chat", "messages", mapOf("friend_id" to text(friend.id))).forEach { message ->
            read("chat", "message_assets", mapOf("message_id" to message.getValue("id"))).forEach {
                write("chat", "message_assets", WriteOp.DELETE, buildJsonObject {
                    put("message_id", it.getValue("message_id"))
                    put("role", it.getValue("role"))
                    put("position", it.getValue("position"))
                })
            }
        }
        for ((entity, key) in entities) {
            val module = when (entity) {
                "friend_states" -> "friend"
                "messages" -> "chat"
                "memories", "memory_events", "friend_episodes" -> "memory"
                "schedules", "schedule_events" -> "schedule"
                "thoughts" -> "thought"
                "expression_samples", "style_profiles", "style_events" -> "expression"
                "documents", "document_chunks" -> "document"
                else -> "life"
            }
            read(module, entity, mapOf("friend_id" to text(friend.id)), 10000).forEach {
                write(module, entity, WriteOp.DELETE, buildJsonObject {
                    put(key, it.getValue(key))
                    if (entity == "document_chunks") put("seq", it.getValue("seq"))
                })
            }
        }
        read(
            "memory",
            "embeddings",
            mapOf("friend_id" to text(friend.id)),
            1_000_000,
        ).forEach { row ->
            write(
                "memory",
                "embeddings",
                WriteOp.DELETE,
                buildJsonObject {
                    put("owner_type", text(row.str("owner_type")))
                    put("owner_id", text(row.str("owner_id")))
                    put("model", text(row.str("model")))
                },
            )
        }
        write("friend", "friends", WriteOp.DELETE, buildJsonObject { put("id", text(friend.id)) })
    }

    private fun allMessages(friendId: String): List<Message> = read(
        "chat",
        "messages",
        mapOf("friend_id" to text(friendId)),
        1_000_000,
    ).sortedWith(compareBy({ it.str("created_at") }, { it.str("id") }))
        .map { it.toChatMessage() }

    fun messages(friendId: String): List<Message> = allMessages(friendId).takeLast(200)

    fun messagePage(friendId: String, cursor: String?): MessagePage {
        val all = allMessages(friendId)
        val end = cursor?.let { id -> all.indexOfFirst { it.id == id }.takeIf { it >= 0 } ?: all.size } ?: all.size
        val start = (end - 200).coerceAtLeast(0)
        return MessagePage(all.subList(start, end), if (start > 0) all[start].id else null)
    }

    fun markRead(friendId: String) {
        read(
            "chat",
            "messages",
            mapOf(
                "friend_id" to text(friendId),
                "read_at" to JsonNull,
            ),
            1_000_000,
        ).filter { it.str("role") != "user" }.forEach {
            write(
                "chat",
                "messages",
                WriteOp.UPDATE,
                buildJsonObject {
                    put("id", text(it.str("id")))
                    put("read_at", text(now()))
                },
            )
        }
    }

    fun createMessage(
        friendId: String,
        role: String,
        content: String,
        status: String = "completed",
    ): Message {
        val id = UUID.randomUUID().toString()
        val record = write(
            "chat",
            "messages",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(id))
                put("friend_id", text(friendId))
                put("role", text(role))
                put("kind", text("chat"))
                put("content", text(content))
                put("proactive", number(0))
                put("status", text(status))
            },
        )!!
        return Message(id, friendId, role, content, status, record.str("created_at"))
    }

    fun updateMessage(id: String, content: String, status: String) {
        write(
            "chat",
            "messages",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(id))
                put("content", text(content))
                put("status", text(status))
            },
        )
    }

    private fun rawMemories(friendId: String): List<Memory> = read(
        "memory",
        "memories",
        mapOf("friend_id" to text(friendId)),
    ).map { it.toMemory() }

    fun memories(friendId: String): List<Memory> {
        val now = Instant.now()
        return rawMemories(friendId).filter { memory ->
            memory.layer != "short_term" ||
                memory.expiresAt?.let { MemoryEngine.parseTime(it)?.isAfter(now) } == true
        }.sortedByDescending { it.refreshedAt }
    }

    fun purgeExpiredMemories(): Int {
        val now = Instant.now()
        val expired = read(
            "memory",
            "memories",
            limit = 1_000_000,
        ).map { it.toMemory() }.filter { memory ->
            memory.layer == "short_term" &&
                (MemoryEngine.parseTime(memory.expiresAt) ?: now) <= now
        }
        expired.forEach { memory ->
            core.write(
                WriteRequest(
                    "memory",
                    "memories",
                    WriteOp.DELETE,
                    buildJsonObject { put("id", text(memory.id)) },
                ),
            )
        }
        return expired.size
    }

    private fun JsonObject.toMemory(): Memory = Memory(
        id = str("id"),
        friendId = str("friend_id"),
        tag = str("tag").ifBlank { "normal" },
        layer = str("layer"),
        content = str("content"),
        importance = dbl("importance"),
        context = str("context").ifBlank { null },
        expiresAt = str("expires_at").ifBlank { null },
        createdAt = str("created_at"),
        refreshedAt = str("refreshed_at").ifBlank { str("created_at") },
        updatedAt = str("updated_at").ifBlank { null },
    )

    fun addMemory(
        friendId: String,
        content: String,
        layer: String = "pinned",
        importance: Double = 0.5,
        context: String? = null,
    ): Memory = saveMemory(
        friendId,
        content = content,
        tag = "notebook",
        layer = layer,
        context = context,
        importance = importance,
        actor = "user",
    ).first

    private fun saveMemory(
        friendId: String,
        content: String,
        tag: String,
        layer: String,
        context: String?,
        importance: Double,
        actor: String,
    ): Pair<Memory, Boolean> {
        val body = content.trim()
        require(body.isNotEmpty()) { "记忆内容不能为空" }
        require(tag in MemoryEngine.TAGS) { "非法 tag：$tag" }
        require(layer in MemoryEngine.LAYERS) { "非法 layer：$layer" }
        val scoreValue = importance.coerceIn(0.0, 1.0)
        val sameLayer = rawMemories(friendId)
            .filter { it.layer == layer }
            .sortedByDescending { it.createdAt }
            .take(MemoryEngine.DEDUP_WINDOW)
        var best: Memory? = null
        var bestScore = 0.0
        for (candidate in sameLayer) {
            val score = MemoryEngine.similarity(candidate.content, body)
            if (score > bestScore) {
                best = candidate
                bestScore = score
            }
        }
        val stamp = now()
        if (best != null && bestScore >= MemoryEngine.DEDUP_THRESHOLD) {
            val mergedImportance = maxOf(best.importance, scoreValue)
            val after = write(
                "memory",
                "memories",
                WriteOp.UPDATE,
                buildJsonObject {
                    put("id", text(best.id))
                    put("content", text(body))
                    put("importance", number(mergedImportance))
                    put("refreshed_at", text(stamp))
                    put("updated_at", text(stamp))
                    if (!context.isNullOrBlank()) put("context", text(context))
                },
            )!!
            memoryEvent(
                friendId,
                best.id,
                "system",
                "update",
                buildJsonObject {
                    put("content", text(best.content))
                    put("importance", number(best.importance))
                },
                buildJsonObject {
                    put("content", text(body))
                    put("importance", number(mergedImportance))
                    put("reason", text("dedup_merge"))
                },
            )
            return after.toMemory() to true
        }

        val id = UUID.randomUUID().toString()
        val expiry = if (layer == "short_term") {
            Instant.now().plusSeconds(MemoryEngine.SHORT_TERM_DAYS * 24 * 60 * 60).toString()
        } else {
            null
        }
        val record = write(
            "memory",
            "memories",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(id))
                put("friend_id", text(friendId))
                put("tag", text(tag))
                put("layer", text(layer))
                put("content", text(body))
                put("context", context?.let(::text) ?: JsonNull)
                put("importance", number(scoreValue))
                put("expires_at", expiry?.let(::text) ?: JsonNull)
                put("created_at", text(stamp))
                put("refreshed_at", text(stamp))
            },
        )!!
        memoryEvent(friendId, id, actor, "create", null, record)
        return record.toMemory() to false
    }

    fun updateMemory(
        memory: Memory,
        content: String = memory.content,
        importance: Double = memory.importance,
        layer: String = memory.layer,
    ): Memory {
        val before = read(
            "memory",
            "memories",
            mapOf("id" to text(memory.id)),
            1,
        ).firstOrNull()
        val body = content.trim()
        require(body.isNotEmpty()) { "记忆内容不能为空" }
        require(layer in MemoryEngine.LAYERS) { "非法 layer：$layer" }
        val scoreValue = importance.coerceIn(0.0, 1.0)
        val patch = buildJsonObject {
            put("id", text(memory.id))
            if (body != memory.content) put("content", text(body))
            if (scoreValue != memory.importance) put("importance", number(scoreValue))
            if (layer != memory.layer) {
                put("layer", text(layer))
                if (layer == "short_term") {
                    put(
                        "expires_at",
                        text(Instant.now().plusSeconds(MemoryEngine.SHORT_TERM_DAYS * 24 * 60 * 60).toString()),
                    )
                } else {
                    put("expires_at", JsonNull)
                }
            }
        }
        if (patch.size <= 1) return memory
        val changed = buildJsonObject {
            patch.forEach { (key, value) -> put(key, value) }
            put("updated_at", text(now()))
        }
        val after = write(
            "memory",
            "memories",
            WriteOp.UPDATE,
            changed,
        )!!
        memoryEvent(memory.friendId, memory.id, "user", "update", before, after)
        return after.toMemory()
    }

    fun deleteMemory(memory: Memory) {
        val before = read(
            "memory",
            "memories",
            mapOf("id" to text(memory.id)),
            1,
        ).firstOrNull()
        write("memory", "memories", WriteOp.DELETE, buildJsonObject { put("id", text(memory.id)) })
        deleteEmbedding(memory.id)
        memoryEvent(
            memory.friendId,
            memory.id,
            "user",
            "delete",
            before,
            buildJsonObject { put("deleted", bool(true)) },
        )
    }

    private fun deleteEmbedding(ownerId: String) {
        read(
            "memory",
            "embeddings",
            mapOf(
                "owner_type" to text("memory"),
                "owner_id" to text(ownerId),
                "model" to text(EMBEDDING_MODEL),
            ),
            10,
        ).forEach { row ->
            write(
                "memory",
                "embeddings",
                WriteOp.DELETE,
                buildJsonObject {
                    put("owner_type", text(row.str("owner_type")))
                    put("owner_id", text(row.str("owner_id")))
                    put("model", text(row.str("model")))
                },
            )
        }
    }

    private fun contentDigest(text: String): String =
        MessageDigest.getInstance("SHA-1")
            .digest(text.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    private fun encodeVector(vector: List<Float>): String {
        val buffer = ByteBuffer.allocate(vector.size * 4).order(ByteOrder.LITTLE_ENDIAN)
        vector.forEach { buffer.putFloat(it) }
        return Base64.getEncoder().encodeToString(buffer.array())
    }

    private fun decodeVector(value: String): List<Float> {
        val bytes = Base64.getDecoder().decode(value)
        val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        return List(bytes.size / 4) { buffer.getFloat() }
    }

    fun runEmbeddingBackfill(limit: Int = 64): Int {
        if (!EmbeddingBridge.isReady()) return 0
        val all = read("memory", "memories", limit = 1_000_000).map { it.toMemory() }
            .filter { it.layer != "short_term" }
        val rows = read(
            "memory",
            "embeddings",
            mapOf("owner_type" to text("memory"), "model" to text(EMBEDDING_MODEL)),
            1_000_000,
        )
        val known = rows.associateBy { it.str("owner_id") }
        var changed = 0
        for (memory in all) {
            val digest = contentDigest(memory.content)
            val existing = known[memory.id]
            if (existing != null && existing.str("content_hash") == digest) continue
            val vector = EmbeddingBridge.embed(memory.content)
            if (vector.size != EMBEDDING_DIM) return changed
            val data = buildJsonObject {
                put("owner_type", text("memory"))
                put("owner_id", text(memory.id))
                put("friend_id", text(memory.friendId))
                put("model", text(EMBEDDING_MODEL))
                put("dim", number(vector.size))
                put("content_hash", text(digest))
                put("vector", text(encodeVector(vector)))
                put("deleted_at", JsonNull)
            }
            if (existing == null) {
                try {
                    write("memory", "embeddings", WriteOp.CREATE, data)
                } catch (error: SQLiteConstraintException) {
                    write("memory", "embeddings", WriteOp.UPDATE, data) ?: throw error
                }
            } else {
                write("memory", "embeddings", WriteOp.UPDATE, data)
            }
            changed += 1
            if (changed >= limit) break
        }
        return changed
    }

    fun vectorRecall(
        friendId: String,
        query: String,
        excludeIds: Set<String> = emptySet(),
    ): List<Memory> {
        if (!EmbeddingBridge.isReady() || query.isBlank()) return emptyList()
        val queryVector = EmbeddingBridge.embed(query)
        if (queryVector.size != EMBEDDING_DIM) return emptyList()
        val candidates = memories(friendId)
            .filter { it.layer != "short_term" && it.id !in excludeIds }
            .associateBy { it.id }
        val rows = read(
            "memory",
            "embeddings",
            mapOf(
                "friend_id" to text(friendId),
                "owner_type" to text("memory"),
                "model" to text(EMBEDDING_MODEL),
            ),
            1_000_000,
        )
        val scored = mutableListOf<Pair<Double, Memory>>()
        for (row in rows) {
            val memory = candidates[row.str("owner_id")] ?: continue
            val vector = runCatching { decodeVector(row.str("vector")) }.getOrNull() ?: continue
            if (vector.size != queryVector.size) continue
            var score = 0.0
            for (index in vector.indices) score += queryVector[index] * vector[index]
            if (score >= EMBEDDING_MIN_SIMILARITY) scored += score to memory
        }
        return scored.sortedByDescending { it.first }.take(EMBEDDING_TOP_K).map { it.second }
    }

    fun recallMemories(friendId: String, query: String): List<Memory> {
        val all = memories(friendId)
        val terms = query.split(Regex("[\\s，。、！？!?,.;:：；]+")).filter { it.isNotBlank() }
        val strict = if (terms.isEmpty()) {
            emptyList()
        } else {
            all.filter { memory ->
                terms.any { term -> memory.content.contains(term, ignoreCase = true) }
            }.sortedByDescending { MemoryEngine.memoryScore(it) }
        }
        val keywordResult = if (strict.size >= 10) {
            strict.take(10)
        } else {
            val seen = strict.map { it.id }.toSet()
            val rest = all.filter {
                it.id !in seen && it.layer in setOf("pinned", "permanent", "long_term")
            }.sortedByDescending { it.refreshedAt }
            (strict + rest).take(10)
        }
        if (keywordResult.size >= 10 || query.isBlank()) return keywordResult
        val seen = keywordResult.map { it.id }.toSet().toMutableSet()
        val merged = keywordResult.toMutableList()
        for (memory in vectorRecall(friendId, query, seen)) {
            if (seen.add(memory.id)) merged += memory
            if (merged.size >= 10) break
        }
        return merged.take(10)
    }

    fun searchMemories(
        friendId: String,
        layer: String? = null,
        search: String? = null,
        sort: String = "recent",
        limit: Int = 50,
        offset: Int = 0,
    ): MemorySearchResult {
        val all = memories(friendId)
        val counts = MemoryEngine.LAYERS.associateWith { key -> all.count { it.layer == key } }
        val filtered = all.filter { memory ->
            (layer.isNullOrBlank() || memory.layer == layer) &&
                (search.isNullOrBlank() || memory.content.contains(search, ignoreCase = true))
        }.let { items ->
            when (sort) {
                "importance" -> items.sortedByDescending { it.importance }
                "created" -> items.sortedByDescending { it.createdAt }
                else -> items.sortedByDescending { it.refreshedAt }
            }
        }
        return MemorySearchResult(
            items = filtered.drop(offset).take(limit),
            total = filtered.size,
            layerCounts = counts,
        )
    }

    fun memoryEvents(friendId: String): List<MemoryEvent> = read(
        "memory",
        "memory_events",
        mapOf("friend_id" to text(friendId)),
        500,
    ).sortedByDescending { it.str("created_at") }.map {
        MemoryEvent(
            id = it.str("id"),
            memoryId = it.str("memory_id").ifBlank { null },
            actor = it.str("actor"),
            action = it.str("action"),
            beforeJson = it.str("before_json").ifBlank { null },
            afterJson = it.str("after_json").ifBlank { null },
            createdAt = it.str("created_at"),
        )
    }

    private fun friendEpisodes(friendId: String): List<FriendEpisode> = read(
        "memory",
        "friend_episodes",
        mapOf("friend_id" to text(friendId)),
        500,
    ).sortedByDescending { it.str("occurred_at") }.map {
        FriendEpisode(
            id = it.str("id"),
            friendId = it.str("friend_id"),
            kind = it.str("kind"),
            summary = it.str("summary"),
            meaning = it.str("meaning").ifBlank { null },
            unresolved = it.str("unresolved").ifBlank { null },
            confidence = it.dbl("confidence"),
            occurredAt = it.str("occurred_at"),
        )
    }

    private fun episodeNotes(friendId: String): EpisodeNotes {
        val rows = friendEpisodes(friendId).take(20)
        if (rows.isEmpty()) return EpisodeNotes()
        fun line(row: FriendEpisode): String = buildString {
            append("- ")
            append(row.summary)
            row.meaning?.let { append("（对你来说：$it）") }
            row.unresolved?.let { append("（还挂着：$it）") }
        }
        val episodes = rows.filter { it.kind == "episode" }.take(4).joinToString("\n") { line(it) }
        val insights = rows.filter { it.kind == "insight" }
        val corrections = rows.filter { it.kind == "correction" }.take(3)
        val sure = insights.filter { it.confidence >= 0.6 }.take(4)
        val unsure = insights.filter { it.confidence < 0.6 }.take(3)
        return EpisodeNotes(
            episodes = episodes,
            understanding = (corrections + sure).joinToString("\n") { line(it) },
            uncertain = unsure.joinToString("\n") { line(it) },
        )
    }

    private fun saveEpisode(
        friendId: String,
        kind: String,
        summary: String,
        meaning: String?,
        unresolved: String?,
        confidence: Double,
        evidence: JSONArray?,
        sourceIds: JSONArray?,
        occurredAt: String,
    ) {
        val body = summary.trim()
        if (body.isBlank() || kind !in setOf("episode", "insight", "correction")) return
        if (friendEpisodes(friendId).any { it.kind == kind && it.summary == body }) return
        write(
            "memory",
            "friend_episodes",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(UUID.randomUUID().toString()))
                put("friend_id", text(friendId))
                put("kind", text(kind))
                put("summary", text(body.take(1000)))
                put("meaning", meaning?.let(::text) ?: JsonNull)
                put("tone", JsonNull)
                put("unresolved", unresolved?.let(::text) ?: JsonNull)
                put("importance", number(if (kind == "episode") 0.5 else 0.7))
                put("confidence", number(confidence.coerceIn(0.0, 1.0)))
                put("evidence_json", text((evidence ?: JSONArray()).toString()))
                put("source_message_ids_json", text((sourceIds ?: JSONArray()).toString()))
                put("occurred_at", text(occurredAt))
                put("created_at", text(now()))
            },
        )
    }

    fun expressionSamples(friendId: String, kind: String = "voice"): List<ExpressionSample> = read(
        "expression",
        "expression_samples",
        mapOf("friend_id" to text(friendId), "kind" to text(kind)),
        500,
    ).sortedBy { it.str("created_at") }.map {
        ExpressionSample(
            id = it.str("id"),
            friendId = it.str("friend_id"),
            kind = it.str("kind"),
            text = it.str("text"),
            situation = it.str("situation"),
        )
    }

    fun addExpressionSample(friendId: String, text: String, kind: String = "voice") {
        val body = text.trim()
        require(body.isNotEmpty()) { "表达样本不能为空" }
        write(
            "expression",
            "expression_samples",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(UUID.randomUUID().toString()))
                put("friend_id", text(friendId))
                put("kind", text(kind))
                put("text", text(body))
                put("situation", text(""))
                put("score", number(1.0))
                put("source", text("user"))
                put("created_at", text(now()))
                put("updated_at", text(now()))
            },
        )
    }

    fun deleteExpressionSample(sampleId: String) {
        write(
            "expression",
            "expression_samples",
            WriteOp.DELETE,
            buildJsonObject { put("id", text(sampleId)) },
        )
    }

    fun styleProfile(friendId: String): StyleProfileData {
        val row = read(
            "expression",
            "style_profiles",
            mapOf("friend_id" to text(friendId)),
            1,
        ).firstOrNull()
        return if (row == null) {
            SpeechStyle.emptyProfile()
        } else {
            SpeechStyle.parseProfile(row.str("profile_json"), row.int("version"))
        }
    }

    private fun saveStyleProfile(friendId: String, profile: StyleProfileData) {
        val exists = read(
            "expression",
            "style_profiles",
            mapOf("friend_id" to text(friendId)),
            1,
        ).isNotEmpty()
        val data = buildJsonObject {
            put("friend_id", text(friendId))
            put("profile_json", text(SpeechStyle.encodeProfile(profile)))
            put("version", number(profile.version))
            put("updated_at", text(now()))
            if (!exists) put("created_at", text(now()))
        }
        write(
            "expression",
            "style_profiles",
            if (exists) WriteOp.UPDATE else WriteOp.CREATE,
            data,
        )
    }

    private fun writeStyleEvent(
        friendId: String,
        eventType: String,
        summary: String,
        changesJson: String?,
        userText: String?,
        assistantExcerpt: String?,
        reason: String?,
        before: StyleProfileData,
        after: StyleProfileData,
    ) {
        write(
            "expression",
            "style_events",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(UUID.randomUUID().toString()))
                put("friend_id", text(friendId))
                put("event_type", text(eventType))
                put("summary", summary.let(::text))
                put("changes_json", changesJson?.let(::text) ?: JsonNull)
                put("user_text", userText?.takeIf { it.isNotBlank() }?.let(::text) ?: JsonNull)
                put(
                    "assistant_excerpt",
                    assistantExcerpt?.takeIf { it.isNotBlank() }?.let(::text) ?: JsonNull,
                )
                put("reason", reason?.takeIf { it.isNotBlank() }?.let(::text) ?: JsonNull)
                put("before_version", number(before.version))
                put("after_version", number(after.version))
                put("before_profile_json", text(SpeechStyle.encodeProfile(before)))
                put("after_profile_json", text(SpeechStyle.encodeProfile(after)))
                put("created_at", text(now()))
            },
        )
    }

    fun applyStyleChanges(
        friendId: String,
        changes: List<StyleChangeInput>,
        summary: String? = null,
        eventType: String = "manual",
        userText: String? = null,
        assistantExcerpt: String? = null,
        reason: String? = null,
    ): StyleProfileData {
        val before = styleProfile(friendId)
        val (after, applied) = SpeechStyle.applyChanges(before, changes)
        saveStyleProfile(friendId, after)
        val changesJson = JSONArray().apply {
            applied.forEach { item ->
                put(
                    JSONObject()
                        .put("action", item.action)
                        .put("section", item.section)
                        .put("line_id", item.lineId)
                        .put("lesson", item.lesson)
                        .put("hits", item.hits),
                )
            }
        }.toString()
        writeStyleEvent(
            friendId,
            eventType,
            summary ?: "修改说话方式档案",
            changesJson,
            userText,
            assistantExcerpt,
            reason,
            before,
            after,
        )
        return after
    }

    fun styleEvents(friendId: String): List<StyleEvent> = read(
        "expression",
        "style_events",
        mapOf("friend_id" to text(friendId)),
        500,
    ).sortedByDescending { it.str("created_at") }.map {
        StyleEvent(
            id = it.str("id"),
            eventType = it.str("event_type"),
            summary = it.str("summary"),
            changesJson = it.str("changes_json"),
            userText = it.str("user_text"),
            assistantExcerpt = it.str("assistant_excerpt"),
            reason = it.str("reason"),
            beforeVersion = it.int("before_version"),
            afterVersion = it.int("after_version"),
            beforeProfileJson = it.str("before_profile_json"),
            afterProfileJson = it.str("after_profile_json"),
            createdAt = it.str("created_at"),
        )
    }

    fun rollbackStyle(friendId: String, eventId: String? = null): StyleProfileData {
        val events = styleEvents(friendId)
        val source = if (eventId.isNullOrBlank()) {
            events.firstOrNull { it.beforeProfileJson.isNotBlank() }
        } else {
            events.firstOrNull { it.id == eventId }
        } ?: error("找不到这条学习记录")
        val before = styleProfile(friendId)
        val parsed = SpeechStyle.parseProfile(source.beforeProfileJson, 0)
        val after = StyleProfileData(before.version + 1, parsed.sections)
        saveStyleProfile(friendId, after)
        writeStyleEvent(
            friendId,
            "rollback",
            "撤销学习事件 ${source.id}",
            null,
            null,
            null,
            "rollback:${source.id}",
            before,
            after,
        )
        return after
    }

    fun resetStyle(friendId: String): StyleProfileData {
        val before = styleProfile(friendId)
        val after = SpeechStyle.emptyProfile(before.version + 1)
        saveStyleProfile(friendId, after)
        writeStyleEvent(
            friendId,
            "reset",
            "清空说话方式档案",
            null,
            null,
            null,
            null,
            before,
            after,
        )
        return after
    }

    private fun memoryEvent(
        friendId: String,
        memoryId: String,
        actor: String,
        action: String,
        before: JsonObject?,
        after: JsonObject?,
    ) {
        write(
            "memory",
            "memory_events",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(UUID.randomUUID().toString()))
                put("friend_id", text(friendId))
                put("memory_id", text(memoryId))
                put("actor", text(actor))
                put("action", text(action))
                put("before_json", before?.let { text(it.toString()) } ?: JsonNull)
                put("after_json", after?.let { text(it.toString()) } ?: JsonNull)
                put("created_at", text(now()))
            },
        )
    }

    fun schedules(friendId: String): List<Schedule> = read(
        "schedule",
        "schedules",
        mapOf("friend_id" to text(friendId)),
    ).sortedBy { it.str("date_local") + it.str("time_local") }
        .map {
            Schedule(
                it.str("id"),
                it.str("friend_id"),
                it.str("title"),
                it.str("date_local"),
                it.str("time_local"),
                it.int("advance_minutes"),
                it.str("state"),
            )
        }

    fun createSchedule(friendId: String, title: String, date: String, time: String): Schedule {
        val id = UUID.randomUUID().toString()
        val record = write(
            "schedule",
            "schedules",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(id))
                put("friend_id", text(friendId))
                put("title", text(title))
                put("nature", text("remind"))
                put("date_local", text(date))
                put("time_local", if (time.isBlank()) JsonNull else text(time))
                put("advance_minutes", number(0))
                put("state", text("pending"))
                put("owner", text("user"))
                put("source", text("ui"))
            },
        )!!
        scheduleEvent(friendId, id, "create", null, record)
        return Schedule(
            id,
            friendId,
            title,
            date,
            time,
            record.int("advance_minutes"),
            record.str("state"),
        )
    }

    fun settleSchedule(schedule: Schedule, reason: String) {
        val before = scheduleRecord(schedule.id)
        val after = write(
            "schedule",
            "schedules",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(schedule.id))
                put("state", text("settled"))
                put("settled_at", text(now()))
                put("settled_reason", text(reason))
            },
        )
        scheduleEvent(schedule.friendId, schedule.id, "settle", before, after)
    }

    fun updateSchedule(
        schedule: Schedule,
        title: String,
        date: String,
        time: String,
    ): Schedule {
        val before = scheduleRecord(schedule.id)
        val after = write(
            "schedule",
            "schedules",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(schedule.id))
                put("title", text(title))
                put("date_local", text(date))
                put("time_local", if (time.isBlank()) JsonNull else text(time))
            },
        )
        scheduleEvent(schedule.friendId, schedule.id, "update", before, after)
        return Schedule(
            schedule.id,
            schedule.friendId,
            title,
            date,
            time,
            schedule.advanceMinutes,
            schedule.state,
        )
    }

    fun deleteSchedule(schedule: Schedule) {
        val before = scheduleRecord(schedule.id)
        write("schedule", "schedules", WriteOp.DELETE, buildJsonObject { put("id", text(schedule.id)) })
        scheduleEvent(schedule.friendId, schedule.id, "delete", before, null)
    }

    fun pendingSchedules(): List<Schedule> = read(
        "schedule",
        "schedules",
        emptyMap(),
        1_000_000,
    ).mapNotNull(::toSchedule)

    fun scheduleById(id: String): Schedule? = scheduleRecord(id)?.let(::toSchedule)

    fun remindSchedule(id: String): String? {
        val record = scheduleRecord(id) ?: return null
        val schedule = toSchedule(record) ?: return null
        if (schedule.state !in setOf("pending", "active") || schedule.timeLocal.isBlank()) return null
        val reminded = read(
            "schedule",
            "schedule_events",
            mapOf("schedule_id" to text(id)),
        ).any { it.str("action") == "remind" }
        if (reminded) return null
        createMessage(
            schedule.friendId,
            "system",
            "日程提醒：${schedule.title}",
        )
        scheduleEvent(schedule.friendId, schedule.id, "remind", null, record, actor = "system")
        return schedule.title
    }

    private fun scheduleRecord(id: String): JsonObject? = read(
        "schedule",
        "schedules",
        mapOf("id" to text(id)),
        1,
    ).firstOrNull()

    private fun toSchedule(it: JsonObject): Schedule? {
        val id = it.str("id")
        if (id.isBlank()) return null
        return Schedule(
            id,
            it.str("friend_id"),
            it.str("title"),
            it.str("date_local"),
            it.str("time_local"),
            it.int("advance_minutes"),
            it.str("state"),
        )
    }

    private fun scheduleEvent(
        friendId: String,
        scheduleId: String,
        action: String,
        before: JsonObject?,
        after: JsonObject?,
        actor: String = "user",
    ) {
        write(
            "schedule",
            "schedule_events",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(UUID.randomUUID().toString()))
                put("friend_id", text(friendId))
                put("schedule_id", text(scheduleId))
                put("actor", text(actor))
                put("action", text(action))
                put("before_json", before?.let { text(it.toString()) } ?: JsonNull)
                put("after_json", after?.let { text(it.toString()) } ?: JsonNull)
            },
        )
    }

    fun documents(friendId: String): List<KnowledgeDocument> = read(
        "document",
        "documents",
        mapOf("friend_id" to text(friendId)),
    ).map {
        KnowledgeDocument(
            it.str("id"),
            it.str("friend_id"),
            it.str("name"),
            it.str("kind"),
            it.int("chars"),
            it.str("status"),
        )
    }

    fun importDocument(friendId: String, name: String, kind: String, content: String) {
        val documentId = UUID.randomUUID().toString()
        write(
            "document",
            "documents",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(documentId))
                put("friend_id", text(friendId))
                put("name", text(name))
                put("kind", text(kind))
                put("chars", number(content.length))
                put("text", text(content))
                put("status", text("ready"))
            },
        )
        var start = 0
        var index = 0
        while (start < content.length) {
            val end = (start + 800).coerceAtMost(content.length)
            write(
                "document",
                "document_chunks",
                WriteOp.CREATE,
                buildJsonObject {
                    put("document_id", text(documentId))
                    put("friend_id", text(friendId))
                    put("seq", number(index))
                    put("text", text(content.substring(start, end)))
                },
            )
            if (end == content.length) break
            start = end - 100
            index += 1
        }
    }

    fun deleteDocument(documentId: String) {
        read("document", "document_chunks", mapOf("document_id" to text(documentId))).forEach { chunk ->
            write("document", "document_chunks", WriteOp.DELETE, buildJsonObject {
                put("document_id", text(documentId))
                put("seq", chunk.getValue("seq"))
            })
        }
        write("document", "documents", WriteOp.DELETE, buildJsonObject { put("id", text(documentId)) })
    }

    fun searchDocuments(friendId: String, query: String): List<DocumentHit> {
        if (query.isBlank()) return emptyList()
        return read(
            "document",
            "document_chunks",
            mapOf("friend_id" to text(friendId)),
            2000,
        ).filter { it.str("text").contains(query, ignoreCase = true) }
            .take(20)
            .map { DocumentHit(it.str("document_id"), it.str("text")) }
    }

    fun setting(key: String): String? = read(
        "settings",
        "settings",
        mapOf(
            "scope" to text("product"),
            "owner_id" to text("yumeFriend"),
            "key" to text(key),
        ),
        1,
    ).firstOrNull()?.str("value_json")

    fun putSetting(key: String, valueJson: String) {
        val existing = read(
            "settings",
            "settings",
            mapOf(
                "scope" to text("product"),
                "owner_id" to text("yumeFriend"),
                "key" to text(key),
            ),
            1,
        ).isNotEmpty()
        write(
            "settings",
            "settings",
            if (existing) WriteOp.UPDATE else WriteOp.CREATE,
            buildJsonObject {
                put("scope", text("product"))
                put("owner_id", text("yumeFriend"))
                put("key", text(key))
                put("value_json", text(valueJson))
            },
        )
    }

    fun llmConfig(): LlmConfig? {
        val base = setting("llm_base_url")?.removeSurrounding("\"") ?: return null
        val key = setting("llm_api_key")?.removeSurrounding("\"") ?: return null
        val model = setting("llm_model")?.removeSurrounding("\"") ?: return null
        if (base.isBlank() || key.isBlank() || model.isBlank()) return null
        return LlmConfig(base, key, model)
    }

    fun loadTheme(): AppTheme {
        val raw = setting("theme") ?: return AppTheme()
        return try {
            val value = json.parseToJsonElement(raw) as JsonObject
            AppTheme(value.str("color").ifBlank { "paper" }, value.str("mode").ifBlank { "light" })
        } catch (_: Exception) {
            AppTheme()
        }
    }

    fun saveTheme(theme: AppTheme) {
        putSetting(
            "theme",
            buildJsonObject {
                put("color", text(theme.color))
                put("mode", text(theme.mode))
            }.toString(),
        )
    }

    fun voices(): List<Voice> = read("voice", "voices", limit = 500)
        .sortedBy { it.str("name") }
        .map {
            val config = runCatching {
                json.parseToJsonElement(it.str("config_json")) as JsonObject
            }.getOrNull()
            Voice(
                it.str("id"),
                it.str("name"),
                config?.str("engine_voice").orEmpty(),
                config?.str("locale").orEmpty(),
            )
        }

    fun voiceById(id: String): Voice? = voices().find { it.id == id }

    fun features(): FeatureFlags = FeatureFlags(
        memory = featureEnabled("feature_memory_enabled"),
        schedule = featureEnabled("feature_schedule_enabled"),
        voice = featureEnabled("feature_voice_enabled"),
        knowledge = featureEnabled("feature_knowledge_enabled"),
    )

    fun setFeature(key: String, enabled: Boolean) {
        putSetting(key, JsonPrimitive(enabled).toString())
    }

    private fun featureEnabled(key: String): Boolean {
        val raw = setting(key) ?: return true
        return raw.removeSurrounding("\"") == "true"
    }

    fun ensureBuiltInVisualPacks() {
        val packs = listOf(
            Triple(PORTRAIT_PACK_ID, "portrait", "YUI 立绘"),
            Triple(LIVE2D_PACK_ID, "live2d", "YUI Live2D"),
        )
        packs.forEach { (id, kind, name) ->
            val exists = read(
                "visual",
                "visual_packs",
                mapOf("id" to text(id)),
                1,
            ).isNotEmpty()
            if (exists) return@forEach
            val manifest = if (kind == "portrait") {
                buildJsonObject {
                    put("preview_url", text("portraits/yui/正常.png"))
                    put(
                        "images",
                        buildJsonObject {
                            YUI_MOODS.forEach { mood ->
                                put(mood, text("portraits/yui/$mood.png"))
                            }
                        },
                    )
                }
            } else {
                buildJsonObject {
                    put("model_url", text("live2d/yui/yui-origin.model3.json"))
                    put("preview_url", text("live2d/yui/preview.png"))
                }
            }
            write(
                "visual",
                "visual_packs",
                WriteOp.CREATE,
                buildJsonObject {
                    put("id", text(id))
                    put("kind", text(kind))
                    put("name", text(name))
                    put("manifest_json", text(manifest.toString()))
                },
            )
        }
    }

    fun visualPacks(): List<VisualPack> = read(
        "visual",
        "visual_packs",
        limit = 100,
    ).mapNotNull { item ->
        val manifest = runCatching {
            json.parseToJsonElement(item.str("manifest_json")) as JsonObject
        }.getOrNull() ?: return@mapNotNull null
        val images = (manifest["images"] as? JsonObject)
            ?.mapValues { (_, value) -> value.jsonPrimitive.content }
            .orEmpty()
        VisualPack(
            id = item.str("id"),
            kind = item.str("kind"),
            name = item.str("name"),
            previewPath = manifest["preview_url"]?.jsonPrimitive?.content.orEmpty(),
            modelPath = manifest["model_url"]?.jsonPrimitive?.content.orEmpty(),
            images = images,
        )
    }

    fun visualPackById(id: String?): VisualPack? = visualPacks().find { it.id == id }

    fun normalizeFriendVisualDefaults() {
        read("friend", "friends", limit = 500).forEach { item ->
            if (item.str("visual_mode") == "none" || item.str("visual_pack_id").isBlank()) {
                write(
                    "friend",
                    "friends",
                    WriteOp.UPDATE,
                    buildJsonObject {
                        put("id", text(item.str("id")))
                        put("visual_mode", text("portrait"))
                        put("visual_pack_id", text(PORTRAIT_PACK_ID))
                    },
                )
            }
        }
    }

    fun addVoice(name: String, engineVoice: String, locale: String): Voice {
        val id = UUID.randomUUID().toString()
        write(
            "voice",
            "voices",
            WriteOp.CREATE,
            buildJsonObject {
                put("id", text(id))
                put("name", text(name))
                put("provider", text("system"))
                put(
                    "config_json",
                    text(
                        buildJsonObject {
                            put("engine_voice", text(engineVoice))
                            put("locale", text(locale))
                        }.toString(),
                    ),
                )
                put("speed", number(1.0))
            },
        )
        return Voice(id, name, engineVoice, locale)
    }

    fun deleteVoice(voiceId: String) {
        write("voice", "voices", WriteOp.DELETE, buildJsonObject { put("id", text(voiceId)) })
    }

    fun bindVoice(friendId: String, voiceId: String?, replyEnabled: Boolean) {
        write(
            "friend",
            "friends",
            WriteOp.UPDATE,
            buildJsonObject {
                put("id", text(friendId))
                put("voice_id", voiceId?.let(::text) ?: JsonNull)
                put("voice_reply_enabled", number(if (replyEnabled) 1 else 0))
            },
        )
    }

    fun importLegacy(context: android.content.Context, dbFile: java.io.File) {
        LegacyImport.run(
            dbFile,
            create = { module, entity, data -> write(module, entity, WriteOp.CREATE, data) },
            putSetting = ::putSetting,
            saveAvatar = { relativePath ->
                relativePath?.let { AssetStore.saveFile(context, java.io.File(context.filesDir, it)) }
            },
        )
    }

    private suspend fun streamReply(
        friend: Friend,
        userText: String,
        assistantId: String,
        emit: suspend (ChatEvent) -> Unit,
        onDelta: (String) -> Unit,
    ) {
        try {
            val config = llmConfig() ?: error("请先在设置里填写模型")
            val memoryText = if (featureEnabled("feature_memory_enabled")) {
                val vectorMemories = vectorRecall(friend.id, userText)
                MemoryEngine.selectMemories(
                    memories(friend.id),
                    focusText = userText,
                    extraMemories = vectorMemories,
                )
                    .joinToString("\n") { MemoryEngine.formatMemoryLine(it) }
            } else {
                ""
            }
            val knowledgeText = if (featureEnabled("feature_knowledge_enabled")) {
                searchDocuments(friend.id, userText).take(4).joinToString("\n") { "- ${it.text.take(400)}" }
            } else {
                ""
            }
            val notes = if (featureEnabled("feature_memory_enabled")) {
                episodeNotes(friend.id)
            } else {
                EpisodeNotes()
            }
            val expressionText = expressionSamples(friend.id).take(16)
                .joinToString("\n") { "- ${it.text}" }
            val styleNote = SpeechStyle.promptNote(styleProfile(friend.id))
            val history = messages(friend.id)
                .filter { it.id != assistantId && it.status != "error" && it.content.isNotBlank() }
                .takeLast(20)
            val localTime = LocalDateTime.now()
            val messages = mutableListOf<Pair<String, String>>()
            messages += "system" to buildString {
                append("你是「${friend.name}」。\n\n# 你是谁\n")
                append(friend.personality)
                if (friend.customInstructions.isNotBlank()) {
                    append("\n\n# 你的说话习惯\n${friend.customInstructions}")
                }
                append("\n\n# 你说话的规矩\n${SpeechStyle.SPEECH_STYLE_BLOCK}")
                if (friend.avatarDescription.isNotBlank()) {
                    append("\n\n# 你的样子\n${friend.avatarDescription}")
                }
                if (expressionText.isNotBlank()) {
                    append("\n\n# 你的表达样本\n${SpeechStyle.EXPRESSION_SAMPLE_RULES}\n$expressionText")
                }
                if (styleNote.isNotBlank()) {
                    append("\n\n# 你学到的说话方式\n${SpeechStyle.STYLE_PROFILE_RULES}\n$styleNote")
                }
                if (memoryText.isNotBlank()) append("\n\n# 你记得的事\n$memoryText")
                if (featureEnabled("feature_memory_enabled")) {
                    append("\n\n# 记忆规矩\n${MemoryEngine.LAYER_DECISION_RULES}\n\n${MemoryEngine.LAYER_EDIT_RULES}")
                }
                if (knowledgeText.isNotBlank()) append("\n\n# 你手头的资料\n$knowledgeText")
                if (notes.episodes.isNotBlank()) append("\n\n# 你们之间\n${notes.episodes}")
                if (notes.understanding.isNotBlank()) append("\n\n# 你目前对他的理解\n${notes.understanding}")
                if (notes.uncertain.isNotBlank()) append("\n\n# 你还不确定的事\n${notes.uncertain}")
                append("\n\n# 现在\n当前时间：${localTime.format(CHAT_LOCAL_TIME)}（周${"一二三四五六日"[localTime.dayOfWeek.value - 1]}）")
                append("\n只输出对话正文，不调用工具，不输出工具调用标签。")
                append(
                    "\n\n# 最后记住\n你就是「${friend.name}」—— 不是通用助手，也不是一个「什么都能配合」的工具。" +
                        "\n用你自己的性格、你自己的口气说话；人设永远优先于上面那些事务性规则。",
                )
            }
            history.forEach { messages += it.role to it.content }
            val reply = openAi.streamChat(
                config,
                messages,
                temperature = friend.temperature ?: 0.7,
                onDelta = onDelta,
            )
            check(reply.isNotBlank()) { EMPTY_CHAT_REPLY }
            updateMessage(assistantId, reply, "completed")
            emit(ChatEvent.End(messageById(assistantId)!!))
            if (SpeechStyle.looksLikeExplicitFeedback(userText)) {
                learnSpeechFeedback(friend.id, userText, reply, config)
            }
            if (featureEnabled("feature_memory_enabled")) {
                CoroutineScope(Dispatchers.IO).launch {
                    extractMemories(friend.id, messages.filter { it.first != "system" }, reply, config)
                }
            }
        } catch (error: CancellationException) {
            withContext(NonCancellable) {
                streamingDrafts[assistantId]?.let { updateMessage(assistantId, it, "partial") }
            }
            throw error
        } catch (error: Exception) {
            updateMessage(assistantId, error.message.orEmpty(), "error")
            emit(ChatEvent.Error(messageById(assistantId)!!))
        } finally {
            streamingDrafts.remove(assistantId)
        }
    }

    private suspend fun extractMemories(
        friendId: String,
        history: List<Pair<String, String>>,
        assistantContent: String,
        config: LlmConfig,
    ) {
        try {
            val existing = memories(friendId)
            val known = existing.map { it.content }.toMutableSet()
            val dialogue = history.takeLast(20)
                .joinToString("\n") { (role, content) -> "$role: $content" } +
                "\nassistant: $assistantContent"
            val reply = openAi.complete(
                config,
                listOf(
                    "system" to (
                        "从对话里提取值得记住的事实、偏好、计划或约定。" +
                            "只返回 JSON 数组，每项格式 " +
                            "{\"content\":\"...\",\"layer\":\"pinned|permanent|long_term|short_term\",\"importance\":0.5}。" +
                            "没有可记的就返回 []。不要编造。\n\n" +
                            MemoryEngine.LAYER_DECISION_RULES +
                            "\n\n【它已经记过这些了，不要重复输出】\n" +
                            existing.take(80).joinToString("\n") { "- ${it.content}" }.ifBlank { "（无）" }
                        ),
                    "user" to dialogue,
                ),
                temperature = 0.2,
            )
            val start = reply.indexOf('[')
            val end = reply.lastIndexOf(']')
            if (start < 0 || end < start) return
            val items = JSONArray(reply.substring(start, end + 1))
            for (index in 0 until minOf(items.length(), 3)) {
                val item = items.optJSONObject(index) ?: continue
                val content = item.optString("content").trim()
                if (content.isBlank() || content in known) continue
                val layer = item.optString("layer").takeIf { it in MemoryEngine.LAYERS } ?: "long_term"
                val importance = if (item.has("importance") && !item.isNull("importance")) {
                    item.optDouble("importance", 0.6).coerceIn(0.0, 1.0)
                } else {
                    0.6
                }
                saveMemory(friendId, content, "normal", layer, null, importance, "agent")
                known += content
            }
        } catch (_: Exception) {
        }
    }

    suspend fun runMemoryCatchup(
        idleSeconds: Long = 5 * 60,
        now: Instant = Instant.now(),
    ): Int {
        if (!featureEnabled("feature_memory_enabled")) return 0
        val config = llmConfig() ?: return 0
        var handled = 0
        for (friend in friends()) {
            try {
                val state = read(
                    "friend",
                    "friend_states",
                    mapOf("friend_id" to text(friend.id)),
                    1,
                ).firstOrNull()
                val watermark = state?.str("last_catchup_at").orEmpty()
                val messages = allMessages(friend.id).filter {
                    it.role in setOf("user", "assistant") && it.status != "error" && it.content.isNotBlank()
                }
                val lastAt = MemoryEngine.parseTime(messages.lastOrNull()?.createdAt) ?: continue
                if (now.epochSecond - lastAt.epochSecond < idleSeconds) continue
                val watermarkAt = MemoryEngine.parseTime(watermark)
                if (watermarkAt != null && lastAt <= watermarkAt) continue
                val selected = if (watermark.isNotBlank()) {
                    messages.filter { it.createdAt > watermark }
                } else {
                    messages.takeLast(60)
                }.take(60)
                if (selected.isEmpty()) continue
                val existing = memories(friend.id)
                val dialogue = selected.joinToString("\n") { message ->
                    "${if (message.role == "user") "用户" else "朋友"}：${message.content}"
                }
                val system = (
                    "从对话里提取值得记住的事实、偏好、计划或约定。" +
                        "只返回 JSON 数组，每项格式 " +
                        "{\"content\":\"...\",\"layer\":\"pinned|permanent|long_term|short_term\",\"importance\":0.5}。" +
                        "没有可记的就返回 []。不要编造。\n\n" +
                        MemoryEngine.LAYER_DECISION_RULES +
                        "\n\n【它已经记过这些了，不要重复输出】\n" +
                        existing.take(80).joinToString("\n") { "- ${it.content}" }.ifBlank { "（无）" }
                    )
                val reply = openAi.complete(
                    config,
                    listOf(
                        "system" to system,
                        "user" to "[对话开始]\n$dialogue\n[对话结束]",
                    ),
                    temperature = 0.3,
                )
                val start = reply.indexOf('[')
                val end = reply.lastIndexOf(']')
                if (start >= 0 && end >= start) {
                    val items = JSONArray(reply.substring(start, end + 1))
                    for (index in 0 until minOf(items.length(), 10)) {
                        val item = items.optJSONObject(index) ?: continue
                        val content = item.optString("content").trim()
                        if (content.isBlank()) continue
                        val layer = item.optString("layer").takeIf { it in MemoryEngine.LAYERS }
                            ?: "long_term"
                        val importance = if (item.has("importance") && !item.isNull("importance")) {
                            item.optDouble("importance", 0.5).coerceIn(0.0, 1.0)
                        } else {
                            0.5
                        }
                        saveMemory(
                            friend.id,
                            content,
                            "normal",
                            layer,
                            null,
                            importance,
                            "agent",
                        )
                    }
                }
                val nextWatermark = selected.last().createdAt
                if (state == null) {
                    write(
                        "friend",
                        "friend_states",
                        WriteOp.CREATE,
                        buildJsonObject {
                            put("friend_id", text(friend.id))
                            put("last_catchup_at", text(nextWatermark))
                        },
                    )
                } else {
                    write(
                        "friend",
                        "friend_states",
                        WriteOp.UPDATE,
                        buildJsonObject {
                            put("friend_id", text(friend.id))
                            put("last_catchup_at", text(nextWatermark))
                        },
                    )
                }
                handled += 1
            } catch (_: Exception) {
            }
        }
        return handled
    }

    suspend fun runMemoryReflection(
        idleSeconds: Long = 5 * 60,
        now: Instant = Instant.now(),
    ): Int {
        if (!featureEnabled("feature_memory_enabled")) return 0
        val config = llmConfig() ?: return 0
        var handled = 0
        for (friend in friends()) {
            try {
                val state = read(
                    "friend",
                    "friend_states",
                    mapOf("friend_id" to text(friend.id)),
                    1,
                ).firstOrNull() ?: continue
                val watermark = state.str("last_reflection_at")
                val messages = allMessages(friend.id).filter {
                    it.role in setOf("user", "assistant") && it.status != "error" && it.content.isNotBlank()
                }
                val lastAt = MemoryEngine.parseTime(messages.lastOrNull()?.createdAt) ?: continue
                if (now.epochSecond - lastAt.epochSecond < idleSeconds) continue
                val watermarkAt = MemoryEngine.parseTime(watermark)
                if (watermarkAt != null && lastAt <= watermarkAt) continue
                val selected = if (watermark.isNotBlank()) {
                    messages.filter { it.createdAt > watermark }
                } else {
                    messages.takeLast(80)
                }.take(80)
                if (selected.size < 4) continue
                val known = friendEpisodes(friend.id).take(20)
                    .joinToString("\n") { "- ${it.summary}" }
                    .ifBlank { "（还没有）" }
                val stateLabels = listOf(
                    "affect_json" to "情绪",
                    "energy" to "精力",
                    "concerns_json" to "在意的事",
                    "intent" to "意图",
                    "inner_note" to "内心备注",
                    "relationship_note" to "关系状态",
                    "open_loops_json" to "没结束的话题",
                    "active_thread" to "当前主话题",
                )
                val stateNote = stateLabels.mapNotNull { (key, label) ->
                    val value = state.str(key)
                    if (value.isBlank() || value == "[]" || value == "{}") null else "- $label: $value"
                }.joinToString("\n").ifBlank { "（无）" }
                val transcript = selected.joinToString("\n") { message ->
                    "[id=${message.id}] ${if (message.role == "user") "TA" else "你"}：${message.content}"
                }
                val system = """你在帮一个 AI 朋友整理刚才和 TA 的对话。
你不是在写摘要；你是在形成她真正会带进下一次对话的“经历”和“理解”。

只输出一个 JSON 对象，不要 markdown 代码围栏、不要解释、不要正文：
{
  "episodes": [
    {"summary":"发生了什么（带情境，不要逐句摘要）","meaning":"这对她/你们意味着什么","tone":"情绪底色","unresolved":"还挂着什么（可空）","importance":0.6,"confidence":0.8,"evidence":["对话里的短引文"],"source_message_ids":["消息 id"]}
  ],
  "insights": [
    {"summary":"关于 TA 或你们关系的一条理解","meaning":"为什么这么判断","confidence":0.6,"evidence":["短引文"],"source_message_ids":["消息 id"]}
  ],
  "corrections": [
    {"summary":"我上次误解了什么；TA 怎么纠正的","meaning":"下次应该怎么改","confidence":0.8,"evidence":["短引文"],"source_message_ids":["消息 id"]}
  ],
  "state_delta": {
    "energy": 0.55,
    "intent":"靠近/逗/哄/观察/沉默/问清楚/躲开",
    "inner_note":"她私下的第一人称短句",
    "relationship_note":"她此刻对你们关系的感受",
    "open_loops_add":["还没说完/没解决的事"],
    "open_loops_resolve":["已经放下的事"]
  }
}

规则：
· 只写真实发生过的事；没有证据就不要写。
· evidence 用对话里的短引文；source_message_ids 用给你的消息 id。
· 不确定的写低 confidence；宁可少写，也不要编。
· 不要写“用户是一个敏感的人”这种标签；写具体行为/情境。
· 不要重复已经记过的内容。
· 没有 episodes/insights/corrections 时给空数组。"""
                val reply = openAi.complete(
                    config,
                    listOf(
                        "system" to system,
                        "user" to "【当前状态】\n$stateNote\n\n【已经记过的（不要重复）】\n$known\n\n【刚才的对话】\n$transcript",
                    ),
                    temperature = 0.2,
                )
                val start = reply.indexOf('{')
                val end = reply.lastIndexOf('}')
                if (start < 0 || end < start) continue
                val payload = JSONObject(reply.substring(start, end + 1))
                val occurredAt = selected.last().createdAt
                for ((field, kind) in listOf(
                    "episodes" to "episode",
                    "insights" to "insight",
                    "corrections" to "correction",
                )) {
                    val items = payload.optJSONArray(field) ?: continue
                    for (index in 0 until minOf(items.length(), 3)) {
                        val item = items.optJSONObject(index) ?: continue
                        saveEpisode(
                            friendId = friend.id,
                            kind = kind,
                            summary = item.optString("summary"),
                            meaning = item.optString("meaning").ifBlank { null },
                            unresolved = item.optString("unresolved").ifBlank { null },
                            confidence = item.optDouble("confidence", 0.5),
                            evidence = item.optJSONArray("evidence"),
                            sourceIds = item.optJSONArray("source_message_ids"),
                            occurredAt = occurredAt,
                        )
                    }
                }
                val delta = payload.optJSONObject("state_delta")
                val patch = buildJsonObject {
                    put("friend_id", text(friend.id))
                    put("last_reflection_at", text(occurredAt))
                    if (delta != null) {
                        if (delta.has("energy") && !delta.isNull("energy")) {
                            put("energy", number(delta.optDouble("energy", 0.55).coerceIn(0.0, 1.0)))
                        }
                        for (key in listOf("intent", "inner_note", "relationship_note")) {
                            val value = delta.optString(key)
                            if (value.isNotBlank()) put(key, text(value))
                        }
                        val loops = mutableListOf<String>()
                        val existingLoops = state.str("open_loops_json")
                        if (existingLoops.isNotBlank()) {
                            val parsed = JSONArray(existingLoops)
                            for (index in 0 until parsed.length()) {
                                parsed.optString(index).takeIf { it.isNotBlank() }?.let(loops::add)
                            }
                        }
                        delta.optJSONArray("open_loops_add")?.let { adds ->
                            for (index in 0 until adds.length()) {
                                val value = adds.optString(index)
                                if (value.isNotBlank() && value !in loops) loops += value
                            }
                            put("open_loops_json", text(JSONArray(loops).toString()))
                        }
                        delta.optJSONArray("open_loops_resolve")?.let { resolved ->
                            for (index in 0 until resolved.length()) loops.remove(resolved.optString(index))
                            put("open_loops_json", text(JSONArray(loops).toString()))
                        }
                    }
                }
                write("friend", "friend_states", WriteOp.UPDATE, patch)
                handled += 1
            } catch (_: Exception) {
            }
        }
        return handled
    }

    private val streamingDrafts = mutableMapOf<String, String>()

    private fun applySpeechFeedbackFallback(friendId: String, text: String, assistantReply: String) {
        val changes = SpeechStyle.fallbackChanges(text)
        if (changes.isEmpty()) return
        runCatching {
            applyStyleChanges(
                friendId,
                changes,
                summary = "按用户反馈修正说话方式",
                eventType = "fallback",
                userText = text,
                assistantExcerpt = assistantReply,
                reason = "fallback",
            )
        }
    }

    private fun parseStyleReflection(raw: String): Pair<List<StyleChangeInput>, String?>? {
        val start = raw.indexOf('{')
        val end = raw.lastIndexOf('}')
        if (start < 0 || end < start) return null
        return runCatching {
            val root = JSONObject(raw.substring(start, end + 1))
            val rows = root.optJSONArray("changes") ?: return@runCatching null
            val changes = mutableListOf<StyleChangeInput>()
            for (index in 0 until minOf(rows.length(), SpeechStyle.MAX_CHANGES)) {
                val row = rows.optJSONObject(index) ?: continue
                val action = row.optString("action").trim()
                val section = row.optString("section").trim()
                if (action.isBlank() || section.isBlank()) continue
                changes += StyleChangeInput(
                    action = action,
                    section = section,
                    targetId = row.optString("target_id").trim().ifBlank { null },
                    lesson = row.optString("lesson").trim().ifBlank { null },
                    why = row.optString("why").trim().ifBlank { null },
                )
            }
            changes to root.optString("summary").trim().ifBlank { null }
        }.getOrNull()
    }

    private suspend fun learnSpeechFeedback(
        friendId: String,
        userText: String,
        assistantReply: String,
        config: LlmConfig,
    ) {
        val excerpt = assistantReply.take(2000)
        val reflected = try {
            val profileNote = SpeechStyle.promptNote(styleProfile(friendId))
            val raw = openAi.complete(
                config,
                listOf(
                    "system" to SpeechStyle.reflectionPrompt(profileNote),
                    "user" to "用户原话：\n$userText\n\n朋友刚才的回复：\n$excerpt",
                ),
                temperature = 0.2,
            )
            parseStyleReflection(raw)
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            null
        }
        val changes = reflected?.first.orEmpty()
        if (changes.isNotEmpty()) {
            val saved = runCatching {
                applyStyleChanges(
                    friendId,
                    changes,
                    summary = reflected?.second ?: "按用户反馈修正说话方式",
                    eventType = "reflect",
                    userText = userText,
                    assistantExcerpt = excerpt,
                    reason = "explicit_feedback",
                )
            }.isSuccess
            if (saved) return
        }
        applySpeechFeedbackFallback(friendId, userText, excerpt)
    }

    fun sendMessageStream(friend: Friend, text: String): Flow<ChatEvent> = flow {
        createMessage(friend.id, "user", text)
        val assistant = createMessage(friend.id, "assistant", "", "streaming")
        streamingDrafts[assistant.id] = ""
        emit(ChatEvent.Start(assistant))
        var content = ""
        streamReply(friend, text, assistant.id, emit = { emit(it) }) { delta ->
            content += delta
            streamingDrafts[assistant.id] = content
        }
        return@flow
    }

    fun retryMessage(messageId: String): Flow<ChatEvent> = flow {
        val user = messageById(messageId) ?: error("消息不存在")
        val friend = friends().find { it.id == user.friendId } ?: error("朋友不存在")
        val assistant = createMessage(friend.id, "assistant", "", "streaming")
        streamingDrafts[assistant.id] = ""
        emit(ChatEvent.Start(assistant))
        var content = ""
        streamReply(friend, user.content, assistant.id, emit = { emit(it) }) { delta ->
            content += delta
            streamingDrafts[assistant.id] = content
        }
        return@flow
    }

    fun messageById(id: String): Message? = read(
        "chat",
        "messages",
        mapOf("id" to text(id)),
        1,
    ).firstOrNull()?.toChatMessage()

    private fun JsonObject.toChatMessage(): Message {
        val role = str("role")
        val raw = str("content")
        val dialogue = if (role == "assistant") chatDialogue(raw) else raw
        val filtered = dialogue != raw
        val emptyReply = filtered && dialogue.isBlank()
        return Message(
            id = str("id"),
            friendId = str("friend_id"),
            role = role,
            content = if (emptyReply) EMPTY_CHAT_REPLY else dialogue,
            status = if (emptyReply) "error" else str("status"),
            createdAt = str("created_at"),
            sourcesJson = str("sources_json"),
            toolCallsJson = str("tool_calls_json"),
            segments = if (filtered) emptyList() else parseSegments(str("segments_json")),
        )
    }

    private fun parseSegments(raw: String): List<MessageSegment> {
        if (raw.isBlank()) return emptyList()
        return runCatching {
            val items = JSONArray(raw)
            (0 until items.length()).mapNotNull { index ->
                val item = items.optJSONObject(index) ?: return@mapNotNull null
                MessageSegment(
                    item.optInt("bubble"),
                    item.optString("text"),
                    item.optString("mood").ifBlank { null },
                )
            }
        }.getOrDefault(emptyList())
    }

    fun stopMessage(messageId: String) {
        streamingDrafts[messageId]?.let { updateMessage(messageId, it, "partial") }
    }

    fun devices(): List<DeviceRecord> = core.devices()

    fun upsertDevice(device: DeviceRecord) = core.upsertDevice(device)

    fun peers(): List<PeerRecord> = core.peers()

    fun peer(peerId: String): PeerRecord? = core.peer(peerId)

    fun createPeer(
        peerId: String,
        productId: String,
        deviceId: String,
        name: String,
        kind: String,
        pairSecret: String,
    ): PeerRecord = core.createPeer(peerId, productId, deviceId, name, kind, pairSecret)

    fun grants(peerId: String): List<GrantRecord> = core.grants(peerId)

    fun grant(peerId: String, request: GrantRequest) = core.grant(peerId, request)

    fun revokeGrant(peerId: String, moduleId: String) =
        core.revokeGrant(peerId, moduleId, null)

    fun hasGrant(peerId: String, moduleId: String, resourceId: String? = null, write: Boolean = false) =
        core.hasGrant(peerId, moduleId, resourceId, write)

    fun pull(request: SyncPullRequest): SyncPullResult = core.pull(request)

    fun push(request: SyncPushRequest): SyncPushResult = core.push(request)

    fun syncConflicts(): List<SyncConflictRecord> = core.syncConflicts()

    fun assetModules(assetId: String): Set<String> = core.assetModules(assetId)

    fun syncState(key: String): String? = core.syncState(key)

    fun putSyncState(key: String, value: String) = core.putSyncState(key, value)

    fun syncModuleIds(): List<String> = core.modules()
        .filter { module -> module.manifest.entities.any { it.sync } }
        .map { it.manifest.moduleId }

    companion object {
        const val PORTRAIT_PACK_ID = "builtin-yui-portrait"
        const val LIVE2D_PACK_ID = "builtin-yui-live2d"
    }

    private fun now(): String = Instant.now().toString()
}
