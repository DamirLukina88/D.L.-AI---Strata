package com.damirl.ray.tools

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.net.Uri
import android.os.SystemClock
import android.util.Log
import com.damirl.ray.audio.AudioPlaybackService

/**
 * Tier 2 phone playback fallback: opens a Deezer deep-link (deezer://www.deezer.com/...)
 * in the Deezer Android app (deezer.android.app) and verifies/nudges playback via MediaSession.
 */
class DeezerPhoneController(private val context: Context) {

    companion object {
        private const val TAG = "RayDeezerPhone"
        const val PKG = "deezer.android.app"
    }

    private val sessionManager = context.getSystemService(Context.MEDIA_SESSION_SERVICE) as? MediaSessionManager

    private fun isInstalled(): Boolean = try {
        context.packageManager.getPackageInfo(PKG, 0)
        true
    } catch (_: Exception) {
        false
    }

    private fun deezerSession(): MediaController? = try {
        val comp = ComponentName(context, RayNotificationListenerService::class.java)
        sessionManager?.getActiveSessions(comp).orEmpty().firstOrNull { it.packageName == PKG }
    } catch (_: SecurityException) {
        null
    }

    fun playUrl(url: String): String {
        if (!isInstalled()) {
            return "Error: Deezer app is not installed on the phone. Fall back to phone_play_music (YouTube Music)."
        }
        val clean = url.trim()
        if (!clean.startsWith("deezer://", ignoreCase = true) &&
            !clean.startsWith("https://www.deezer.com/", ignoreCase = true) &&
            !clean.startsWith("https://deezer.com/", ignoreCase = true)
        ) {
            return "Error: Only deezer:// or deezer.com links can be played in Deezer."
        }

        return try {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(clean)).apply {
                setPackage(PKG)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            Thread({ nudgeAfterSpeech() }, "RayDeezerStart").start()
            "Started in Deezer."
        } catch (e: Exception) {
            Log.e(TAG, "Failed to open Deezer link $clean", e)
            "Error: Deezer could not open '$clean' (${e.message}). Fall back to phone_play_music (YouTube Music)."
        }
    }

    private fun nudgeAfterSpeech() {
        val speaking = AudioPlaybackService.isSpeakingState
        val endWait = SystemClock.uptimeMillis() + 15_000L
        while (speaking.value && SystemClock.uptimeMillis() < endWait) {
            Thread.sleep(150)
        }
        Thread.sleep(1_200)
        val sess = deezerSession() ?: return
        if (sess.playbackState?.state != PlaybackState.STATE_PLAYING) {
            try {
                sess.transportControls.play()
            } catch (_: Exception) {
            }
        }
    }
}
