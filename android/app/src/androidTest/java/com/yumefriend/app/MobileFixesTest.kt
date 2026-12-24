package com.yumefriend.app

import android.graphics.Rect
import android.Manifest
import android.os.Build
import android.os.SystemClock
import android.view.accessibility.AccessibilityNodeInfo
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Before
import org.junit.Assert.assertNull
import org.junit.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class MobileFixesTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val automation = instrumentation.uiAutomation
    private val repository = (instrumentation.targetContext.applicationContext as YumeApp).repository

    @Before
    fun grantNotifications() {
        if (Build.VERSION.SDK_INT >= 33) {
            automation.grantRuntimePermission(
                instrumentation.targetContext.packageName,
                Manifest.permission.POST_NOTIFICATIONS,
            )
        }
    }

    @Test
    fun chatOpensAtNewestMessage() = runBlocking {
        val friend = repository.createFriend("滚动验收", "", "")
        try {
            repeat(40) { index ->
                val content = when (index) {
                    0 -> "最早消息"
                    39 -> "最新消息"
                    else -> "历史消息$index"
                }
                repository.createMessage(friend.id, "user", content)
            }
            ActivityScenario.launch(MainActivity::class.java).use {
                click(friend.name)
                val bounds = Rect()
                node("最新消息").getBoundsInScreen(bounds)
                assertFalse(bounds.isEmpty, "最新消息不在可视区域")
                assertNull(automation.rootInActiveWindow?.find("最早消息"))
            }
        } finally {
            repository.deleteFriend(friend)
        }
    }

    @Test
    fun settingsUsesYumeBlogWithoutUpdateAddressInput() = runBlocking {
        ActivityScenario.launch(MainActivity::class.java).use {
            click("设置")
            var found = false
            repeat(12) {
                if (automation.rootInActiveWindow?.find("更新源：yumeBlog") != null) {
                    found = true
                    return@repeat
                }
                swipeUp()
                SystemClock.sleep(300)
            }
            assertTrue(found, "设置页未显示 yumeBlog 更新源")
            assertNull(automation.rootInActiveWindow?.find("latest.json 地址"))
        }
    }

    private fun swipeUp() {
        val metrics = instrumentation.targetContext.resources.displayMetrics
        val x = metrics.widthPixels / 2
        val startY = (metrics.heightPixels * 0.8f).toInt()
        val endY = (metrics.heightPixels * 0.25f).toInt()
        automation.executeShellCommand("input swipe $x $startY $x $endY 200").close()
    }

    private fun click(label: String) {
        var control = node(label)
        while (!control.isClickable) control = checkNotNull(control.parent)
        assertTrue(control.performAction(AccessibilityNodeInfo.ACTION_CLICK), "无法点击 $label")
    }

    private fun node(label: String): AccessibilityNodeInfo {
        val deadline = SystemClock.uptimeMillis() + 5_000
        do {
            automation.rootInActiveWindow?.find(label)?.let { return it }
            SystemClock.sleep(50)
        } while (SystemClock.uptimeMillis() < deadline)
        error("找不到 $label")
    }

    private fun AccessibilityNodeInfo.find(label: String): AccessibilityNodeInfo? {
        if (text?.toString() == label || contentDescription?.toString() == label) return this
        for (index in 0 until childCount) {
            getChild(index)?.find(label)?.let { return it }
        }
        return null
    }
}
