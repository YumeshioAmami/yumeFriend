package com.yumefriend.app

import android.database.sqlite.SQLiteDatabase
import androidx.test.platform.app.InstrumentationRegistry
import com.yume.core.GrantRequest
import com.yume.core.ReadRequest
import com.yume.core.SyncPullRequest
import com.yume.core.SyncPushRequest
import com.yume.core.WriteOp
import com.yume.core.WriteRequest
import com.yume.core.YumeCore
import com.yume.core.manifest.ManifestLoader
import com.yume.core.manifest.LoadedModule
import com.yume.core.storage.openDatabase
import fi.iki.elonen.NanoHTTPD
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.json.JSONObject
import org.json.JSONArray
import org.junit.After
import org.junit.Before
import org.junit.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AcceptanceTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private lateinit var database: File
    private lateinit var core: YumeCore
    private lateinit var repo: YumeRepository
    private lateinit var modules: List<LoadedModule>

    @Before
    fun setUp() {
        database = File(context.cacheDir, "acceptance-${UUID.randomUUID()}.db")
        modules = context.assets.list("").orEmpty().filter { it.endsWith(".json") }.map {
            ManifestLoader.load(context.assets.open(it).bufferedReader().use { reader -> reader.readText() })
        }
        core = YumeCore(modules, openDatabase(database.path), "test-android", "yumeFriend")
        repo = YumeRepository(core)
    }

    @After
    fun tearDown() {
        core.close()
        SQLiteDatabase.deleteDatabase(database)
    }

    private fun write(module: String, entity: String, vararg values: Pair<String, Any>) =
        core.write(WriteRequest(module, entity, WriteOp.CREATE, buildJsonObject {
            values.forEach { (key, value) ->
                when (value) {
                    is Int -> put(key, value)
                    else -> put(key, value.toString())
                }
            }
        }))

    @Test
    fun receivesProactiveShareAndReadingEvidenceThroughSync() {
        val sourceFile = File(context.cacheDir, "life-source-${UUID.randomUUID()}.db")
        val source = YumeCore(modules, openDatabase(sourceFile.path), "desktop-owner", "yumeFriend")
        try {
            fun create(module: String, entity: String, data: kotlinx.serialization.json.JsonObject) =
                source.write(WriteRequest(module, entity, WriteOp.CREATE, data))
            create("life", "life_projects", buildJsonObject {
                put("id", "project"); put("friend_id", "f"); put("topic", "读到的好奇")
                put("content_depth", "full_text"); put("last_thought", "想继续看")
            })
            val evidence = """[{"tool":"read_webpage","url":"https://example.org/article","content_depth":"full_text","content_chars":100}]"""
            create("life", "life_activities", buildJsonObject {
                put("id", "activity"); put("friend_id", "f"); put("project_id", "project")
                put("kind", "web_read"); put("status", "completed"); put("started_at", "2026-12-05T00:00:00Z")
                put("summary", "真实正文观察"); put("tool_calls_json", evidence)
            })
            create("chat", "messages", buildJsonObject {
                put("id", "share"); put("friend_id", "f"); put("role", "assistant")
                put("kind", "chat"); put("content", "刚读到一个解释<<<MSG>>>想起我们聊过的事")
                put("status", "completed"); put("proactive", 1); put("tool_calls_json", evidence)
            })
            val pulled = source.pull(SyncPullRequest("test-android", moduleIds = listOf("chat", "life")))
            val payload = SyncPushRequest("desktop-owner", changes = pulled.changes, tombstones = pulled.tombstones)
            core.push(payload)
            core.push(payload)
            val received = repo.messages("f")
            assertEquals(1, received.size)
            assertEquals("share", received.single().id)
            assertEquals("刚读到一个解释<<<MSG>>>想起我们聊过的事", received.single().content)
            assertEquals(evidence, received.single().toolCallsJson)
            assertEquals(1, core.read(ReadRequest("life", "life_projects")).items.size)
            assertEquals(1, core.read(ReadRequest("life", "life_activities")).items.size)
            repo.markRead("f")
            assertTrue(core.read(ReadRequest("chat", "messages")).items.single()["read_at"] != kotlinx.serialization.json.JsonNull)
        } finally {
            source.close()
            SQLiteDatabase.deleteDatabase(sourceFile)
        }
    }

    @Test
    fun memoriesAndEpisodesSyncButEmbeddingsStayLocal() {
        val sourceFile = File(context.cacheDir, "memory-source-${UUID.randomUUID()}.db")
        val source = YumeCore(modules, openDatabase(sourceFile.path), "desktop-owner", "yumeFriend")
        try {
            source.write(WriteRequest("memory", "memories", WriteOp.CREATE, buildJsonObject {
                put("id", "memory-sync")
                put("friend_id", "f")
                put("tag", "normal")
                put("layer", "permanent")
                put("content", "用户不吃香菜")
                put("importance", 0.8)
                put("created_at", "2026-12-24T00:00:00Z")
                put("refreshed_at", "2026-12-24T00:00:00Z")
            }))
            source.write(WriteRequest("memory", "friend_episodes", WriteOp.CREATE, buildJsonObject {
                put("id", "episode-sync")
                put("friend_id", "f")
                put("kind", "episode")
                put("summary", "他完成了拖延很久的事")
                put("importance", 0.6)
                put("confidence", 0.8)
                put("evidence_json", "[]")
                put("source_message_ids_json", "[]")
                put("occurred_at", "2026-12-24T00:00:00Z")
                put("created_at", "2026-12-24T00:00:00Z")
            }))
            source.write(WriteRequest("memory", "embeddings", WriteOp.CREATE, buildJsonObject {
                put("owner_type", "memory")
                put("owner_id", "memory-sync")
                put("friend_id", "f")
                put("model", "bge-small-zh-v1.5-int8")
                put("dim", 2)
                put("content_hash", "hash")
                put("vector", "AAAAAAAAAAA=")
            }))
            val pulled = source.pull(SyncPullRequest("test-android", moduleIds = listOf("memory")))
            core.push(SyncPushRequest("desktop-owner", changes = pulled.changes, tombstones = pulled.tombstones))
            val memory = repo.memories("f").single()
            assertEquals("permanent", memory.layer)
            assertEquals("normal", memory.tag)
            assertEquals("2026-12-24T00:00:00Z", memory.refreshedAt)
            val episodeRows = core.read(
                ReadRequest("memory", "friend_episodes", mapOf("friend_id" to JsonPrimitive("f"))),
            ).items
            assertEquals("episode-sync", episodeRows.single()["id"]?.jsonPrimitive?.content)
            assertTrue(core.read(ReadRequest("memory", "embeddings")).items.isEmpty())
            source.write(WriteRequest("memory", "memories", WriteOp.DELETE, buildJsonObject {
                put("id", "memory-sync")
            }))
            val deletion = source.pull(SyncPullRequest("test-android", moduleIds = listOf("memory")))
            core.push(SyncPushRequest("desktop-owner", changes = deletion.changes, tombstones = deletion.tombstones))
            assertTrue(repo.memories("f").isEmpty())
        } finally {
            source.close()
            SQLiteDatabase.deleteDatabase(sourceFile)
        }
    }

    @Test
    fun migratesLegacyEventsWithoutLosingHistoryAndSyncsTheirDeletion() {
        core.close()
        SQLiteDatabase.deleteDatabase(database)
        val oldMemoryColumns = mapOf(
            "id" to "TEXT", "friend_id" to "TEXT", "kind" to "TEXT", "layer" to "TEXT",
            "content" to "TEXT", "context" to "TEXT", "importance" to "REAL",
            "confidence" to "REAL", "occurred_at" to "TEXT",
            "source_message_ids_json" to "TEXT", "expires_at" to "TEXT",
            "last_recalled_at" to "TEXT", "created_at" to "TEXT", "updated_at" to "TEXT",
            "deleted_at" to "TEXT", "origin_device_id" to "TEXT", "origin_product_id" to "TEXT",
        )
        val legacy = modules.map { loaded ->
            if (loaded.manifest.moduleId !in setOf("memory", "schedule")) loaded else loaded.copy(
                manifest = loaded.manifest.copy(
                    entities = loaded.manifest.entities
                        .filterNot {
                            loaded.manifest.moduleId == "memory" &&
                                it.name in setOf("friend_episodes", "embeddings")
                        }
                        .map {
                            when {
                                loaded.manifest.moduleId == "memory" && it.name == "memories" ->
                                    it.copy(columns = oldMemoryColumns)
                                it.name.endsWith("_events") -> it.copy(columns = it.columns - "deleted_at")
                                else -> it
                            }
                        },
                    migrations = loaded.manifest.migrations.filter { it.version == 1 },
                ),
            )
        }
        core = YumeCore(legacy, openDatabase(database.path), "test-android", "yumeFriend")
        for (module in listOf("memory", "schedule")) {
            write(module, "${module}_events", "id" to module, "friend_id" to "f", "actor" to "user", "action" to "create")
        }
        core.close()
        core = YumeCore(modules, openDatabase(database.path), "test-android", "yumeFriend")
        for (module in listOf("memory", "schedule")) {
            val entity = "${module}_events"
            assertEquals(1, core.read(ReadRequest(module, entity)).items.size)
            if (module == "memory") {
                core.write(WriteRequest("memory", "memories", WriteOp.CREATE, buildJsonObject {
                    put("id", "memory-record")
                    put("friend_id", "f")
                    put("tag", "normal")
                    put("layer", "long_term")
                    put("content", "kept history")
                    put("refreshed_at", "2026-12-01T00:00:00Z")
                }))
                core.write(WriteRequest("memory", "memories", WriteOp.DELETE, buildJsonObject { put("id", "memory-record") }))
                assertEquals(1, core.read(ReadRequest(module, entity)).items.size)
            }
            core.write(WriteRequest(module, entity, WriteOp.DELETE, buildJsonObject { put("id", module) }))
            assertTrue(core.read(ReadRequest(module, entity)).items.isEmpty())
        }
        val deletedEntities = core.pull(SyncPullRequest("other")).tombstones.map { it.entityType }.toSet()
        assertTrue(deletedEntities.containsAll(setOf("memories", "memory_events", "schedule_events")))
    }

    @Test
    fun memorySelectionAndRecallFollowLayersAndFreshness() {
        repeat(525) { index ->
            write("memory", "memories", "friend_id" to "f", "tag" to "normal",
                "layer" to "pinned", "content" to "pinned-$index", "refreshed_at" to "2026-12-01T00:00:00Z")
        }
        write("memory", "memories", "friend_id" to "f", "tag" to "normal",
            "layer" to "short_term", "content" to "needle expired", "expires_at" to "2000-01-01T00:00:00Z",
            "refreshed_at" to "2026-12-01T00:00:00Z")
        write("memory", "memories", "friend_id" to "f", "tag" to "normal",
            "layer" to "short_term", "content" to "needle fresh", "expires_at" to "2099-01-01T00:00:00Z",
            "refreshed_at" to "2026-12-01T00:00:00Z")
        write("memory", "memories", "friend_id" to "other", "tag" to "normal",
            "layer" to "pinned", "content" to "other friend", "refreshed_at" to "2026-12-01T00:00:00Z")
        val alive = repo.memories("f")
        assertFalse(alive.any { it.content == "needle expired" || it.friendId == "other" })
        val selected = MemoryEngine.selectMemories(alive, focusText = "needle")
        assertEquals(200, selected.count { it.layer == "pinned" })
        assertFalse(selected.any { it.layer == "short_term" })
        val recalled = repo.recallMemories("f", "needle")
        assertEquals(10, recalled.size)
        assertTrue(recalled.any { it.content == "needle fresh" })
        assertFalse(recalled.any { it.content == "needle expired" || it.friendId == "other" })
    }

    @Test
    fun memoriesDedupWithinLayerAndWriteSystemEvent() = runBlocking {
        val friend = repo.createFriend("记忆去重", "", "")
        val first = repo.addMemory(friend.id, "用户叫小明", "permanent", 0.5)
        val merged = repo.addMemory(friend.id, "用户叫 小明。", "permanent", 0.8)
        assertEquals(first.id, merged.id)
        assertEquals("用户叫 小明。", merged.content)
        assertEquals(0.8, merged.importance, 0.001)
        val otherLayer = repo.addMemory(friend.id, "用户叫 小明。", "long_term", 0.5)
        assertTrue(otherLayer.id != first.id)
        assertTrue(repo.memoryEvents(friend.id).any {
            it.actor == "system" && it.action == "update" && it.afterJson?.contains("dedup_merge") == true
        })
    }

    @Test
    fun localEmbeddingBackfillsAndRecallsSemantically() = runBlocking {
        val app = context.applicationContext as YumeApp
        assertTrue(app.ensureEmbeddingAssets())
        assertTrue(EmbeddingBridge.isReady())
        assertEquals(512, EmbeddingBridge.embed("测试本地向量").size)
        val friend = repo.createFriend("向量回忆", "", "")
        val target = repo.addMemory(friend.id, "用户最近在准备408考研资料", "long_term", 0.1)
        repeat(8) { index ->
            repo.addMemory(friend.id, "无关的长期记忆 $index", "long_term", 0.9)
        }
        assertTrue(repo.runEmbeddingBackfill(20) >= 1)
        val hits = repo.vectorRecall(friend.id, "上次那个买资料的事")
        assertTrue(hits.any { it.id == target.id })
        repo.deleteMemory(target)
        val rows = core.read(
            ReadRequest("memory", "embeddings", mapOf("friend_id" to JsonPrimitive(friend.id))),
        ).items
        assertTrue(rows.none { it["owner_id"]?.jsonPrimitive?.content == target.id })
    }

    @Test
    fun localEmbeddingBackfillRestoresSoftDeletedVector() = runBlocking {
        val app = context.applicationContext as YumeApp
        assertTrue(app.ensureEmbeddingAssets())
        val friend = repo.createFriend("向量补录回归", "", "")
        val memory = repo.addMemory(friend.id, "用户在学摄影", "long_term", 0.5)
        val request = ReadRequest("memory", "embeddings", mapOf("owner_id" to JsonPrimitive(memory.id)))
        assertEquals(1, repo.runEmbeddingBackfill())
        val original = core.read(request).items.single()
        core.write(WriteRequest("memory", "embeddings", WriteOp.DELETE, buildJsonObject {
            put("owner_type", original.getValue("owner_type"))
            put("owner_id", original.getValue("owner_id"))
            put("model", original.getValue("model"))
        }))
        assertTrue(core.read(request).items.isEmpty())
        assertEquals(1, repo.runEmbeddingBackfill())
        assertEquals(original, core.read(request).items.single())
        assertEquals(0, repo.runEmbeddingBackfill())
    }

    @Test
    fun personalityTemperatureSamplesAndSpeechStyleWorkTogether() = runBlocking {
        val friend = repo.createFriend(
            "说话方式验收",
            "嘴硬心软，说话短",
            "不用客服腔",
        )
        repo.updateFriend(
            friend,
            friend.name,
            friend.personality,
            friend.customInstructions,
            0.9,
            "短发，常穿深色外套。",
        )
        val saved = repo.friends().single { it.id == friend.id }
        assertEquals(0.9, saved.temperature)
        assertEquals("短发，常穿深色外套。", saved.avatarDescription)

        repo.addExpressionSample(friend.id, "今天也辛苦了，先把饭吃了再说。")
        assertEquals(1, repo.expressionSamples(friend.id).size)
        repo.deleteExpressionSample(repo.expressionSamples(friend.id).single().id)
        assertTrue(repo.expressionSamples(friend.id).isEmpty())

        val first = repo.applyStyleChanges(
            friend.id,
            listOf(
                StyleChangeInput("add", "length", lesson = "日常回复短一点，不要写小作文"),
                StyleChangeInput("add", "tone", lesson = "语气自然，像朋友聊天"),
            ),
            summary = "手动编辑",
        )
        assertEquals(1, first.version)
        val second = repo.applyStyleChanges(
            friend.id,
            listOf(
                StyleChangeInput(
                    "add",
                    "length",
                    lesson = "日常回复短一点，不要写小作文。",
                ),
            ),
            summary = "补充反馈",
        )
        assertEquals(1, second.lines("length").size)
        assertEquals(2, second.lines("length").single().hits)
        val latestEvent = repo.styleEvents(friend.id).first()
        assertTrue(latestEvent.changesJson.contains("reinforced"))
        val rolled = repo.rollbackStyle(friend.id, latestEvent.id)
        assertEquals(1, rolled.lines("length").single().hits)
        val fallback = SpeechStyle.fallbackChanges("你说话太像AI了，也太长")
        assertTrue(fallback.isNotEmpty())
        repo.applyStyleChanges(
            friend.id,
            fallback,
            "按用户反馈修正说话方式",
            "fallback",
            "你说话太像AI了，也太长",
            null,
            "fallback",
        )
        assertTrue(repo.styleEvents(friend.id).any { it.eventType == "fallback" })
        val reset = repo.resetStyle(friend.id)
        assertTrue(SpeechStyle.SECTIONS.all { reset.lines(it).isEmpty() })
        assertTrue(SpeechStyle.SPEECH_STYLE_BLOCK.contains("永远优先于这一节"))
        assertTrue(SpeechStyle.SPEECH_STYLE_BLOCK.contains("对话不是问答反射"))
    }

    @Test
    fun chatInjectsAvatarAndLearnsExplicitSpeechFeedbackThroughBackend() = runBlocking {
        val friend = repo.createFriend(
            "LASTNAME_SENTINEL",
            "PERSONA_SENTINEL",
            "HABITS_SENTINEL",
        )
        repo.updateFriend(
            friend,
            friend.name,
            friend.personality,
            friend.customInstructions,
            0.8,
            "AVATAR_SENTINEL",
        )
        val saved = repo.friends().single { it.id == friend.id }
        assertEquals("AVATAR_SENTINEL", saved.avatarDescription)
        repo.addExpressionSample(friend.id, "SAMPLE_SENTINEL")
        repo.addMemory(friend.id, "MEMORY_SENTINEL", "permanent", 0.8)
        repo.applyStyleChanges(
            friend.id,
            listOf(StyleChangeInput("add", "tone", lesson = "STYLE_SENTINEL")),
            summary = "初始化",
        )
        val capturedPrompt = AtomicReference("")
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                val files = HashMap<String, String>()
                session.parseBody(files)
                val body = JSONObject(files.getValue("postData"))
                if (body.optBoolean("stream")) {
                    capturedPrompt.set(
                        body.getJSONArray("messages").getJSONObject(0).getString("content"),
                    )
                    return newFixedLengthResponse(
                        Response.Status.OK,
                        "text/event-stream",
                        "data: {\"choices\":[{\"delta\":{\"content\":\"OK shorter next time.\"}}]}\n\ndata: [DONE]\n\n",
                    )
                }
                val system = body.getJSONArray("messages").getJSONObject(0).getString("content")
                val content = if (system.contains("\"changes\"")) {
                    """{"changes":[{"action":"add","section":"length","lesson":"LENGTH_LESSON"},{"action":"add","section":"tone","lesson":"TONE_LESSON"}],"summary":"feedback"}"""
                } else {
                    "[]"
                }
                return newFixedLengthResponse(
                    """{"choices":[{"message":{"content":${JSONObject.quote(content)}}}]}""",
                )
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            val events = repo.sendMessageStream(saved, "你刚才太长了，像写作文，短一点").toList()
            assertTrue(events.last() is ChatEvent.End)
            val prompt = capturedPrompt.get()
            val markers = listOf(
                "PERSONA_SENTINEL",
                "HABITS_SENTINEL",
                "AVATAR_SENTINEL",
                "SAMPLE_SENTINEL",
                "STYLE_SENTINEL",
                "MEMORY_SENTINEL",
            )
            val order = markers.map { prompt.indexOf(it) }
            assertTrue(order.all { it >= 0 }, "missing=${markers.filter { it !in prompt }} prompt=${prompt.take(160)}")
            assertEquals(order.sorted(), order)
            assertTrue(prompt.lastIndexOf("LASTNAME_SENTINEL") > prompt.indexOf("MEMORY_SENTINEL"))
            val profile = repo.styleProfile(friend.id)
            assertEquals("LENGTH_LESSON", profile.lines("length").single().text)
            assertTrue(profile.lines("tone").any { it.text == "TONE_LESSON" })
            val event = repo.styleEvents(friend.id).first { it.eventType == "reflect" }
            assertEquals("你刚才太长了，像写作文，短一点", event.userText)
            assertEquals("OK shorter next time.", event.assistantExcerpt)
            assertEquals("explicit_feedback", event.reason)
        } finally {
            server.stop()
        }
    }

    @Test
    fun personaPolishUsesModelWithoutSavingDraft() = runBlocking {
        val friend = repo.createFriend("NAME_SENTINEL", "ORIGINAL_PERSONA", "")
        val seenUser = AtomicReference("")
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                val files = HashMap<String, String>()
                session.parseBody(files)
                val body = JSONObject(files.getValue("postData"))
                val messages = body.getJSONArray("messages")
                seenUser.set(messages.getJSONObject(1).getString("content"))
                return newFixedLengthResponse(
                    """{"choices":[{"message":{"content":"POLISHED_PERSONA"}}]}""",
                )
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            val polished = repo.polishPersona("NAME_SENTINEL", "DRAFT_SENTINEL")
            assertEquals("POLISHED_PERSONA", polished)
            assertTrue(seenUser.get().contains("NAME_SENTINEL"))
            assertTrue(seenUser.get().contains("DRAFT_SENTINEL"))
            listOf(
                "# 身份背景",
                "# 性格",
                "# 说话习惯",
                "# 你对对方的态度",
                "# 示例对话",
            ).forEach { assertTrue(PersonaPolish.SYSTEM_PROMPT.contains(it)) }
            assertTrue(PersonaPolish.SYSTEM_PROMPT.contains("500～1500"))
            assertEquals(
                "ORIGINAL_PERSONA",
                repo.friends().single { it.id == friend.id }.personality,
            )
        } finally {
            server.stop()
        }
    }

    @Test
    fun memoryCatchupUsesWatermarkAndWritesThroughMemoryRules() = runBlocking {
        val friend = repo.createFriend("记忆补漏", "", "")
        var calls = 0
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                calls += 1
                val files = HashMap<String, String>()
                session.parseBody(files)
                JSONObject(files.getValue("postData"))
                return newFixedLengthResponse(
                    """{"choices":[{"message":{"content":"[{\"content\":\"learned rust\",\"layer\":\"long_term\",\"importance\":0.7}]"}}]}""",
                )
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            write("chat", "messages", "id" to "catchup-u", "friend_id" to friend.id,
                "role" to "user", "kind" to "chat", "content" to "I am learning rust",
                "proactive" to 0, "status" to "completed", "created_at" to "2026-12-24T11:50:00Z")
            write("chat", "messages", "id" to "catchup-a", "friend_id" to friend.id,
                "role" to "assistant", "kind" to "chat", "content" to "remembered",
                "proactive" to 0, "status" to "completed", "created_at" to "2026-12-24T11:51:00Z")
            val handled = repo.runMemoryCatchup(
                idleSeconds = 300,
                now = Instant.parse("2026-12-24T12:00:00Z"),
            )
            assertEquals(1, handled)
            assertEquals(1, calls)
            assertTrue(repo.memories(friend.id).any { it.content == "learned rust" && it.layer == "long_term" })
            val state = core.read(ReadRequest("friend", "friend_states", mapOf("friend_id" to JsonPrimitive(friend.id)))).items.single()
            assertEquals("2026-12-24T11:51:00Z", state["last_catchup_at"]?.jsonPrimitive?.content)
            val again = repo.runMemoryCatchup(
                idleSeconds = 300,
                now = Instant.parse("2026-12-24T12:00:00Z"),
            )
            assertEquals(0, again)
        } finally {
            server.stop()
        }
    }

    @Test
    fun memoryReflectionWritesEpisodesUpdatesStateAndInjectsNotes() = runBlocking {
        val friend = repo.createFriend("记忆反思", "", "")
        var capturedPrompt = ""
        val reflectionContent = """{"episodes":[{"summary":"he finished the task","meaning":"needs acknowledgement","tone":"relief","unresolved":"","importance":0.7,"confidence":0.8,"evidence":["done"],"source_message_ids":["r0"]}],"insights":[{"summary":"listen first","meaning":"ack before advice","confidence":0.7,"evidence":["misunderstood"],"source_message_ids":["r2"]}],"corrections":[{"summary":"misread relief as advice request","meaning":"confirm feelings first","confidence":0.9,"evidence":["misunderstood"],"source_message_ids":["r2"]}],"state_delta":{"energy":0.65,"intent":"close","inner_note":"listen first","relationship_note":"closer","open_loops_add":["ask how he feels"],"open_loops_resolve":[]}}"""
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                val files = HashMap<String, String>()
                session.parseBody(files)
                val body = JSONObject(files.getValue("postData"))
                if (body.optBoolean("stream")) {
                    capturedPrompt = body.getJSONArray("messages").getJSONObject(0).getString("content")
                    return newFixedLengthResponse(
                        Response.Status.OK,
                        "text/event-stream",
                        "data: {\"choices\":[{\"delta\":{\"content\":\"hello\"}}]}\n\ndata: [DONE]\n\n",
                    )
                }
                val response = JSONObject().put(
                    "choices",
                    JSONArray().put(
                        JSONObject().put(
                            "message",
                            JSONObject().put("content", reflectionContent),
                        ),
                    ),
                ).toString()
                return newFixedLengthResponse(response)
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            val texts = listOf(
                Triple("r0", "user", "I finally finished the task"),
                Triple("r1", "assistant", "you sound relieved"),
                Triple("r2", "user", "you misunderstood me earlier"),
                Triple("r3", "assistant", "sorry I got it wrong"),
            )
            texts.forEachIndexed { index, (id, role, content) ->
                write("chat", "messages", "id" to id, "friend_id" to friend.id,
                    "role" to role, "kind" to "chat", "content" to content,
                    "proactive" to 0, "status" to "completed",
                    "created_at" to "2026-12-24T11:4${index}:00Z")
            }
            val handled = repo.runMemoryReflection(
                idleSeconds = 300,
                now = Instant.parse("2026-12-24T12:00:00Z"),
            )
            assertEquals(1, handled)
            val stored = core.read(
                ReadRequest("memory", "friend_episodes", mapOf("friend_id" to JsonPrimitive(friend.id))),
            ).items
            assertEquals(setOf("episode", "insight", "correction"), stored.map { it["kind"]?.jsonPrimitive?.content }.toSet())
            val state = core.read(
                ReadRequest("friend", "friend_states", mapOf("friend_id" to JsonPrimitive(friend.id))),
            ).items.single()
            assertEquals("2026-12-24T11:43:00Z", state["last_reflection_at"]?.jsonPrimitive?.content)
            assertEquals(0.65, state["energy"]?.jsonPrimitive?.double)
            assertEquals(0, repo.runMemoryReflection(
                idleSeconds = 300,
                now = Instant.parse("2026-12-24T12:00:00Z"),
            ))
            assertTrue(repo.sendMessageStream(friend, "hello").toList().last() is ChatEvent.End)
            assertTrue(capturedPrompt.contains("he finished the task"))
            assertTrue(capturedPrompt.contains("listen first"))
            assertTrue(capturedPrompt.contains("misread relief as advice request"))
        } finally {
            server.stop()
        }
    }

    @Test
    fun chatsWithKnowledgeBeyondTwoThousandChunksAndRespectsSwitch() = runBlocking {
        val friend = repo.createFriend("test", "personality", "instructions")
        SQLiteDatabase.openDatabase(database.path, null, SQLiteDatabase.OPEN_READWRITE).use { db ->
            db.beginTransaction()
            try {
                repeat(2025) { index ->
                    db.execSQL("INSERT INTO document_chunks (document_id,friend_id,seq,text,created_at) VALUES ('d',?,?,?,?)",
                        arrayOf<Any>(friend.id, index, if (index == 2024) "needle knowledge" else "irrelevant", index.toString()))
                }
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
        }
        var prompt = ""
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                val files = HashMap<String, String>()
                session.parseBody(files)
                val body = JSONObject(files.getValue("postData"))
                if (!body.optBoolean("stream")) {
                    return newFixedLengthResponse("""{"choices":[{"message":{"content":"[]"}}]}""")
                }
                prompt = body.getJSONArray("messages").getJSONObject(0).getString("content")
                return newFixedLengthResponse(Response.Status.OK, "text/event-stream",
                    "data: {\"choices\":[{\"delta\":{\"content\":null}}]}\n\n" +
                        "data: {\"choices\":[{\"delta\":{\"content\":\"hello\"}}]}\n\ndata: [DONE]\n\n")
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            val completed = repo.sendMessageStream(friend, "needle").toList().last()
            assertTrue(completed is ChatEvent.End)
            assertEquals("hello", (completed as ChatEvent.End).message.content)
            assertTrue(prompt.contains("needle knowledge"))
            assertFalse(prompt.contains("irrelevant"))
            repo.setFeature("feature_knowledge_enabled", false)
            assertTrue(repo.sendMessageStream(friend, "needle").toList().last() is ChatEvent.End)
            assertFalse(prompt.contains("needle knowledge"))
        } finally { server.stop() }
    }

    @Test
    fun chatFiltersModelArtifactsAndAllowsRetry() = runBlocking {
        val friend = repo.createFriend("汐音", "", "")
        val oldReply = repo.createMessage(friend.id, "assistant", "nullnull\n<tool_call>\n<function=get_time>\n</function>\n</tool_call>")
        val capturedRequest = AtomicReference<JSONObject>()
        val toolOnlyAttempts = AtomicInteger()
        val server = object : NanoHTTPD(0) {
            override fun serve(session: IHTTPSession): Response {
                val files = HashMap<String, String>()
                session.parseBody(files)
                val request = JSONObject(files.getValue("postData"))
                capturedRequest.set(request)
                val input = request.getJSONArray("messages").let {
                    it.getJSONObject(it.length() - 1).getString("content")
                }
                val chunks = if (input == "只有工具" && toolOnlyAttempts.getAndIncrement() == 0) {
                    listOf("<tool_call>\n<function=get_time>")
                } else {
                    listOf(
                        "nu", "llnull\n<to", "ol_call>\n<function=get_time>\n</function>\n</tool",
                        "_call>", "<tool>{}</tool>", "null", "null值是 ", "null", "，但现在有正文。",
                    )
                }
                val stream = "data: {\"choices\":[{\"delta\":{\"content\":null}}]}\n\n" +
                    chunks.joinToString("") {
                        "data: {\"choices\":[{\"delta\":{\"content\":${JSONObject.quote(it)}}}]}\n\n"
                    } + "data: [DONE]\n\n"
                return newFixedLengthResponse(Response.Status.OK, "text/event-stream", stream)
            }
        }
        server.start()
        try {
            repo.putSetting("llm_base_url", "\"http://127.0.0.1:${server.listeningPort}/v1\"")
            repo.putSetting("llm_api_key", "\"test\"")
            repo.putSetting("llm_model", "\"test\"")
            repo.setFeature("feature_memory_enabled", false)
            val old = repo.messages(friend.id).single()
            assertEquals(oldReply.id, old.id)
            assertEquals("error", old.status)
            assertFalse(old.content.contains("get_time"))

            val deltas = mutableListOf<String>()
            val config = LlmConfig("http://127.0.0.1:${server.listeningPort}/v1", "test", "test")
            val stream = OpenAiClient().streamChat(config, listOf("user" to "现在几点"), onDelta = deltas::add)
            assertEquals("值是 null，但现在有正文。", stream)
            assertEquals(listOf("值是 ", "null", "，但现在有正文。"), deltas)

            val reply = repo.sendMessageStream(friend, "现在几点").toList().last() as ChatEvent.End
            assertEquals("值是 null，但现在有正文。", reply.message.content)
            assertEquals(reply.message.content, repo.messageById(reply.message.id)?.content)
            val request = capturedRequest.get().getJSONArray("messages")
            val system = request.getJSONObject(0).getString("content")
            assertTrue(
                Regex("""当前时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}（周[一二三四五六日]）""").containsMatchIn(system),
                "请求缺少本地时间块",
            )
            assertFalse(request.toString().contains("get_time"))
            assertEquals(2, request.length())

            val failure = repo.sendMessageStream(friend, "只有工具").toList().last() as ChatEvent.Error
            assertEquals("error", failure.message.status)
            assertFalse(failure.message.content.contains("<tool_call>"))
            val user = repo.messages(friend.id).last { it.role == "user" }
            val retried = repo.retryMessage(user.id).toList().last() as ChatEvent.End
            assertEquals("值是 null，但现在有正文。", retried.message.content)
            assertEquals("error", repo.messageById(failure.message.id)?.status)
        } finally {
            server.stop()
        }
    }

    @Test
    fun friendListPreviewsLatestMessageWithContent() = runBlocking {
        val friend = repo.createFriend("chat", "人设", "")
        val emptyFriend = repo.createFriend("empty", "人设", "")
        for ((id, role, content) in listOf(
            Triple("a", "user", "用户消息"),
            Triple("b", "assistant", "最新<<<MSG>>>回复\n 第二句"),
            Triple("c", "assistant", ""),
            Triple("d", "system", "系统消息"),
        )) {
            write("chat", "messages", "id" to id, "friend_id" to friend.id, "role" to role,
                "kind" to "chat", "content" to content, "created_at" to "2026-12-06T00:00:00Z")
        }
        val previews = repo.friends().associate { it.id to it.lastMessagePreview }
        assertEquals("最新 回复 第二句", previews[friend.id])
        assertEquals("", previews[emptyFriend.id])
    }

    @Test
    fun deletingDocumentRemovesItsChunksFromSearch() = runBlocking {
        val friend = repo.createFriend("chat", "", "")
        repo.importDocument(friend.id, "delete.txt", "txt", "needle ".repeat(140))
        repo.importDocument(friend.id, "keep.txt", "txt", "needle")
        val documents = repo.documents(friend.id).associateBy { it.name }
        val deleted = documents.getValue("delete.txt").id
        val kept = documents.getValue("keep.txt").id
        assertEquals(2, repo.searchDocuments(friend.id, "needle").count { it.documentId == deleted })
        repo.deleteDocument(deleted)
        assertEquals(listOf(kept), repo.documents(friend.id).map { it.id })
        assertEquals(listOf(kept), repo.searchDocuments(friend.id, "needle").map { it.documentId })
        val deletedChunks = core.pull(SyncPullRequest("other")).tombstones
            .filter { it.entityType == "document_chunks" }
            .map { it.entityId }
            .toSet()
        assertEquals(2, deletedChunks.size)
    }

    @Test
    fun readsNewestMessagesBeyondTenThousandAndPagesWithoutOverlap() {
        SQLiteDatabase.openDatabase(database.path, null, SQLiteDatabase.OPEN_READWRITE).use { db ->
            db.beginTransaction()
            try {
                repeat(10025) { index ->
                    val id = "m%05d".format(index)
                    db.execSQL("INSERT INTO messages (id,friend_id,role,kind,content,proactive,status,created_at,updated_at,origin_device_id,origin_product_id) VALUES (?,'f','user','chat','hello',0,'completed',?,?,'a','yumeFriend')", arrayOf(id, id, id))
                }
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
        }
        val latest = repo.messagePage("f", null)
        assertEquals("m10024", latest.items.last().id)
        val earlier = repo.messagePage("f", latest.nextCursor)
        assertEquals("m09824", earlier.items.last().id)
        assertTrue(latest.items.map { it.id }.toSet().intersect(earlier.items.map { it.id }.toSet()).isEmpty())
    }

    @Test
    fun deletesAllFriendRecordsAndKeepsUnrelatedFriend() = runBlocking {
        val friend = repo.createFriend("delete", "", "")
        val kept = repo.createFriend("keep", "", "")
        for (current in listOf(friend, kept)) {
            val message = repo.createMessage(current.id, "user", "hello")
            write("chat", "message_assets", "message_id" to message.id, "asset_id" to "asset", "role" to "image", "position" to 0)
            repo.addMemory(current.id, "memory")
            val schedule = repo.createSchedule(current.id, "test", "2099-01-01", "10:00")
            repo.settleSchedule(schedule, "done")
            repo.importDocument(current.id, "test.md", "md", "knowledge")
            write("expression", "style_profiles", "friend_id" to current.id, "profile_json" to "{}")
            write("expression", "style_events", "id" to "style-${current.id}", "friend_id" to current.id,
                "event_type" to "update", "summary" to "update")
            write("expression", "expression_samples", "friend_id" to current.id, "text" to "sample")
            write("life", "friend_life", "friend_id" to current.id)
            write("life", "life_projects", "friend_id" to current.id, "topic" to "topic")
            write("life", "life_activities", "friend_id" to current.id, "kind" to "web_read", "started_at" to "now")
            write("thought", "thoughts", "friend_id" to current.id, "content" to "thought")
        }
        repo.deleteFriend(friend)
        val owned = mapOf(
            "friend" to listOf("friend_states"),
            "chat" to listOf("messages"),
            "memory" to listOf("memories", "memory_events"),
            "schedule" to listOf("schedules", "schedule_events"),
            "thought" to listOf("thoughts"),
            "expression" to listOf("style_profiles", "style_events", "expression_samples"),
            "document" to listOf("documents", "document_chunks"),
            "life" to listOf("friend_life", "life_projects", "life_activities"),
        )
        for ((module, entities) in owned) for (entity in entities) {
            assertTrue(core.read(ReadRequest(module, entity, mapOf("friend_id" to JsonPrimitive(friend.id)))).items.isEmpty(), entity)
            assertTrue(core.read(ReadRequest(module, entity, mapOf("friend_id" to JsonPrimitive(kept.id)))).items.isNotEmpty(), entity)
        }
        assertEquals(1, core.read(ReadRequest("chat", "message_assets")).items.size)
    }

    @Test
    fun peerPullDoesNotReturnUnauthorizedModules() {
        AndroidSyncRuntime.stop()
        AndroidSyncRuntime.start(context, repo, "test-android")
        try {
            repo.createPeer("p", "yumeFriend", "other", "test", "unknown", "secret")
            repo.grant("p", GrantRequest("memory", null, "read"))
            write("memory", "memories", "friend_id" to "f", "tag" to "normal", "layer" to "long_term",
                "content" to "allowed", "refreshed_at" to "2026-12-01T00:00:00Z")
            write("chat", "messages", "friend_id" to "f", "role" to "user", "kind" to "chat", "content" to "private", "proactive" to 0, "status" to "completed")
            for ((requested, expected) in listOf("[\"chat\"]" to 0, "[\"memory\",\"chat\"]" to 1, "[]" to 1)) {
                val connection = URL("http://127.0.0.1:${AndroidSyncRuntime.PORT}/peer/v1/pull").openConnection() as HttpURLConnection
                connection.requestMethod = "POST"
                connection.setRequestProperty("X-YF-Peer-Token", "secret")
                connection.setRequestProperty("Content-Type", "application/json")
                connection.doOutput = true
                connection.outputStream.use { it.write("""{"device_id":"other","module_ids":$requested}""".toByteArray()) }
                assertEquals(200, connection.responseCode)
                val body = JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
                assertEquals(expected, body.getJSONArray("changes").length())
                assertEquals(0, body.getJSONArray("tombstones").length())
                connection.disconnect()
            }
        } finally {
            AndroidSyncRuntime.stop()
            val app = context.applicationContext as YumeApp
            val deviceId = context.getSharedPreferences("yumeFriend", 0).getString("device_id", "")!!
            AndroidSyncRuntime.start(context, app.repository, deviceId)
        }
    }
}
