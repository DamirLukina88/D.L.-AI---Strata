package com.damirl.ray.tools

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Log
import com.damirl.ray.network.NetworkClient
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.acos
import kotlin.math.atan2
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * The phone's sensors for Ray: `phone_read_sensors` (a short sample of the core sensors, given as named readings) and
 * `phone_sensor_stream` (a live stream of them to the web app's sensor panel).
 *
 * The phone lists 107 sensors, but about 15 of them measure something of their own.  The rest are a Wakeup copy of
 * the same sensor, Android's software copies of what the sensor hub already computes (AOSP gravity, rotation vectors,
 * orientation, "Gyroscope Bias (debug)"), uncalibrated versions, factory "Strm" streams at up to 2000 Hz, camera
 * stabilisation at up to 1658 Hz, radio and fingerprint internals, and event-only detectors that a short sample never
 * sees.  Only the core set below is ever turned on, each from the hub's Non-wakeup copy.
 */
object PhoneSensorManager {
    private const val TAG = "RaySensors"
    private const val GRAVITY_EARTH = 9.80665
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
    private val OCTET_MEDIA = "application/octet-stream".toMediaType()

    /** One core measurement: a standard [type], or a Xiaomi sensor found by its exact [stringType]. */
    private data class Core(val key: String, val group: String, val type: Int, val stringType: String? = null)

    private val CORE = listOf(
        Core("accel", "motion", Sensor.TYPE_ACCELEROMETER),
        Core("gyro", "motion", Sensor.TYPE_GYROSCOPE),
        Core("gravity", "motion", Sensor.TYPE_GRAVITY),
        Core("linear", "motion", Sensor.TYPE_LINEAR_ACCELERATION),
        Core("steps", "motion", Sensor.TYPE_STEP_COUNTER),
        Core("mag", "compass", Sensor.TYPE_MAGNETIC_FIELD),
        Core("pressure", "environment", Sensor.TYPE_PRESSURE),
        Core("front_lux", "environment", Sensor.TYPE_LIGHT),
        Core("back_lux", "environment", 0, "xiaomi.sensor.back_lux"),
        Core("front_cct", "environment", 0, "xiaomi.sensor.front_cct"),
        Core("back_cct", "environment", 0, "xiaomi.sensor.back_cct"),
        Core("front_flicker", "environment", 0, "xiaomi.sensor.flicker_front"),
        Core("back_flicker", "environment", 0, "xiaomi.sensor.flicker"),
        Core("proximity", "environment", Sensor.TYPE_PROXIMITY),
        Core("tof", "environment", 0, "xiaomi.sensor.tof"),
    )
    private val IMU_KEYS = setOf("accel", "gyro", "gravity", "linear")
    private const val SLOW_EXTRA_MS = 500L

    /** Which core keys a `category` (tool argument) or stream mode turns on. */
    private fun keysFor(category: String): Set<String> = when (category) {
        "level" -> setOf("gravity", "accel")
        "compass" -> setOf("mag", "gravity", "accel")
        "motion" -> setOf("accel", "gyro", "gravity", "linear", "steps")
        "environment", "light" -> CORE.filter { it.group == "environment" }.map { it.key }.toSet()
        else -> CORE.map { it.key }.toSet()
    }

    data class Reading(
        val sensor: Sensor,
        val values: FloatArray,
        val accuracy: Int,
        val updatedWallMs: Long
    )

    // Last reading per core key
    private val latest = ConcurrentHashMap<String, Reading>()

    // Live stream state
    @Volatile private var streamingActive = false
    @Volatile private var streamId = ""
    @Volatile private var streamMode = "level"
    @Volatile private var streamEndWallMs = 0L
    @Volatile private var streamSampleCount = 0L
    @Volatile private var streamThread: HandlerThread? = null
    @Volatile private var activeListener: SensorEventListener? = null
    @Volatile private var maxStreamG = 1.0
    @Volatile private var minStreamG = 1.0

    // The stream's pushes to the server go out one at a time off the sensor thread; one due while another is still
    // going is skipped
    private val pushExecutor = Executors.newSingleThreadExecutor()
    private val pushInFlight = AtomicBoolean(false)

    // Rolling g-force history for the web panel's chart (last 80 frames, about 25 a second)
    private val waveformHistory = ArrayDeque<JSONObject>(96)

    /** The core sensors this phone has: key to the hub's Non-wakeup sensor (Android's AOSP copies only as a last resort). */
    private fun coreSensors(sm: SensorManager): Map<String, Sensor> {
        val all = sm.getSensorList(Sensor.TYPE_ALL)
        val out = LinkedHashMap<String, Sensor>()
        for (c in CORE) {
            val match = all.filter { s ->
                !s.isWakeUpSensor && s.reportingMode != Sensor.REPORTING_MODE_ONE_SHOT &&
                    (if (c.stringType != null) s.stringType == c.stringType else s.type == c.type)
            }.sortedBy { if ((it.vendor ?: "").equals("AOSP", ignoreCase = true)) 1 else 0 }.firstOrNull()
            if (match != null) out[c.key] = match
        }
        return out
    }

    private fun keyOf(sensors: Map<String, Sensor>, s: Sensor): String? =
        sensors.entries.firstOrNull { it.value == s }?.key

    /**
     * Samples the core sensors (or a [category] of them) for [sampleMs] and returns named readings.
     */
    fun readSensors(
        context: Context,
        category: String = "all",
        sampleMs: Int = 300
    ): String {
        val sm = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
            ?: return "Error: SensorManager not available on this device."
        val sensors = coreSensors(sm)
        if (sensors.isEmpty()) return "Error: the phone reports none of the core sensors."
        val cat = category.trim().lowercase(Locale.US).ifEmpty { "all" }
        val wanted = sensors.filterKeys { it in keysFor(cat) }

        val durationMs = sampleMs.coerceIn(80, 5000)
        val startWall = System.currentTimeMillis()
        val ht = HandlerThread("RaySensorSnapshot").apply { start() }
        val accelMagnitudes = mutableListOf<Double>()

        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent?) {
                val ev = event ?: return
                val key = keyOf(wanted, ev.sensor ?: return) ?: return
                val copy = ev.values.clone()
                latest[key] = Reading(ev.sensor, copy, ev.accuracy, System.currentTimeMillis())
                if (key == "accel" && copy.size >= 3) {
                    val mag = sqrt(copy[0].toDouble().pow(2) + copy[1].toDouble().pow(2) + copy[2].toDouble().pow(2))
                    synchronized(accelMagnitudes) { accelMagnitudes.add(mag) }
                }
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
        }

        val handler = Handler(ht.looper)
        for ((key, s) in wanted) {
            val delay = if (key in IMU_KEYS) SensorManager.SENSOR_DELAY_GAME else SensorManager.SENSOR_DELAY_UI
            runCatching { sm.registerListener(listener, s, delay, handler) }
        }
        try {
            Thread.sleep(durationMs.toLong())
            // light, colour, flicker and laser sensors can take longer than the window for their first reading: wait up
            // to SLOW_EXTRA_MS more, but only while one of them is still missing
            val extraUntil = SystemClock.elapsedRealtime() + SLOW_EXTRA_MS
            while (SystemClock.elapsedRealtime() < extraUntil && wanted.keys.any { latest[it]?.updatedWallMs?.let { t -> t >= startWall } != true }) {
                Thread.sleep(50)
            }
        } catch (_: InterruptedException) {
        } finally {
            runCatching { sm.unregisterListener(listener) }
            ht.quitSafely()
        }

        pushSnapshotToServer(context, buildDashboardJson(sensors))
        val rms = synchronized(accelMagnitudes) {
            if (accelMagnitudes.size >= 2) {
                val mean = accelMagnitudes.average()
                sqrt(accelMagnitudes.map { (it - mean).pow(2) }.average())
            } else null
        }
        return formatReport(wanted, startWall, durationMs, rms)
    }

    /**
     * Start, monitor, check status, or stop a live stream of the core sensors.
     * Modes: "level" (gravity and accelerometer) and "raw" (every core sensor; "all" is the same).
     */
    fun sensorStream(
        context: Context,
        action: String = "monitor",
        mode: String = "level",
        durationSec: Int = 10,
        rateHz: Int = 100
    ): String {
        val act = action.trim().lowercase(Locale.US)
        val normMode = if (mode.trim().lowercase(Locale.US) in setOf("raw", "all")) "raw" else "level"
        val isIndefinite = durationSec <= 0
        val durS = if (isIndefinite) 0 else durationSec.coerceIn(1, 3600)
        val hz = rateHz.coerceIn(10, 200)

        return when (act) {
            "stop" -> {
                stopStreamInternal(context)
                formatStreamSummary("stopped", durS)
            }
            "status" -> formatStreamSummary(if (streamingActive) "active" else "idle", durS)
            "start" -> {
                startStreamInternal(context.applicationContext, normMode, durS, hz)
                val durationLabel = if (isIndefinite) "until stopped" else "${durS}s"
                "Started the phone sensor stream (id=$streamId, mode=$normMode, $hz Hz, $durationLabel); " +
                    "the web app's sensor panel shows it live."
            }
            else -> {
                // "monitor": streams for durationSec, then returns the summary
                val monitorDur = if (isIndefinite) 10 else durS
                startStreamInternal(context.applicationContext, normMode, monitorDur, hz)
                val deadline = SystemClock.elapsedRealtime() + monitorDur * 1000L
                while (streamingActive && SystemClock.elapsedRealtime() < deadline) {
                    try {
                        Thread.sleep(100)
                    } catch (_: InterruptedException) {
                        break
                    }
                }
                stopStreamInternal(context.applicationContext)
                formatStreamSummary("completed", monitorDur)
            }
        }
    }

    @Synchronized
    private fun startStreamInternal(appCtx: Context, mode: String, durationSec: Int, rateHz: Int) {
        stopStreamInternal(appCtx)
        val sm = appCtx.getSystemService(Context.SENSOR_SERVICE) as? SensorManager ?: return
        val sensors = coreSensors(sm)
        val wanted = sensors.filterKeys { it in (if (mode == "level") keysFor("level") else keysFor("all")) }

        streamId = "${System.currentTimeMillis()}"
        streamMode = mode
        val startWall = System.currentTimeMillis()
        streamEndWallMs = if (durationSec <= 0) Long.MAX_VALUE else startWall + durationSec * 1000L
        streamSampleCount = 0L
        maxStreamG = 1.0
        minStreamG = 1.0
        synchronized(waveformHistory) { waveformHistory.clear() }

        val ht = HandlerThread("RaySensorStream").apply { start() }
        streamThread = ht
        streamingActive = true

        val samplingPeriodUs = 1_000_000 / rateHz
        var lastPushWallMs = 0L

        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent?) {
                if (!streamingActive) return
                val ev = event ?: return
                val key = keyOf(wanted, ev.sensor ?: return) ?: return
                val copy = ev.values.clone()
                val nowMs = System.currentTimeMillis()
                latest[key] = Reading(ev.sensor, copy, ev.accuracy, nowMs)

                if (key == "accel" && copy.size >= 3) {
                    streamSampleCount++
                    recordG(copy[0].toDouble(), copy[1].toDouble(), copy[2].toDouble(), nowMs)
                }
                if (streamEndWallMs != Long.MAX_VALUE && nowMs >= streamEndWallMs) {
                    stopStreamInternal(appCtx)
                    return
                }
                if (nowMs - lastPushWallMs >= 140L && pushInFlight.compareAndSet(false, true)) {
                    lastPushWallMs = nowMs
                    val payload = buildDashboardJson(sensors)
                    pushExecutor.execute {
                        try {
                            pushSnapshotToServer(appCtx, payload)
                        } finally {
                            pushInFlight.set(false)
                        }
                    }
                }
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
        }
        activeListener = listener

        val handler = Handler(ht.looper)
        for ((key, s) in wanted) {
            val delayUs = if (key in IMU_KEYS) samplingPeriodUs else SensorManager.SENSOR_DELAY_UI
            runCatching { sm.registerListener(listener, s, delayUs, handler) }
        }
    }

    @Synchronized
    fun stopStreamInternal(context: Context? = null) {
        val wasActive = streamingActive
        streamingActive = false
        val listener = activeListener
        activeListener = null
        if (listener != null && context != null) {
            runCatching {
                (context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager)?.unregisterListener(listener)
            }
        }
        streamThread?.let { runCatching { it.quitSafely() } }
        streamThread = null
        if (wasActive && context != null) {
            runCatching {
                val sm = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
                val finalJson = buildDashboardJson(sm?.let { coreSensors(it) }.orEmpty())
                Thread { pushSnapshotToServer(context, finalJson) }.start()
            }
        }
    }

    private fun recordG(ax: Double, ay: Double, az: Double, nowMs: Long) {
        val g = sqrt(ax * ax + ay * ay + az * az) / GRAVITY_EARTH
        if (g > maxStreamG) maxStreamG = g
        if (g < minStreamG) minStreamG = g
        synchronized(waveformHistory) {
            val lastT = waveformHistory.lastOrNull()?.optLong("t", 0L) ?: 0L
            if (nowMs - lastT >= 35L) {
                if (waveformHistory.size >= 80) waveformHistory.removeFirst()
                waveformHistory.addLast(JSONObject().put("t", nowMs).put("g", round2(g)))
            }
        }
    }

    private fun round1(v: Double) = (v * 10.0).roundToInt() / 10.0
    private fun round2(v: Double) = (v * 100.0).roundToInt() / 100.0

    private fun value(key: String, since: Long = 0L): FloatArray? =
        latest[key]?.takeIf { it.updatedWallMs >= since }?.values

    /** Spirit level (pitch, roll, total tilt, which edge is higher) from gravity, or the accelerometer without it. */
    fun computeSpiritLevel(since: Long = 0L): JSONObject {
        val g = value("gravity", since) ?: value("accel", since)
        val out = JSONObject()
        if (g == null || g.size < 3) return out.put("available", false)
        val gx = g[0].toDouble()
        val gy = g[1].toDouble()
        val gz = g[2].toDouble()
        val norm = sqrt(gx * gx + gy * gy + gz * gz).coerceAtLeast(1e-6)

        val rollDeg = atan2(gx, abs(gz).coerceAtLeast(1e-4)) * (180.0 / PI)
        val pitchDeg = atan2(gy, abs(gz).coerceAtLeast(1e-4)) * (180.0 / PI)
        val totalTiltDeg = acos((abs(gz) / norm).coerceIn(0.0, 1.0)) * (180.0 / PI)
        val status = when {
            totalTiltDeg <= 0.5 -> "LEVEL"
            totalTiltDeg <= 2.0 -> "NEARLY_LEVEL"
            else -> "TILTED"
        }
        val highEdges = mutableListOf<String>()
        if (abs(pitchDeg) > 0.25) {
            highEdges.add((if (pitchDeg > 0) "top" else "bottom") + " edge higher by %.2f°".format(Locale.US, abs(pitchDeg)))
        }
        if (abs(rollDeg) > 0.25) {
            highEdges.add((if (rollDeg > 0) "left" else "right") + " edge higher by %.2f°".format(Locale.US, abs(rollDeg)))
        }
        return out
            .put("available", true)
            .put("pitch_deg", round2(pitchDeg))
            .put("roll_deg", round2(rollDeg))
            .put("total_tilt_deg", round2(totalTiltDeg))
            .put("is_level", totalTiltDeg <= 0.5)
            .put("status", status)
            .put("guidance", if (highEdges.isEmpty()) "Level within 0.25°" else highEdges.joinToString(", "))
            .put("face", if (gz >= 0) "screen_up" else "screen_down")
    }

    private fun computeCompass(since: Long = 0L): JSONObject {
        val out = JSONObject()
        val mag = value("mag", since) ?: return out
        if (mag.size < 3) return out
        val bx = mag[0].toDouble()
        val by = mag[1].toDouble()
        val bz = mag[2].toDouble()
        out.put("bx_ut", round1(bx)).put("by_ut", round1(by)).put("bz_ut", round1(bz))
            .put("field_strength_ut", round1(sqrt(bx * bx + by * by + bz * bz)))
        val grav = value("gravity", since) ?: value("accel", since)
        if (grav != null && grav.size >= 3) {
            val r = FloatArray(9)
            if (SensorManager.getRotationMatrix(r, null, grav, mag)) {
                val angles = FloatArray(3)
                SensorManager.getOrientation(r, angles)
                val heading = (Math.toDegrees(angles[0].toDouble()) + 360.0) % 360.0
                val dirs = arrayOf("N", "NE", "E", "SE", "S", "SW", "W", "NW")
                out.put("heading_deg", round1(heading)).put("cardinal", dirs[((heading + 22.5) / 45.0).toInt() % 8])
            }
        }
        return out
    }

    /** JSON for the web app's sensor panel (`/v1/ray/phone/sensors/stream`). */
    fun getLiveDashboardJson(context: Context): String {
        val sm = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        return buildDashboardJson(sm?.let { coreSensors(it) }.orEmpty()).toString()
    }

    private fun buildDashboardJson(sensors: Map<String, Sensor>): JSONObject {
        val nowMs = System.currentTimeMillis()

        val imuObj = JSONObject()
        value("accel")?.takeIf { it.size >= 3 }?.let { a ->
            val mag = sqrt(a[0].toDouble().pow(2) + a[1].toDouble().pow(2) + a[2].toDouble().pow(2))
            imuObj.put("ax", round2(a[0].toDouble())).put("ay", round2(a[1].toDouble())).put("az", round2(a[2].toDouble()))
                .put("g_force", round2(mag / GRAVITY_EARTH))
        }
        value("gyro")?.takeIf { it.size >= 3 }?.let { g ->
            imuObj.put("gx_rads", round2(g[0].toDouble())).put("gy_rads", round2(g[1].toDouble()))
                .put("gz_rads", round2(g[2].toDouble()))
        }
        value("linear")?.takeIf { it.size >= 3 }?.let { l ->
            imuObj.put("lax", round2(l[0].toDouble())).put("lay", round2(l[1].toDouble())).put("laz", round2(l[2].toDouble()))
        }

        val hpa = value("pressure")?.firstOrNull()?.toDouble()
        val envObj = JSONObject().apply {
            if (hpa != null) {
                put("pressure_hpa", round2(hpa))
                if (hpa > 100.0) put("altitude_m", round1(44330.0 * (1.0 - (hpa / 1013.25).pow(1.0 / 5.255))))
            }
            value("front_lux")?.firstOrNull()?.let { put("front_lux", round1(it.toDouble())) }
            value("back_lux")?.firstOrNull()?.let { put("back_lux", round1(it.toDouble())) }
            value("front_cct")?.firstOrNull()?.let { put("front_cct_k", it.roundToInt()) }
            value("back_cct")?.firstOrNull()?.let { put("back_cct_k", it.roundToInt()) }
            value("front_flicker")?.firstOrNull()?.let { put("front_flicker", round1(it.toDouble())) }
            value("back_flicker")?.firstOrNull()?.let { put("flicker_hz", round1(it.toDouble())) }
            value("proximity")?.firstOrNull()?.let { put("proximity_cm", it.toDouble()) }
            value("steps")?.firstOrNull()?.let { put("steps", it.toLong()) }
            value("tof")?.firstOrNull()?.let { put("tof_raw", it.toDouble()) }
        }

        val waveArr = JSONArray()
        synchronized(waveformHistory) { for (pt in waveformHistory) waveArr.put(pt) }

        val sensorsArr = JSONArray()
        for ((key, s) in sensors) {
            val r = latest[key]
            val valsArr = JSONArray()
            r?.values?.take(6)?.forEach { valsArr.put((it.toDouble() * 1000.0).roundToInt() / 1000.0) }
            sensorsArr.put(
                JSONObject()
                    .put("key", key)
                    .put("name", s.name)
                    .put("vendor", s.vendor ?: "")
                    .put("type", s.type)
                    .put("string_type", s.stringType ?: "sensor.${s.type}")
                    .put("wakeup", s.isWakeUpSensor)
                    .put("mode", s.reportingMode)
                    .put("active", r != null)
                    .put("values", valsArr)
            )
        }

        val isIndef = streamEndWallMs == Long.MAX_VALUE
        return JSONObject()
            .put("updated_ms", nowMs)
            .put("streaming", streamingActive)
            .put("is_indefinite", isIndef)
            .put("remaining_sec", if (isIndef) -1 else ((streamEndWallMs - nowMs) / 1000L).coerceAtLeast(0L).toInt())
            .put("stream_id", streamId)
            .put("mode", streamMode)
            .put("samples", streamSampleCount)
            .put("max_g", round2(maxStreamG))
            .put("min_g", round2(minStreamG))
            .put("total_sensor_count", sensors.size)
            .put("active_sensor_count", sensors.keys.count { latest.containsKey(it) })
            .put("level", computeSpiritLevel())
            .put("compass", computeCompass())
            .put("imu", imuObj)
            .put("environment", envObj)
            .put("waveform", waveArr)
            .put("sensors", sensorsArr)
    }

    private fun pushSnapshotToServer(context: Context, payload: JSONObject) {
        val network = NetworkClient.shared
        val bytes = payload.toString().toByteArray(Charsets.UTF_8)
        try {
            val req = network.newAuthenticatedRequestBuilder("/v1/ray/phone/sensors/stream")
                .post(bytes.toRequestBody(JSON_MEDIA))
                .build()
            network.okHttpClient.newCall(req).execute().use { r ->
                if (r.isSuccessful) return
            }
        } catch (_: Throwable) {
        }
        try {
            // fallback for a server without the sensors endpoint
            val rel = "phone-photos/_ray_sensor_stream.json"
            val req = network.newAuthenticatedRequestBuilder(
                "/v1/ray/phone/upload?file=" + URLEncoder.encode(rel, "UTF-8")
            )
                .header("X-Filename", rel)
                .post(bytes.toRequestBody(OCTET_MEDIA))
                .build()
            network.okHttpClient.newCall(req).execute().close()
        } catch (e: Throwable) {
            Log.d(TAG, "Sensor stream push skipped: ${e.message}")
        }
    }

    private fun fmt(v: Float?, pattern: String): String = v?.let { pattern.format(Locale.US, it) } ?: "n/a"

    private fun formatReport(wanted: Map<String, Sensor>, since: Long, durationMs: Int, accelRms: Double?): String {
        val sb = StringBuilder("Phone sensors (sampled $durationMs ms):\n")
        val has = { key: String -> key in wanted }

        if (has("gravity") || has("accel")) {
            val level = computeSpiritLevel(since)
            if (level.optBoolean("available")) {
                sb.append(
                    "Level: %s, tilt %.2f° (pitch %+.2f°, roll %+.2f°), %s; %s\n".format(
                        Locale.US, level.optString("status"), level.optDouble("total_tilt_deg"),
                        level.optDouble("pitch_deg"), level.optDouble("roll_deg"),
                        level.optString("face").replace('_', ' '), level.optString("guidance")
                    )
                )
            }
        }
        if (has("mag")) {
            val c = computeCompass(since)
            if (c.has("heading_deg")) {
                val acc = latest["mag"]?.accuracy ?: SensorManager.SENSOR_STATUS_UNRELIABLE
                val note = if (acc < SensorManager.SENSOR_STATUS_ACCURACY_MEDIUM) " (low accuracy: move the phone in a figure 8)" else ""
                sb.append(
                    "Compass: %.1f° %s magnetic, field %.1f µT%s\n".format(
                        Locale.US, c.optDouble("heading_deg"), c.optString("cardinal"), c.optDouble("field_strength_ut"), note
                    )
                )
            }
        }
        if (has("accel")) {
            val a = value("accel", since)
            if (a != null && a.size >= 3) {
                val g = sqrt(a[0].toDouble().pow(2) + a[1].toDouble().pow(2) + a[2].toDouble().pow(2)) / GRAVITY_EARTH
                // a phone turned smoothly in the hand barely changes |a|: the rotation rate counts too
                val w = value("gyro", since)?.takeIf { it.size >= 3 }
                    ?.let { sqrt(it[0].toDouble().pow(2) + it[1].toDouble().pow(2) + it[2].toDouble().pow(2)) }
                val state = when {
                    accelRms == null -> "unknown"
                    accelRms >= 0.5 || (w ?: 0.0) >= 1.0 -> "moving"
                    accelRms >= 0.05 || (w ?: 0.0) >= 0.05 -> "held or slightly moving"
                    else -> "still"
                }
                sb.append("Motion: %s (vibration %.3f m/s²), %.2f g\n".format(Locale.US, state, accelRms ?: 0.0, g))
            }
        }
        if (has("gyro")) {
            value("gyro", since)?.takeIf { it.size >= 3 }?.let {
                sb.append("Rotation: x=%+.3f, y=%+.3f, z=%+.3f rad/s\n".format(Locale.US, it[0], it[1], it[2]))
            }
        }
        if (has("steps")) {
            value("steps", since)?.firstOrNull()?.let { sb.append("Steps since the phone started: ${it.toLong()}\n") }
        }
        if (has("pressure")) {
            value("pressure", since)?.firstOrNull()?.let { hpa ->
                val alt = 44330.0 * (1.0 - (hpa.toDouble() / 1013.25).pow(1.0 / 5.255))
                sb.append("Pressure: %.2f hPa (about %.0f m by the standard atmosphere)\n".format(Locale.US, hpa, alt))
            }
        }
        if (has("front_lux") || has("back_lux")) {
            sb.append(
                "Light: front %s lux, %s K, flicker %s; back %s lux, %s K, flicker %s\n".format(
                    Locale.US,
                    fmt(value("front_lux", since)?.firstOrNull(), "%.1f"),
                    fmt(value("front_cct", since)?.firstOrNull(), "%.0f"),
                    fmt(value("front_flicker", since)?.firstOrNull(), "%.1f"),
                    fmt(value("back_lux", since)?.firstOrNull(), "%.1f"),
                    fmt(value("back_cct", since)?.firstOrNull(), "%.0f"),
                    fmt(value("back_flicker", since)?.firstOrNull(), "%.1f"),
                )
            )
        }
        if (has("proximity")) {
            latest["proximity"]?.takeIf { it.updatedWallMs >= since }?.let { r ->
                val v = r.values.firstOrNull() ?: return@let
                val near = v < r.sensor.maximumRange
                sb.append("Proximity: %.1f cm (%s)\n".format(Locale.US, v, if (near) "something close to the screen" else "nothing close"))
            }
        }
        if (has("tof")) {
            value("tof", since)?.let { sb.append("Laser distance (raw values): ${it.take(4).joinToString(", ")}\n") }
        }
        val silent = wanted.keys.filter { value(it, since) == null }
        if (silent.isNotEmpty()) sb.append("No reading in the window: ${silent.joinToString(", ")}\n")
        return sb.toString().trimEnd()
    }

    private fun formatStreamSummary(state: String, durationSec: Int): String {
        val sb = StringBuilder("Phone sensor stream ($state, mode=$streamMode, id=${streamId.ifEmpty { "none" }})\n")
        sb.append("Samples: $streamSampleCount (duration: ${durationSec}s)\n")
        sb.append("G-force range: %.2f to %.2f g\n".format(Locale.US, minStreamG, maxStreamG))
        val level = computeSpiritLevel()
        if (level.optBoolean("available")) {
            sb.append(
                "Level: %s (tilt %.2f°, pitch %+.2f°, roll %+.2f°; %s)".format(
                    Locale.US, level.optString("status"), level.optDouble("total_tilt_deg"),
                    level.optDouble("pitch_deg"), level.optDouble("roll_deg"), level.optString("guidance")
                )
            )
        }
        return sb.toString().trimEnd()
    }
}
