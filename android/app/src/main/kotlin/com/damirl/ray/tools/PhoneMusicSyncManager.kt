package com.damirl.ray.tools

import android.content.Context
import android.os.Environment
import android.util.Log
import com.damirl.ray.network.NetworkClient
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.URLEncoder
import java.util.Locale

/**
 * Dedicated manager for /sdcard/Music on the smartphone (`phone_music_files`).
 *
 * Streams arbitrarily large FLAC/MP3 files directly from the PC server's
 * `/v1/ray/music/stream?file=...` endpoint to disk in 64 KB chunks (no OOM limit),
 * supports delta manifests, listing/searching/moving/deleting inside /sdcard/Music,
 * and triggers MediaScanner + Poweramp rescan automatically after any change.
 */
class PhoneMusicSyncManager(private val context: Context) {

    companion object {
        private const val TAG = "RayMusicSync"
        private val AUDIO_EXTS = setOf("flac", "mp3", "m4a", "ogg", "opus", "wav", "aac")
        private const val CHUNK_SIZE = 64 * 1024
    }

    private val poweramp by lazy { PowerampController(context) }

    private fun musicRoot(): File = try {
        Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC)
    } catch (_: Throwable) {
        File("/storage/emulated/0/Music")
    }

    private fun resolveUnderMusic(rawPath: String, allowRoot: Boolean = false): File? {
        val root = musicRoot().canonicalFile
        root.mkdirs()
        val clean = rawPath.trim()
            .replace("\\", "/")
            .removePrefix("/sdcard/Music/")
            .removePrefix("/storage/emulated/0/Music/")
            .removePrefix("Music/")
            .trimStart('/')
        if (clean.isEmpty()) return if (allowRoot) root else null
        if (clean.contains('\u0000') || clean.split('/').any { it == ".." || it.startsWith(".") }) return null
        val target = try {
            File(root, clean).canonicalFile
        } catch (_: Throwable) {
            return null
        }
        return if (target.path == root.path) {
            if (allowRoot) root else null
        } else if (target.path.startsWith(root.path + File.separator)) {
            target
        } else {
            null
        }
    }

    fun execute(
        action: String = "list",
        path: String = "",
        dest: String = "",
        pattern: String = "",
        files: JSONArray? = null,
        overwrite: Boolean = false
    ): String {
        val act = action.trim().lowercase(Locale.US)
        return when (act) {
            "list", "ls" -> listDir(path)
            "search", "find" -> search(path, pattern.ifBlank { path })
            "manifest" -> buildManifest()
            "sync_from_pc", "sync" -> syncFromPc(files, path, overwrite)
            "mkdir" -> makeDir(path)
            "move", "mv", "rename" -> moveItem(path, dest)
            "delete", "rm" -> deleteItem(path)
            else -> "Error: Unknown phone_music_files action '$action'. Use list, search, sync_from_pc, manifest, move, mkdir, or delete."
        }
    }

    private fun listDir(rawPath: String): String {
        val dir = resolveUnderMusic(rawPath, allowRoot = true)
            ?: return "Error: Invalid path under /sdcard/Music: '$rawPath'."
        if (!dir.exists()) return "Error: '/sdcard/Music/$rawPath' does not exist."
        if (dir.isFile) return "Music file: ${relPath(dir)} (${fmtSize(dir.length())})"
        val kids = dir.listFiles()?.filter { !it.name.startsWith(".") }
            ?.sortedWith(compareBy<File> { !it.isDirectory }.thenBy { it.name.lowercase(Locale.US) })
            ?: return "Error: Could not list /sdcard/Music (check All Files Access permission)."
        if (kids.isEmpty()) return "Phone music folder '${relDisplay(dir)}' is empty."
        val sb = StringBuilder("Phone music '${relDisplay(dir)}' (${kids.size} items):\n")
        for (f in kids.take(80)) {
            if (f.isDirectory) {
                val n = f.walkTopDown().count { it.isFile && it.extension.lowercase(Locale.US) in AUDIO_EXTS }
                sb.append("  [DIR]  ${f.name}/ ($n audio files)\n")
            } else if (f.extension.lowercase(Locale.US) in AUDIO_EXTS) {
                sb.append("  [FILE] ${f.name} (${fmtSize(f.length())})\n")
            }
        }
        if (kids.size > 80) sb.append("  ... and ${kids.size - 80} more items.\n")
        return sb.toString().trimEnd()
    }

    private fun search(rawPath: String, query: String): String {
        val q = query.trim().lowercase(Locale.US)
        if (q.isEmpty()) return "Error: 'pattern' is required for action='search'."
        val start = resolveUnderMusic(rawPath, allowRoot = true) ?: return "Error: Invalid search path."
        val hits = mutableListOf<File>()
        for (f in start.walkTopDown().maxDepth(5)) {
            if (!f.isFile || f.extension.lowercase(Locale.US) !in AUDIO_EXTS) continue
            if (relPath(f).lowercase(Locale.US).contains(q)) {
                hits.add(f)
                if (hits.size >= 50) break
            }
        }
        if (hits.isEmpty()) return "No phone music files matching '$query' in /sdcard/Music."
        return "Phone /sdcard/Music matches (${hits.size}):\n" +
            hits.joinToString("\n") { "- ${relPath(it)} (${fmtSize(it.length())})" }
    }

    private fun buildManifest(): String {
        val root = musicRoot().canonicalFile
        root.mkdirs()
        val filesObj = JSONObject()
        for (f in root.walkTopDown().maxDepth(6)) {
            if (!f.isFile || f.extension.lowercase(Locale.US) !in AUDIO_EXTS) continue
            val rel = relPath(f)
            if (rel.isNotEmpty() && !rel.startsWith(".")) {
                filesObj.put(rel, f.length())
            }
        }
        return JSONObject().apply {
            put("root", "/sdcard/Music")
            put("files", filesObj)
        }.toString()
    }

    private fun syncFromPc(filesArr: JSONArray?, singlePath: String, overwrite: Boolean): String {
        val relList = mutableListOf<String>()
        if (filesArr != null) {
            for (i in 0 until filesArr.length()) {
                val s = filesArr.optString(i, "").trim()
                if (s.isNotEmpty()) relList.add(s)
            }
        }
        if (relList.isEmpty() && singlePath.isNotBlank()) relList.add(singlePath.trim())
        if (relList.isEmpty()) return "Error: 'files' list is required for action='sync_from_pc'."

        val network = NetworkClient.shared
        val syncedPaths = mutableListOf<String>()
        var skipped = 0
        val errors = mutableListOf<String>()

        for (rel in relList) {
            val dest = resolveUnderMusic(rel, allowRoot = false)
            if (dest == null) {
                errors.add("$rel (invalid path)")
                continue
            }
            if (dest.exists() && !overwrite) {
                skipped++
                continue
            }
            try {
                val encoded = URLEncoder.encode(rel, "UTF-8")
                val req = network.newAuthenticatedRequestBuilder("/v1/ray/music/stream?file=$encoded").get().build()
                network.okHttpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        errors.add("$rel (HTTP ${resp.code})")
                        return@use
                    }
                    val body = resp.body
                    if (body == null) {
                        errors.add("$rel (empty body)")
                        return@use
                    }
                    dest.parentFile?.mkdirs()
                    val part = File(dest.parentFile, ".${dest.name}.part")
                    try {
                        body.byteStream().use { input ->
                            FileOutputStream(part).use { out ->
                                val buf = ByteArray(CHUNK_SIZE)
                                while (true) {
                                    val n = input.read(buf)
                                    if (n < 0) break
                                    out.write(buf, 0, n)
                                }
                                out.flush()
                            }
                        }
                        if (dest.exists()) dest.delete()
                        if (!part.renameTo(dest)) {
                            part.copyTo(dest, overwrite = true)
                            part.delete()
                        }
                        syncedPaths.add(dest.absolutePath)
                    } catch (e: Exception) {
                        part.delete()
                        throw e
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "sync failed for $rel: ${e.message}")
                errors.add("$rel (${e.message})")
            }
        }

        if (syncedPaths.isNotEmpty()) {
            poweramp.triggerRescan(fastScan = true, scannedPaths = syncedPaths)
        }
        if (errors.isNotEmpty() && syncedPaths.isEmpty()) {
            return "Error syncing music to phone: ${errors.take(3).joinToString("; ")}"
        }
        val extra = buildList {
            if (skipped > 0) add("$skipped already present")
            if (errors.isNotEmpty()) add("${errors.size} failed")
        }.joinToString(", ")
        return "Synced ${syncedPaths.size} file(s) to /sdcard/Music and triggered Poweramp rescan" +
            (if (extra.isNotEmpty()) " ($extra)" else "") + "."
    }

    private fun makeDir(rawPath: String): String {
        val dir = resolveUnderMusic(rawPath, allowRoot = false)
            ?: return "Error: Invalid folder path under /sdcard/Music."
        if (dir.exists()) return "Folder '${relDisplay(dir)}' already exists."
        return if (dir.mkdirs()) "Created '${relDisplay(dir)}'." else "Error: Could not create '${relDisplay(dir)}'."
    }

    private fun moveItem(rawSrc: String, rawDest: String): String {
        val src = resolveUnderMusic(rawSrc, allowRoot = false) ?: return "Error: Invalid source path."
        val dstBase = resolveUnderMusic(rawDest, allowRoot = true) ?: return "Error: Invalid destination path."
        if (!src.exists()) return "Error: '${relDisplay(src)}' does not exist."
        val dst = if (dstBase.isDirectory) File(dstBase, src.name) else dstBase
        dst.parentFile?.mkdirs()
        if (!src.renameTo(dst)) return "Error: Could not move '${relDisplay(src)}' to '${relDisplay(dst)}'."
        poweramp.triggerRescan(fastScan = true, scannedPaths = listOf(dst.absolutePath))
        return "Moved '${relDisplay(src)}' to '${relDisplay(dst)}' and triggered Poweramp rescan."
    }

    private fun deleteItem(rawPath: String): String {
        val target = resolveUnderMusic(rawPath, allowRoot = false)
            ?: return "Error: Invalid path under /sdcard/Music."
        if (!target.exists()) return "Error: '${relDisplay(target)}' does not exist."
        val ok = if (target.isDirectory) target.deleteRecursively() else target.delete()
        if (!ok) return "Error: Could not delete '${relDisplay(target)}'."
        poweramp.triggerRescan(fastScan = true)
        return "Deleted '${relDisplay(target)}' from phone and triggered Poweramp rescan."
    }

    private fun relPath(f: File): String {
        val root = musicRoot().canonicalPath
        val p = try { f.canonicalPath } catch (_: Throwable) { f.absolutePath }
        return if (p.startsWith(root + File.separator)) p.removePrefix(root + File.separator).replace('\\', '/') else ""
    }

    private fun relDisplay(f: File): String {
        val r = relPath(f)
        return if (r.isEmpty()) "/sdcard/Music" else "/sdcard/Music/$r"
    }

    private fun fmtSize(bytes: Long): String = when {
        bytes < 1024L -> "$bytes B"
        bytes < 1024L * 1024L -> "%.1f KB".format(Locale.US, bytes / 1024.0)
        else -> "%.1f MB".format(Locale.US, bytes / (1024.0 * 1024.0))
    }
}
