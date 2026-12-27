package com.damirl.ray.tools

import android.app.AlarmManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.AlarmClock
import android.provider.Settings
import android.util.Log
import java.util.Calendar
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

// phone_set_alarm.  The alarm is made by the phone's Clock app (ACTION_SET_ALARM): Ray has to start one of its
// activities, and since Android 10 an app in the background may not start activities.  Android drops the start without
// an error, and Xiaomi's "Display pop-up windows while running in the background" drops it the same way, so the old
// code said "Alarm successfully set" while no alarm was made (2026-12-27: eight times in one evening, from the
// background relay).  Now the start goes through the voice drawer when it is open (the assistant may start activities)
// or plainly (allowed when Ray is in front, or holds "Display over other apps"), and the phone's next alarm
// (AlarmManager.getNextAlarmClock, which every clock app fills in) is read before and after: Ray says "set" only when
// it shows the asked time
class AlarmSetter(
    private val context: Context,
    private val nextAlarmMs: () -> Long? = {
        (context.getSystemService(Context.ALARM_SERVICE) as? AlarmManager)?.nextAlarmClock?.triggerTime
    },
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val sleepMs: (Long) -> Unit = { Thread.sleep(it) },
    // starts the Clock app's activity; true when it went through the voice drawer
    private val start: (Intent) -> Boolean = { defaultStart(context, it) },
    private val waitMs: Long = WAIT_MS
) {

    companion object {
        private const val TAG = "AlarmSetter"
        private const val WAIT_MS = 4_000L
        private const val POLL_MS = 200L
        private const val MATCH_MS = 60_000L

        // the open voice drawer's startAssistantActivity, set by RayVoiceSession while it shows
        @Volatile var assistantStart: ((Intent) -> Unit)? = null

        /** When the clock fires an alarm asked for hour:minute now: today, or tomorrow once that time has passed. */
        fun expectedTrigger(nowMs: Long, hour: Int, minute: Int, zone: TimeZone = TimeZone.getDefault()): Long {
            val c = Calendar.getInstance(zone).apply {
                timeInMillis = nowMs
                set(Calendar.HOUR_OF_DAY, hour)
                set(Calendar.MINUTE, minute)
                set(Calendar.SECOND, 0)
                set(Calendar.MILLISECOND, 0)
            }
            if (c.timeInMillis <= nowMs) c.add(Calendar.DAY_OF_YEAR, 1)
            return c.timeInMillis
        }

        fun matches(next: Long?, expected: Long) = next != null && kotlin.math.abs(next - expected) < MATCH_MS

        fun describe(ms: Long, zone: TimeZone = TimeZone.getDefault()): String {
            val c = Calendar.getInstance(zone).apply { timeInMillis = ms }
            val day = c.getDisplayName(Calendar.DAY_OF_WEEK, Calendar.SHORT, Locale.ENGLISH)
            return "%s %02d:%02d".format(day, c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE))
        }

        // on the main thread, as activities are started; the tool runs on a worker (relay, bridge, adb broadcast)
        private fun onMain(block: () -> Unit) {
            if (Looper.myLooper() == Looper.getMainLooper()) return block()
            var error: Throwable? = null
            val done = CountDownLatch(1)
            Handler(Looper.getMainLooper()).post {
                try { block() } catch (e: Throwable) { error = e } finally { done.countDown() }
            }
            if (!done.await(3, TimeUnit.SECONDS)) throw IllegalStateException("the main thread didn't answer")
            error?.let { throw it }
        }

        private fun defaultStart(context: Context, intent: Intent): Boolean {
            assistantStart?.let { viaDrawer ->
                try {
                    onMain { viaDrawer(intent) }
                    return true
                } catch (e: ActivityNotFoundException) {
                    throw e
                } catch (e: Exception) {
                    // a drawer closing as the call came: start it plainly instead
                    Log.w(TAG, "start through the voice drawer failed, starting it plainly", e)
                }
            }
            onMain { context.startActivity(Intent(intent).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            return false
        }
    }

    fun set(hour: Int, minute: Int, label: String): String {
        if (hour !in 0..23 || minute !in 0..59) return "Error: hour must be 0-23 and minute 0-59."
        val name = label.ifBlank { "Alarm from Ray" }
        val time = "%02d:%02d".format(hour, minute)
        val expected = expectedTrigger(nowMs(), hour, minute)
        val before = nextAlarmMs()
        if (matches(before, expected)) {
            return "An alarm for $time (${describe(expected)}) is already on: it is the phone's next alarm. Nothing new was set."
        }

        val intent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
            putExtra(AlarmClock.EXTRA_HOUR, hour)
            putExtra(AlarmClock.EXTRA_MINUTES, minute)
            putExtra(AlarmClock.EXTRA_MESSAGE, name)
            putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        }
        val viaDrawer = try {
            start(intent)
        } catch (e: ActivityNotFoundException) {
            return "Alarm NOT set: no clock app on the phone takes alarms from other apps."
        } catch (e: Exception) {
            Log.e(TAG, "Error setting alarm", e)
            return "Alarm NOT set: the phone refused to open its Clock app (${e.message ?: e.javaClass.simpleName})."
        }

        var after = before
        val until = nowMs() + waitMs
        while (true) {
            after = nextAlarmMs()
            if (matches(after, expected) || nowMs() >= until) break
            sleepMs(POLL_MS)
        }
        Log.d(TAG, "set_alarm $time: drawer=$viaDrawer before=$before after=$after expected=$expected")

        if (matches(after, expected)) {
            return "Alarm set for $time ('$name'): checked, it is now the phone's next alarm (${describe(expected)})."
        }
        if (before != null && before < expected && after == before) {
            // an earlier alarm stays the phone's next one, which hides whether this one was made
            return "Sent the $time alarm to the phone's Clock app, but couldn't check it: the phone's next alarm is an " +
                "earlier one (${describe(before)}), which hides later ones. Ask the user to look in the Clock app; " +
                "don't send it again."
        }
        val now = if (after == null) "the phone has no alarm set" else "the phone's next alarm is still ${describe(after)}"
        return "Alarm NOT set: the Clock app didn't make it ($now). ${backgroundAdvice()} Don't send it again until then."
    }

    private fun backgroundAdvice(): String {
        val overlay = try { Settings.canDrawOverlays(context) } catch (_: Exception) { false }
        val xiaomi = Build.MANUFACTURER.equals("Xiaomi", ignoreCase = true)
        return when {
            !overlay && xiaomi ->
                "Android stops Ray from opening the Clock app while Ray is in the background: on the phone, Ray's " +
                    "Permissions screen, \"Open apps from the background\" (Display over other apps, and in Other " +
                    "permissions \"Display pop-up windows while running in the background\")."
            !overlay ->
                "Android stops Ray from opening the Clock app while Ray is in the background: on the phone, Ray's " +
                    "Permissions screen, \"Open apps from the background\" (Display over other apps)."
            xiaomi ->
                "Ray may open other apps, so Xiaomi's own switch likely blocks it: Ray's Permissions screen, \"Open " +
                    "apps from the background\", Other permissions, \"Display pop-up windows while running in the background\"."
            else -> "Ray may open other apps, so the Clock app itself didn't take it; ask the user to set it by hand."
        }
    }
}
