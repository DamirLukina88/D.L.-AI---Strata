package com.damirl.ray.assistant

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import com.damirl.ray.audio.VoiceTrace

// A Bluetooth headset's voice button reaches Ray as VOICE_COMMAND, which the Bluetooth app starts without naming an
// app.  If another app holds an "always open with" default for it, Android starts that app and never asks Ray: on
// 2026-11-26 the Google app (a privileged system app, so it may save such a default itself) took VOICE_COMMAND after
// it updated, and its hands-free screen only opened the default-assistant settings.  Neither adb (no
// SET_PREFERRED_APPLICATIONS for the shell) nor HyperOS's "Clear defaults" removed it.
//
// What a normal app can do: Android drops a saved default once the set of apps that answer the intent has changed.
// The manifest has two aliases of RayAssistTrampolineActivity with the headset filters (HeadsetVoiceA, HeadsetVoiceB),
// exactly one on; when another app holds the route, Ray switches to the other alias, and the next press shows the
// "open with" picker, where Ray + "Always" keeps it.
object HeadsetRoute {
    private const val TAG = "RayHeadsetRoute"
    private const val ALIAS_A = "com.damirl.ray.assistant.HeadsetVoiceA"
    private const val ALIAS_B = "com.damirl.ray.assistant.HeadsetVoiceB"
    private val ACTIONS = listOf(Intent.ACTION_VOICE_COMMAND, "android.speech.action.VOICE_SEARCH_HANDS_FREE")

    /** The app ("package/class") that holds the route instead of Ray, or null: [resolved] is what Android would start
     *  without asking, [candidates] every app that answers.  The "open with" picker is not among the candidates,
     *  so it never counts as taken. */
    fun takenBy(resolved: String?, candidates: List<String>, ownPackage: String): String? =
        resolved?.takeIf { it.substringBefore('/') != ownPackage && it in candidates }

    /** The alias to switch on, given whether HeadsetVoiceA is on now. */
    fun nextAlias(aliasAOn: Boolean): String = if (aliasAOn) ALIAS_B else ALIAS_A

    /** Checks the route and switches aliases if another app holds it; off the main thread. */
    fun repairAsync(context: Context) {
        val app = context.applicationContext
        Thread({ try { repair(app) } catch (e: Exception) { Log.w(TAG, "route check failed", e) } }, "HeadsetRoute").start()
    }

    @Synchronized
    fun repair(context: Context) {
        val pm = context.packageManager
        val taken = ACTIONS.firstNotNullOfOrNull { holder(pm, it, context.packageName) } ?: return
        val aOn = isOn(pm, ComponentName(context.packageName, ALIAS_A), defaultOn = true)
        val on = nextAlias(aOn)
        val off = if (on == ALIAS_A) ALIAS_B else ALIAS_A
        // the new one first, so something of Ray's answers at every moment
        pm.setComponentEnabledSetting(ComponentName(context.packageName, on),
            PackageManager.COMPONENT_ENABLED_STATE_ENABLED, PackageManager.DONT_KILL_APP)
        pm.setComponentEnabledSetting(ComponentName(context.packageName, off),
            PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP)
        val after = ACTIONS.firstNotNullOfOrNull { holder(pm, it, context.packageName) }
        Log.i(TAG, "headset route was held by $taken; switched to ${on.substringAfterLast('.')}; held now by ${after ?: "nobody"}")
        VoiceTrace.init(context)
        VoiceTrace.event("headset_route", "held_by" to taken, "alias" to on.substringAfterLast('.'), "after" to after)
    }

    private fun holder(pm: PackageManager, action: String, ownPackage: String): String? {
        val intent = Intent(action).addCategory(Intent.CATEGORY_DEFAULT)
        val resolved = pm.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo
            ?.let { "${it.packageName}/${it.name}" }
        val candidates = pm.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY)
            .map { "${it.activityInfo.packageName}/${it.activityInfo.name}" }
        return takenBy(resolved, candidates, ownPackage)
    }

    private fun isOn(pm: PackageManager, component: ComponentName, defaultOn: Boolean): Boolean =
        when (pm.getComponentEnabledSetting(component)) {
            PackageManager.COMPONENT_ENABLED_STATE_ENABLED -> true
            PackageManager.COMPONENT_ENABLED_STATE_DEFAULT -> defaultOn
            else -> false
        }
}
