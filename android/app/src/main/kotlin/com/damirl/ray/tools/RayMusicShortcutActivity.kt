package com.damirl.ray.tools

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.util.Log

/**
 * The app icon's "Music" shortcut (res/xml/shortcuts.xml): Ray's lock-screen music player without asking Ray.
 *
 * Plays the Liked songs, what Ray plays for "play music", through the same [RayMusicActivity.open] his
 * phone_play_music tool uses.  When the player is already open it is only brought to the front, so the song that plays
 * is not started again.  No window of its own (Theme.NoDisplay): it finishes before it is drawn.
 */
class RayMusicShortcutActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (RayMusicActivity.isActive()) {
            // no URL: RayMusicActivity.handleIntent loads nothing, the player just comes to the front
            startActivity(Intent(this, RayMusicActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
            Log.d(TAG, "player already open: brought to the front")
        } else {
            Log.d(TAG, "opening the player on the Liked songs: ${RayMusicActivity.open(this, RayMediaController.LIKED_SONGS)}")
        }
        finish()
    }

    private companion object {
        const val TAG = "RayMusicShortcut"
    }
}
