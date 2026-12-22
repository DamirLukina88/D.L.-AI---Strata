package com.damirl.ray.assistant

import android.app.KeyguardManager
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.TriggerEvent
import android.hardware.TriggerEventListener
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.BatteryManager
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

// A test log for switching "Ok Ray" on and off by the phone's own low-power sensors (pocket, pickup, face down, off
// body, still/moving).  Xiaomi doesn't document its sensors, so before any gate is built this records, for two days
// from its first start, every event they give an ordinary app, with what the phone was doing at the time.  Nothing
// leaves the phone and no sound is kept.
//
// adb pull /sdcard/Android/data/com.damirl.ray/files/gate-log
//
// Over adb (the shell holds android.permission.DUMP; ordinary apps can't send these):
//   adb shell am broadcast -a com.damirl.ray.action.GATE_LOG -p com.damirl.ray --es note "in pocket"
//   adb shell am broadcast -a com.damirl.ray.action.GATE_LOG -p com.damirl.ray --ei mic_off_min 30
//   adb shell am broadcast -a com.damirl.ray.action.GATE_LOG -p com.damirl.ray --ez stop true
// mic_off_min lets go of the mic for that long (Ok Ray doesn't hear you meanwhile), so the phone can sleep and the log
// shows which sensors still reach the app then.
// It runs in the app's process for as long as that lives: started by the accessibility service (always bound by the
// system) and by the Ok Ray listener, whichever comes first.
object GateSensorLog {

    private const val TAG = "RayGateLog"
    private const val DIR = "gate-log"
    private const val PREFS = "ray_gate_log"
    private const val KEY_STARTED = "started_ms"
    private const val KEY_OFF = "off"
    private const val RUN_MS = 48L * 3600 * 1000                   // two days from the first start
    private const val MAX_FILE_BYTES = 20L * 1024 * 1024
    private const val STATUS_EVERY_MS = 15L * 60 * 1000
    const val ACTION = "com.damirl.ray.action.GATE_LOG"
    private const val TEST_HOLDER = "gate_test"

    // Sensors whose events are logged, by their string type; every copy (Wakeup and Non-wakeup) of each
    private val LOGGED = listOf(
        "xiaomi.sensor.oem_pocket",
        "xiaomi.sensor.pickup",
        "xiaomi.sensor.screen_down",
        "xiaomi.sensor.oem_offbody_detect",
        "xiaomi.sensor.oem_holder",
        "xiaomi.sensor.dsd",
        "xiaomi.sensor.har",
        "xiaomi.sensor.activity_recognition",
        "android.sensor.stationary_detect",
        "android.sensor.motion_detect",
        "android.sensor.significant_motion",
        "android.sensor.tilt_detector",
    )

    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var appCtx: Context? = null
    private var sm: SensorManager? = null
    private var listener: SensorEventListener? = null
    private val triggers = mutableListOf<Pair<Sensor, TriggerEventListener>>()
    private var receiver: BroadcastReceiver? = null
    private var micOffEnd: Runnable? = null

    // Some of these sensors send the same value again every few seconds: a line is written when a sensor's first two
    // values change or a minute after its last line, and every event is counted (the counts go in the status lines)
    private const val SAME_VALUE_EVERY_MS = 60_000L
    private val lastLogged = HashMap<String, Pair<List<Int>, Long>>()
    private val counts = HashMap<String, Int>()

    @Volatile
    var micActive = false

    @Synchronized
    fun start(context: Context) {
        if (thread != null) return
        val ctx = context.applicationContext
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (prefs.getBoolean(KEY_OFF, false)) return
        val now = System.currentTimeMillis()
        val started = prefs.getLong(KEY_STARTED, 0L).takeIf { it > 0 } ?: now.also {
            prefs.edit().putLong(KEY_STARTED, it).apply()
        }
        if (now - started > RUN_MS) return

        appCtx = ctx
        val ht = HandlerThread("RayGateLog").apply { start() }
        thread = ht
        val h = Handler(ht.looper)
        handler = h
        h.post { begin(ctx, started) }
    }

    @Synchronized
    fun stop(reason: String) {
        val h = handler ?: return
        h.post { end(reason) }
        thread?.quitSafely()
        thread = null
        handler = null
    }

    /** A line from the hotword service: "listen", "pause", "wake" and the like. */
    fun note(kind: String, vararg extra: Pair<String, Any?>) {
        val h = handler ?: return
        val wall = System.currentTimeMillis()
        h.post {
            val o = line("svc", wall).put("what", kind)
            for ((k, v) in extra) o.put(k, v)
            write(o)
        }
    }

    private fun begin(ctx: Context, started: Long) {
        val manager = ctx.getSystemService(Context.SENSOR_SERVICE) as? SensorManager ?: return
        sm = manager
        val all = manager.getSensorList(Sensor.TYPE_ALL)
        // har's Wakeup copy woke the phone every 4 s (2026-12-14 test) and isn't a planned gate: its Non-wakeup copy only
        val wanted = all.filter { it.stringType in LOGGED && !(it.stringType == "xiaomi.sensor.har" && it.isWakeUpSensor) } +
            all.filter { it.type == Sensor.TYPE_PROXIMITY && it.isWakeUpSensor }

        val l = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent?) {
                val ev = event ?: return
                val id = ev.sensor.stringType.substringAfterLast('.') + if (ev.sensor.isWakeUpSensor) "/W" else ""
                counts[id] = (counts[id] ?: 0) + 1
                // the second value is a confidence for some (har): compared at one decimal
                val head = ev.values.take(2).map { (it * 10).toInt() }
                val now = SystemClock.elapsedRealtime()
                val last = lastLogged[id]
                if (last != null && last.first == head && now - last.second < SAME_VALUE_EVERY_MS) return
                lastLogged[id] = head to now
                write(sensorLine(ev.sensor, ev.values, ev.timestamp).put("acc", ev.accuracy))
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
        }
        listener = l

        val header = JSONArray()
        for (s in wanted) {
            val api: String
            val ok: Boolean
            if (s.reportingMode == Sensor.REPORTING_MODE_ONE_SHOT) {
                api = "requestTriggerSensor"
                val t = object : TriggerEventListener() {
                    override fun onTrigger(event: TriggerEvent?) {
                        val ev = event ?: return
                        write(sensorLine(ev.sensor, ev.values, ev.timestamp))
                        rearmAfter(ev.sensor)
                    }
                }
                ok = runCatching { manager.requestTriggerSensor(t, s) }.getOrDefault(false)
                if (ok) triggers.add(s to t)
            } else {
                api = "registerListener"
                ok = runCatching {
                    manager.registerListener(l, s, 1_000_000, 0, handler)          // at most one event a second
                }.getOrDefault(false)
            }
            header.put(
                JSONObject()
                    .put("name", s.name)
                    .put("s", s.stringType)
                    .put("wakeup", s.isWakeUpSensor)
                    .put("mode", s.reportingMode)
                    .put("power_ma", s.power.toDouble())
                    .put("fifo_max", s.fifoMaxEventCount)
                    .put("api", api)
                    .put("ok", ok)
            )
        }
        val missing = LOGGED.filter { st -> wanted.none { it.stringType == st } }
        write(
            line("start", System.currentTimeMillis())
                .put("pid", Process.myPid())
                .put("log_started_ms", started)
                .put("ends_ms", started + RUN_MS)
                .put("sensors", header)
                .put("missing", JSONArray(missing))
        )

        val r = object : BroadcastReceiver() {
            override fun onReceive(c: Context?, intent: Intent?) {
                val i = intent ?: return
                val wall = System.currentTimeMillis()
                when (i.action) {
                    ACTION -> command(i)
                    else -> write(line("sys", wall).put("what", i.action?.substringAfterLast('.')))
                }
            }
        }
        receiver = r
        val sysFilter = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_USER_PRESENT)
            addAction(Intent.ACTION_POWER_CONNECTED)
            addAction(Intent.ACTION_POWER_DISCONNECTED)
            addAction(NotificationManager.ACTION_INTERRUPTION_FILTER_CHANGED)
            addAction(PowerManager.ACTION_DEVICE_IDLE_MODE_CHANGED)
        }
        runCatching { ctx.registerReceiver(r, sysFilter, null, handler, Context.RECEIVER_NOT_EXPORTED) }
        // adb only: the sender must hold DUMP, which the shell has and ordinary apps don't
        runCatching {
            ctx.registerReceiver(r, IntentFilter(ACTION), android.Manifest.permission.DUMP, handler, Context.RECEIVER_EXPORTED)
        }
        status()
    }

    // A one-shot sensor turns itself off after firing.  Asked again at once, "still" fires again at once while the phone
    // lies still, so the two take turns: still arms moving, moving arms still (the same Wakeup or Non-wakeup copy).
    // Significant motion is asked again five minutes later
    private fun rearmAfter(fired: Sensor) {
        val next = when (fired.stringType) {
            "android.sensor.stationary_detect" -> "android.sensor.motion_detect"
            "android.sensor.motion_detect" -> "android.sensor.stationary_detect"
            else -> fired.stringType
        }
        val arm = {
            for ((s, l) in triggers) {
                if (s.stringType != next || s.isWakeUpSensor != fired.isWakeUpSensor) continue
                val ok = runCatching { sm?.requestTriggerSensor(l, s) == true }.getOrDefault(false)
                if (!ok) write(line("rearm_failed", System.currentTimeMillis()).put("s", s.stringType))
            }
        }
        if (next == fired.stringType) handler?.postDelayed(arm, 5 * 60_000L) else arm()
    }

    private fun command(i: Intent) {
        val wall = System.currentTimeMillis()
        i.getStringExtra("note")?.let { write(line("note", wall).put("text", it)) }
        val minutes = i.getIntExtra("mic_off_min", 0)
        if (minutes > 0) {
            micOffEnd?.let { handler?.removeCallbacks(it) }
            WakeWord.hold(TEST_HOLDER)
            write(line("mic_off_test", wall).put("minutes", minutes))
            val end = Runnable {
                WakeWord.release(TEST_HOLDER)
                write(line("mic_off_test_end", System.currentTimeMillis()))
            }
            micOffEnd = end
            // the handler's clock stops while the phone sleeps, so an alarm ends the test too (whichever comes first)
            handler?.postAtTime(end, SystemClock.uptimeMillis() + minutes * 60_000L)
            AlarmEnd.schedule(appCtx, minutes)
        }
        if (i.getBooleanExtra("stop", false)) {
            appCtx?.getSharedPreferences(PREFS, Context.MODE_PRIVATE)?.edit()?.putBoolean(KEY_OFF, true)?.apply()
            write(line("stopped_by_adb", wall))
            handler?.post { stop("adb") }
        }
    }

    private fun status() {
        val ctx = appCtx ?: return
        val started = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong(KEY_STARTED, 0L)
        val bm = ctx.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
        write(
            line("status", System.currentTimeMillis())
                .put("battery_pct", bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY))
                .put("charge_uah", bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER))
                .put("current_ua", bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW))
                .put("events", JSONObject(counts.toMap()))                // since the last status line
        )
        counts.clear()
        if (System.currentTimeMillis() - started > RUN_MS) {
            stop("two days are over")
            return
        }
        handler?.postDelayed({ status() }, STATUS_EVERY_MS)
    }

    private fun end(reason: String) {
        write(line("stop", System.currentTimeMillis()).put("reason", reason))
        micOffEnd?.let { WakeWord.release(TEST_HOLDER) }
        micOffEnd = null
        listener?.let { l -> runCatching { sm?.unregisterListener(l) } }
        listener = null
        for ((s, t) in triggers) runCatching { sm?.cancelTriggerSensor(t, s) }
        triggers.clear()
        receiver?.let { r -> runCatching { appCtx?.unregisterReceiver(r) } }
        receiver = null
    }

    private fun sensorLine(s: Sensor, values: FloatArray, eventNs: Long): JSONObject {
        val vals = JSONArray()
        values.take(8).forEach { vals.put(it.toDouble()) }
        val elapsed = SystemClock.elapsedRealtimeNanos()
        return line("sensor", System.currentTimeMillis())
            .put("s", s.stringType)
            .put("w", s.isWakeUpSensor)
            .put("v", vals)
            .put("ev_ns", eventNs)
            // how long the event waited before reaching the app (long for a Non-wakeup event held while asleep)
            .put("lag_ms", (elapsed - eventNs) / 1_000_000)
    }

    /** A log line with both clocks and what the phone was doing. */
    private fun line(kind: String, wall: Long): JSONObject {
        val o = JSONObject()
            .put("t", wall)
            .put("el_ms", SystemClock.elapsedRealtime())
            .put("up_ms", SystemClock.uptimeMillis())        // stops while asleep: el - up grows with deep sleep
            .put("kind", kind)
        val ctx = appCtx ?: return o
        runCatching {
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
            val km = ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
            val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
            val bm = ctx.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
            val bt = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any {
                it.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP || it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                    it.type == AudioDeviceInfo.TYPE_BLE_HEADSET
            }
            o.put("screen", pm.isInteractive)
                .put("locked", km.isKeyguardLocked)
                .put("doze", pm.isDeviceIdleMode)
                .put("dnd", nm.currentInterruptionFilter)
                .put("charging", bm.isCharging)
                .put("bt_audio", bt)
                .put("music", am.isMusicActive)
                .put("mic", micActive)
        }
        return o
    }

    private fun write(o: JSONObject) {
        val ctx = appCtx ?: return
        try {
            val dir = File(ctx.getExternalFilesDir(null), DIR).apply { mkdirs() }
            val day = SimpleDateFormat("yyyyMMdd", Locale.US).format(Date())
            val f = File(dir, "gate-$day.jsonl")
            if (f.length() > MAX_FILE_BYTES) return
            f.appendText(o.toString() + "\n")
        } catch (e: Exception) {
            Log.w(TAG, "Gate log line not written: ${e.message}")
        }
    }

    // The mic-off test ends even if the phone slept through it: a wakeup alarm releases the mic too (Android may move an
    // inexact alarm by some minutes while the phone is idle).  Releasing twice is harmless
    private object AlarmEnd {
        fun schedule(ctx: Context?, minutes: Int) {
            val c = ctx ?: return
            val am = c.getSystemService(Context.ALARM_SERVICE) as? android.app.AlarmManager ?: return
            runCatching {
                am.set(
                    android.app.AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    SystemClock.elapsedRealtime() + minutes * 60_000L,
                    "ray-gate-test",
                    {
                        WakeWord.release(TEST_HOLDER)
                        write(line("mic_off_test_end", System.currentTimeMillis()).put("by", "alarm"))
                    },
                    handler
                )
            }
        }
    }
}
