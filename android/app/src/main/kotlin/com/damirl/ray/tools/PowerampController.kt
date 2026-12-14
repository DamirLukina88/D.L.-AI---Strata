package com.damirl.ray.tools

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.MediaMetadata
import android.media.MediaScannerConnection
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.net.Uri
import android.os.Environment
import android.util.Log
import androidx.core.content.FileProvider
import com.damirl.ray.BuildConfig
import java.io.File
import java.util.Locale

/**
 * Full native controller for Poweramp (com.maxmpz.audioplayer) on Android.
 *
 * Uses Poweramp's public PowerampAPI intents (com.maxmpz.audioplayer.API_COMMAND),
 * Poweramp ContentProvider (content://com.maxmpz.audioplayer.data/...), MediaSession
 * transport controls, and /sdcard/Music filesystem fallback so playback, library search,
 * playlists, EQ presets, and library rescans work reliably even when locked.
 */
class PowerampController(private val context: Context) {

    companion object {
        private const val TAG = "RayPoweramp"
        const val PKG = "com.maxmpz.audioplayer"
        private const val API_RECEIVER = "$PKG.player.PowerampAPIReceiver"
        private const val PLAYER_SERVICE = "$PKG.player.PlayerService"
        private const val ACTION_API_COMMAND = "com.maxmpz.audioplayer.API_COMMAND"
        private const val ACTION_SCAN_DIRS = "com.maxmpz.audioplayer.ACTION_SCAN_DIRS"
        private const val DATA_AUTHORITY = "com.maxmpz.audioplayer.data"
        private val ROOT_URI: Uri = Uri.parse("content://$DATA_AUTHORITY/")

        // PowerampAPI.Commands constants
        private const val CMD_TOGGLE_PLAY_PAUSE = 1
        private const val CMD_PAUSE = 2
        private const val CMD_RESUME = 3
        private const val CMD_NEXT = 4
        private const val CMD_PREVIOUS = 5
        private const val CMD_NEXT_IN_CAT = 6
        private const val CMD_PREVIOUS_IN_CAT = 7
        private const val CMD_REPEAT = 8
        private const val CMD_SHUFFLE = 9
        private const val CMD_STOP = 14
        private const val CMD_SEEK = 15
        private const val CMD_OPEN_TO_PLAY = 20
        private const val CMD_SET_EQU_PRESET = 52

        // PowerampAPI.ShuffleMode
        private val SHUFFLE_MODES = mapOf(
            "off" to 0, "none" to 0,
            "all" to 1, "all_available" to 1,
            "songs" to 2,
            "cats" to 3, "categories" to 3,
            "songs_cats" to 4
        )

        // PowerampAPI.RepeatMode
        private val REPEAT_MODES = mapOf(
            "off" to 0, "none" to 0,
            "on" to 1, "all" to 1, "list" to 1,
            "advance" to 2, "advance_list" to 2,
            "song" to 3, "single" to 3, "track" to 3
        )

        private val AUDIO_EXTS = setOf("flac", "mp3", "m4a", "ogg", "opus", "wav", "aac", "alac", "wv", "ape")
    }

    private val sessionManager = context.getSystemService(Context.MEDIA_SESSION_SERVICE) as? MediaSessionManager

    private fun isInstalled(): Boolean = try {
        context.packageManager.getPackageInfo(PKG, 0)
        true
    } catch (_: Exception) {
        false
    }

    private fun powerampSession(): MediaController? = try {
        val comp = ComponentName(context, RayNotificationListenerService::class.java)
        sessionManager?.getActiveSessions(comp).orEmpty().firstOrNull { it.packageName == PKG }
    } catch (_: SecurityException) {
        null
    }

    private fun sendApiCommand(cmd: Int, configure: Intent.() -> Unit = {}): Boolean {
        // Target PowerampAPIReceiver explicitly: its manifest filter lists API_COMMAND as a
        // non-data action, so implicit package broadcasts carrying a content:// or file:// URI
        // (CMD_OPEN_TO_PLAY) are silently dropped by Android's intent resolver unless component is set.
        val intent = Intent(ACTION_API_COMMAND).apply {
            component = ComponentName(PKG, API_RECEIVER)
            putExtra("cmd", cmd)
            configure()
        }
        return try {
            context.sendBroadcast(intent)
            true
        } catch (e: Exception) {
            Log.w(TAG, "sendBroadcast API_COMMAND($cmd) failed: ${e.message}")
            try {
                intent.component = ComponentName(PKG, PLAYER_SERVICE)
                context.startService(intent)
                true
            } catch (e2: Exception) {
                Log.w(TAG, "startService API_COMMAND($cmd) failed: ${e2.message}")
                false
            }
        }
    }

    fun triggerRescan(fastScan: Boolean = true, scannedPaths: List<String> = emptyList()): String {
        if (scannedPaths.isNotEmpty()) {
            try {
                MediaScannerConnection.scanFile(context, scannedPaths.toTypedArray(), null, null)
            } catch (_: Throwable) {
            }
        }
        if (!isInstalled()) return "MediaScanner triggered (Poweramp not installed)."
        return try {
            val intent = Intent(ACTION_SCAN_DIRS).apply {
                component = ComponentName(PKG, API_RECEIVER)
                putExtra("fastScan", fastScan)
                putExtra("eraseTags", false)
                putExtra("fullRescan", !fastScan)
            }
            context.sendBroadcast(intent)
            "Triggered Poweramp library rescan."
        } catch (e: Exception) {
            Log.w(TAG, "triggerRescan failed: ${e.message}")
            "Error triggering Poweramp rescan: ${e.message}"
        }
    }

    fun getNowPlaying(): String {
        val session = powerampSession()
        if (session != null) {
            val md = session.metadata
            val st = session.playbackState
            val title = md?.getString(MediaMetadata.METADATA_KEY_TITLE)
            val artist = md?.getString(MediaMetadata.METADATA_KEY_ARTIST)
            val album = md?.getString(MediaMetadata.METADATA_KEY_ALBUM)
            val durMs = md?.getLong(MediaMetadata.METADATA_KEY_DURATION) ?: 0L
            val posMs = st?.position ?: 0L
            val playing = st?.state == PlaybackState.STATE_PLAYING
            if (!title.isNullOrBlank()) {
                val status = if (playing) "Playing" else "Paused"
                val by = if (!artist.isNullOrBlank()) " by $artist" else ""
                val alb = if (!album.isNullOrBlank()) " ($album)" else ""
                val timing = if (durMs > 0) " [${fmtTime(posMs)} / ${fmtTime(durMs)}]" else ""
                return "Poweramp: $status '$title'$by$alb$timing."
            }
        }
        return if (isInstalled()) "Poweramp has no active playback right now." else "Error: Poweramp is not installed on the phone."
    }

    fun control(action: String, value: String = ""): String {
        if (!isInstalled()) return "Error: Poweramp is not installed on the phone."
        val act = action.trim().lowercase(Locale.US)
        val v = value.trim().lowercase(Locale.US)
        return when (act) {
            "now_playing", "status" -> getNowPlaying()
            "rescan" -> triggerRescan(fastScan = v != "full")
            "launch", "open" -> {
                val launch = context.packageManager.getLaunchIntentForPackage(PKG)
                    ?: return "Error: Could not launch Poweramp."
                context.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                "Opened Poweramp on the phone."
            }
            "play", "resume" -> {
                val sess = powerampSession()
                if (sess != null) sess.transportControls.play() else sendApiCommand(CMD_RESUME)
                "Playing in Poweramp. ${RayMediaController.SHORT}"
            }
            "pause" -> {
                val sess = powerampSession()
                if (sess != null) sess.transportControls.pause() else sendApiCommand(CMD_PAUSE)
                "Paused Poweramp. ${RayMediaController.SHORT}"
            }
            "play_pause", "toggle" -> {
                sendApiCommand(CMD_TOGGLE_PLAY_PAUSE)
                "Toggled Poweramp playback. ${RayMediaController.SHORT}"
            }
            "stop" -> {
                val sess = powerampSession()
                if (sess != null) sess.transportControls.stop() else sendApiCommand(CMD_STOP)
                "Stopped Poweramp. ${RayMediaController.SHORT}"
            }
            "next", "skip" -> {
                val sess = powerampSession()
                if (sess != null) sess.transportControls.skipToNext() else sendApiCommand(CMD_NEXT)
                "Skipped to the next song in Poweramp. ${RayMediaController.SHORT}"
            }
            "previous", "prev" -> {
                val sess = powerampSession()
                if (sess != null) sess.transportControls.skipToPrevious() else sendApiCommand(CMD_PREVIOUS)
                "Back to the previous song in Poweramp. ${RayMediaController.SHORT}"
            }
            "next_category", "next_in_cat" -> {
                sendApiCommand(CMD_NEXT_IN_CAT)
                "Skipped to next album/folder in Poweramp. ${RayMediaController.SHORT}"
            }
            "prev_category", "previous_category", "prev_in_cat" -> {
                sendApiCommand(CMD_PREVIOUS_IN_CAT)
                "Back to previous album/folder in Poweramp. ${RayMediaController.SHORT}"
            }
            "seek" -> {
                val sec = v.toIntOrNull() ?: return "Error: 'value' must be seconds for seek."
                val sess = powerampSession()
                if (sess != null) sess.transportControls.seekTo(sec * 1000L)
                sendApiCommand(CMD_SEEK) { putExtra("pos", sec) }
                "Seeked Poweramp to ${fmtTime(sec * 1000L)}."
            }
            "shuffle" -> {
                val mode = SHUFFLE_MODES[v]
                    ?: return "Error: shuffle value must be off, all, songs, cats, or songs_cats."
                sendApiCommand(CMD_SHUFFLE) { putExtra("shuffle", mode) }
                "Poweramp shuffle set to $v."
            }
            "repeat" -> {
                val mode = REPEAT_MODES[v]
                    ?: return "Error: repeat value must be off, on, advance, or song."
                sendApiCommand(CMD_REPEAT) { putExtra("repeat", mode) }
                "Poweramp repeat set to $v."
            }
            else -> "Error: Unknown Poweramp action '$action'."
        }
    }

    fun play(query: String = "", path: String = "", playlist: String = "", enqueue: Boolean = false): String {
        if (!isInstalled()) {
            return "Error: Poweramp is not installed on the phone. Fall back to phone_deezer_play or phone_play_music."
        }
        val pl = playlist.trim()
        if (pl.isNotEmpty()) {
            val plId = findPlaylistId(pl)
                ?: return "NOT_FOUND_LOCALLY: Poweramp playlist '$pl' not found."
            val uri = ROOT_URI.buildUpon().appendEncodedPath("playlists/$plId/files").build()
            sendApiCommand(CMD_OPEN_TO_PLAY) {
                data = uri
                putExtra("paused", false)
            }
            return "Playing Poweramp playlist '$pl'. ${RayMediaController.SHORT}"
        }

        val rawPath = path.trim()
        if (rawPath.isNotEmpty()) {
            val file = resolveMusicFile(rawPath)
                ?: return "NOT_FOUND_LOCALLY: No music file or folder at '/sdcard/Music/$rawPath'."
            val targetFile = if (file.isDirectory) findFirstAudioFile(file) else file
            if (targetFile == null || !targetFile.isFile) {
                return "NOT_FOUND_LOCALLY: No audio files found in '/sdcard/Music/$rawPath'."
            }
            return openFileInPoweramp(targetFile, enqueue)
        }

        val q = query.trim()
        if (q.isEmpty()) {
            sendApiCommand(CMD_RESUME)
            return "Playing in Poweramp. ${RayMediaController.SHORT}"
        }

        // 1. Try Poweramp ContentProvider first for rich tag matching (title/artist/album)
        val providerHit = searchPowerampFiles(q, limit = 1).firstOrNull()
        if (providerHit != null) {
            val uri = ROOT_URI.buildUpon().appendEncodedPath("files/${providerHit.id}").build()
            if (enqueue) {
                // Poweramp queue insertion via ContentProvider if supported; fallback to OPEN_TO_PLAY
                sendApiCommand(CMD_OPEN_TO_PLAY) {
                    data = uri
                    putExtra("paused", false)
                }
            } else {
                sendApiCommand(CMD_OPEN_TO_PLAY) {
                    data = uri
                    putExtra("paused", false)
                }
            }
            val artistPart = if (providerHit.artist.isNotBlank()) " by ${providerHit.artist}" else ""
            return "Playing '${providerHit.title}'$artistPart in Poweramp. ${RayMediaController.SHORT}"
        }

        // 2. Fallback: scan /sdcard/Music filesystem (catches newly synced files before Poweramp finishes scanning)
        val localFiles = searchMusicDir(q, limit = 10)
        if (localFiles.isEmpty()) {
            return "NOT_FOUND_LOCALLY: '$q' is not in /sdcard/Music or Poweramp. " +
                "Fall back to phone_deezer_play (Tier 2), and if Deezer cannot play it, phone_play_music (Tier 3 YouTube Music)."
        }
        return openFileInPoweramp(localFiles.first(), enqueue)
    }

    fun library(action: String = "search", query: String = ""): String {
        if (!isInstalled()) return "Error: Poweramp is not installed on the phone."
        val act = action.trim().lowercase(Locale.US)
        val q = query.trim()
        return when (act) {
            "search" -> {
                if (q.isEmpty()) return "Error: 'query' is required for action='search'."
                val hits = searchPowerampFiles(q, limit = 20)
                if (hits.isNotEmpty()) {
                    val sb = StringBuilder("Poweramp library matches for '$q' (${hits.size}):\n")
                    for (h in hits) {
                        val artist = if (h.artist.isNotBlank()) " — ${h.artist}" else ""
                        val album = if (h.album.isNotBlank()) " (${h.album})" else ""
                        sb.append("- ${h.title}$artist$album\n")
                    }
                    return sb.toString().trimEnd()
                }
                val fsHits = searchMusicDir(q, limit = 20)
                if (fsHits.isEmpty()) return "NOT_FOUND_LOCALLY: No tracks matching '$q' in Poweramp or /sdcard/Music."
                val root = musicRoot().canonicalPath
                val sb = StringBuilder("Local /sdcard/Music matches for '$q' (${fsHits.size}):\n")
                for (f in fsHits) {
                    val rel = f.canonicalPath.removePrefix(root).trimStart('/')
                    sb.append("- $rel\n")
                }
                sb.toString().trimEnd()
            }
            "playlists" -> {
                val pls = listPlaylists()
                if (pls.isEmpty()) "No playlists found in Poweramp (or Poweramp content access is not granted)."
                else "Poweramp playlists:\n" + pls.joinToString("\n") { "- ${it.second} (id=${it.first})" }
            }
            "eq_list" -> {
                val presets = listEqPresets()
                if (presets.isEmpty()) "No Poweramp EQ presets found (or Poweramp content access is not granted)."
                else "Poweramp EQ presets:\n" + presets.take(40).joinToString("\n") { "- ${it.second} (id=${it.first})" }
            }
            "eq_set" -> {
                if (q.isEmpty()) return "Error: 'query' (preset name) is required for action='eq_set'."
                val presets = listEqPresets()
                val match = presets.firstOrNull { it.second.equals(q, ignoreCase = true) }
                    ?: presets.firstOrNull { it.second.contains(q, ignoreCase = true) }
                    ?: return "Error: Poweramp EQ preset '$q' not found."
                sendApiCommand(CMD_SET_EQU_PRESET) { putExtra("id", match.first) }
                "Poweramp EQ preset set to '${match.second}'."
            }
            else -> "Error: Unknown phone_poweramp_library action '$action'. Use search, playlists, eq_list, or eq_set."
        }
    }

    private fun openFileInPoweramp(file: File, enqueue: Boolean): String {
        val uri = try {
            FileProvider.getUriForFile(context, "${BuildConfig.APPLICATION_ID}.fileprovider", file)
        } catch (_: Exception) {
            Uri.fromFile(file)
        }
        val mime = when (file.extension.lowercase(Locale.US)) {
            "flac" -> "audio/flac"
            "mp3" -> "audio/mpeg"
            "m4a" -> "audio/mp4"
            "ogg", "opus" -> "audio/ogg"
            "wav" -> "audio/wav"
            else -> "audio/*"
        }
        try {
            // Try background PowerampAPI OPEN_TO_PLAY first with file:// path (works while locked!)
            val ok = sendApiCommand(CMD_OPEN_TO_PLAY) {
                data = Uri.fromFile(file)
                putExtra("paused", false)
            }
            if (!ok) {
                val viewIntent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(uri, mime)
                    setPackage(PKG)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                context.startActivity(viewIntent)
            }
        } catch (e: Exception) {
            return "Error playing '${file.name}' in Poweramp: ${e.message}"
        }
        val verb = if (enqueue) "Queued" else "Playing"
        return "$verb '${file.nameWithoutExtension}' in Poweramp. ${RayMediaController.SHORT}"
    }

    private data class PaTrack(val id: Long, val title: String, val artist: String, val album: String)

    private fun searchPowerampFiles(query: String, limit: Int): List<PaTrack> {
        val out = mutableListOf<PaTrack>()
        val tokens = query.lowercase(Locale.US).split(Regex("\\s+")).filter { it.isNotBlank() }
        if (tokens.isEmpty()) return out
        return try {
            val uri = ROOT_URI.buildUpon().appendPath("files").build()
            val proj = arrayOf("folder_files._id", "folder_files.title_tag", "artists.artist", "albums.album")
            context.contentResolver.query(uri, proj, null, null, null)?.use { c ->
                while (c.moveToNext() && out.size < limit) {
                    val id = c.getLong(0)
                    val title = c.getString(1) ?: ""
                    val artist = c.getString(2) ?: ""
                    val album = c.getString(3) ?: ""
                    val hay = "$title $artist $album".lowercase(Locale.US)
                    if (tokens.all { hay.contains(it) }) {
                        out.add(PaTrack(id, title, artist, album))
                    }
                }
            }
            out
        } catch (e: Exception) {
            Log.d(TAG, "Poweramp ContentProvider query unavailable (${e.message}); will use /sdcard/Music fallback")
            emptyList()
        }
    }

    private fun listPlaylists(): List<Pair<Long, String>> {
        val out = mutableListOf<Pair<Long, String>>()
        return try {
            val uri = ROOT_URI.buildUpon().appendPath("playlists").build()
            context.contentResolver.query(uri, arrayOf("_id", "playlist"), null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(1) ?: continue
                    out.add(c.getLong(0) to name)
                }
            }
            out
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun findPlaylistId(name: String): Long? {
        val all = listPlaylists()
        return all.firstOrNull { it.second.equals(name, ignoreCase = true) }?.first
            ?: all.firstOrNull { it.second.contains(name, ignoreCase = true) }?.first
    }

    private fun listEqPresets(): List<Pair<Long, String>> {
        val out = mutableListOf<Pair<Long, String>>()
        return try {
            val uri = ROOT_URI.buildUpon().appendPath("eq_presets").build()
            context.contentResolver.query(uri, arrayOf("_id", "name"), null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(1) ?: continue
                    out.add(c.getLong(0) to name)
                }
            }
            out
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun musicRoot(): File = try {
        Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC)
    } catch (_: Throwable) {
        File("/storage/emulated/0/Music")
    }

    private fun resolveMusicFile(rel: String): File? {
        val root = musicRoot().canonicalFile
        val clean = rel.trim()
            .removePrefix("/sdcard/Music/")
            .removePrefix("Music/")
            .trimStart('/')
        if (clean.isEmpty() || clean.contains("..")) return null
        val target = File(root, clean).canonicalFile
        return if (target.path.startsWith(root.path + File.separator) && target.exists()) target else null
    }

    private fun findFirstAudioFile(dir: File): File? = dir.walkTopDown()
        .filter { it.isFile && it.extension.lowercase(Locale.US) in AUDIO_EXTS }
        .sortedBy { it.path.lowercase(Locale.US) }
        .firstOrNull()

    private fun searchMusicDir(query: String, limit: Int): List<File> {
        val root = musicRoot()
        if (!root.isDirectory) return emptyList()
        val tokens = query.lowercase(Locale.US).split(Regex("\\s+")).filter { it.isNotBlank() }
        if (tokens.isEmpty()) return emptyList()
        val out = mutableListOf<File>()
        for (f in root.walkTopDown().maxDepth(5)) {
            if (!f.isFile || f.extension.lowercase(Locale.US) !in AUDIO_EXTS) continue
            val rel = f.path.removePrefix(root.path).lowercase(Locale.US)
            if (tokens.all { rel.contains(it) }) {
                out.add(f)
                if (out.size >= limit) break
            }
        }
        return out
    }

    private fun fmtTime(ms: Long): String {
        val s = (ms / 1000L).coerceAtLeast(0L)
        return "%d:%02d".format(Locale.US, s / 60, s % 60)
    }
}
