package com.yumefriend.app

import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.FileProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

data class UpdateInfo(
    val versionCode: Long,
    val versionName: String,
    val downloadUrl: String,
    val notes: String,
)

internal class ApkUpdateState(private val context: Context) {
    var info by mutableStateOf<UpdateInfo?>(null)
        private set
    var showPrompt by mutableStateOf(false)
    var checking by mutableStateOf(false)
        private set
    var downloading by mutableStateOf(false)
        private set
    var progress by mutableStateOf<Int?>(null)
        private set
    var downloadedApk by mutableStateOf<File?>(null)
        private set
    var message by mutableStateOf("")
        private set

    suspend fun check(url: String, atStartup: Boolean = false) {
        if (checking || downloading) return
        checking = true
        info = null
        downloadedApk = null
        message = ""
        try {
            val latest = ApkUpdate.check(url.trim().ifBlank { ApkUpdate.DEFAULT_URL })
            val packageInfo = context.packageManager.getPackageInfo(context.packageName, 0)
            val current = if (Build.VERSION.SDK_INT >= 28) {
                packageInfo.longVersionCode
            } else {
                @Suppress("DEPRECATION")
                packageInfo.versionCode.toLong()
            }
            if (latest.versionCode > current) {
                info = latest
                if (atStartup) showPrompt = true
            } else if (!atStartup) {
                message = "已是最新版本"
            }
            AppLog.record(context, "检查更新：${latest.versionName}")
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            message = error.message ?: "检查失败"
            AppLog.record(context, "检查更新失败：${error.message}")
        } finally {
            checking = false
        }
    }

    suspend fun download() {
        val available = info ?: return
        if (checking || downloading || downloadedApk != null) return
        downloading = true
        progress = 0
        message = ""
        try {
            downloadedApk = ApkUpdate.download(context, available) { progress = it }
            AppLog.record(context, "更新下载完成：${available.versionName}")
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            message = error.message ?: "下载失败"
            AppLog.record(context, "更新下载失败：${error.message}")
        } finally {
            downloading = false
        }
    }

    fun install() {
        downloadedApk?.let { ApkUpdate.install(context, it) }
    }
}

object ApkUpdate {
    const val DEFAULT_URL = "https://yumeshio.cn/uploads/yumefriend/updates/latest.json"

    suspend fun check(url: String): UpdateInfo = withContext(Dispatchers.IO) {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.setRequestProperty("Cache-Control", "no-cache")
        connection.connectTimeout = 15_000
        connection.readTimeout = 15_000
        try {
            val body = connection.inputStream.bufferedReader().use { it.readText() }
            val json = JSONObject(body)
            UpdateInfo(
                versionCode = json.getLong("version_code"),
                versionName = json.getString("version_name"),
                downloadUrl = json.getString("download_url"),
                notes = json.optString("notes"),
            )
        } finally {
            connection.disconnect()
        }
    }

    suspend fun download(
        context: Context,
        info: UpdateInfo,
        onProgress: (Int?) -> Unit,
    ): File = withContext(Dispatchers.IO) {
        val connection = URL(info.downloadUrl).openConnection() as HttpURLConnection
        connection.connectTimeout = 15_000
        connection.readTimeout = 60_000
        try {
            val total = connection.contentLengthLong
            var progress = if (total > 0) 0 else null
            onProgress(progress)
            val directory = File(context.filesDir, "updates").apply { mkdirs() }
            val file = File(directory, "yumefriend-${info.versionName}.apk")
            connection.inputStream.use { input ->
                file.outputStream().use { output ->
                    val buffer = ByteArray(8192)
                    var written = 0L
                    while (true) {
                        val read = input.read(buffer)
                        if (read < 0) break
                        output.write(buffer, 0, read)
                        written += read
                        if (total > 0) {
                            val percent = (written * 100 / total).toInt()
                            if (percent != progress) {
                                progress = percent
                                onProgress(percent)
                            }
                        }
                    }
                }
            }
            onProgress(100)
            file
        } finally {
            connection.disconnect()
        }
    }

    fun install(context: Context, file: File) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
    }
}
