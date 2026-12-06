package com.yumefriend.app

import android.Manifest
import android.graphics.Rect
import android.os.Build
import android.os.SystemClock
import android.view.accessibility.AccessibilityNodeInfo
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assume.assumeTrue
import org.junit.Test
import kotlin.test.assertTrue

class SystemBarsTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val automation = instrumentation.uiAutomation

    @Test
    fun chatAndLandscapeImmersiveControlsStayInsideSystemBars() = runBlocking {
        assumeTrue(Build.VERSION.SDK_INT >= 35)
        val context = instrumentation.targetContext
        automation.grantRuntimePermission(context.packageName, Manifest.permission.POST_NOTIFICATIONS)
        val repository = (context.applicationContext as YumeApp).repository
        val friend = repository.createFriend("系统栏验收", "", "")
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                var entry = node(friend.name)
                while (!entry.isClickable) entry = checkNotNull(entry.parent)
                assertTrue(entry.performAction(AccessibilityNodeInfo.ACTION_CLICK))

                assertFits(scenario, "返回", "发送")
                assertTrue(node("沉浸").performAction(AccessibilityNodeInfo.ACTION_CLICK))
                assertTrue(node("横屏").performAction(AccessibilityNodeInfo.ACTION_CLICK))
                assertFits(scenario, "竖屏", "退出沉浸", "（她在等你说话）")
            }
        } finally {
            repository.deleteFriend(friend)
        }
    }

    private fun assertFits(scenario: ActivityScenario<MainActivity>, vararg labels: String) {
        val controls = labels.map { it to node(it) }
        val safe = Rect()
        scenario.onActivity { activity ->
            val insets = checkNotNull(ViewCompat.getRootWindowInsets(activity.window.decorView))
                .getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            safe.set(activity.windowManager.currentWindowMetrics.bounds)
            safe.set(safe.left + insets.left, safe.top + insets.top,
                safe.right - insets.right, safe.bottom - insets.bottom)
        }
        for ((label, control) in controls) {
            val bounds = Rect()
            control.getBoundsInScreen(bounds)
            assertTrue(!bounds.isEmpty && safe.contains(bounds), "$label 的区域 $bounds 超出可操作区域 $safe")
        }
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
