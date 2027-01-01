package com.damirl.ray.ui.webview

import android.app.DownloadManager
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.util.Log
import android.webkit.CookieManager
import android.webkit.WebSettings
import android.widget.Toast
import com.damirl.ray.network.StrataOrigins
import java.io.File
import java.io.IOException
import java.util.Base64

// A file from the Strata server into Downloads through Android's download manager (progress and "done" in the
// notification shade).  The web app's workspace hands each file's single-use link straight here (RayAndroid
// .downloadFile): through the WebView's own download path the WebView fetched the link first to see it was a
// download, which used up the ticket, and the download manager then got 403
object Downloads {

    private const val TAG = "RayDownloads"

    fun enqueue(context: Context, url: String, fileName: String?, mimeType: String? = null, userAgent: String? = null): Boolean {
        if (!StrataOrigins.isTrusted(url)) {
            Log.w(TAG, "Download refused: not the Strata server")
            return false
        }
        val name = safeName(fileName) ?: "download"
        return try {
            val request = DownloadManager.Request(Uri.parse(url)).apply {
                setTitle(name)
                if (!mimeType.isNullOrBlank()) setMimeType(mimeType)
                addRequestHeader("User-Agent", userAgent ?: WebSettings.getDefaultUserAgent(context))
                // the Cloudflare Access login, for the remote route
                CookieManager.getInstance().getCookie(url)?.let { addRequestHeader("Cookie", it) }
                setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
            }
            (context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager).enqueue(request)
            Log.d(TAG, "Download queued: $name")
            true
        } catch (e: Exception) {
            Log.e(TAG, "Download failed to start", e)
            Toast.makeText(context, "Download failed: ${e.message}", Toast.LENGTH_LONG).show()
            false
        }
    }

    // A picture that the page made itself (a chart or diagram, as a data: address) into Downloads.  The download manager
    // only takes web addresses, so the page's "Save as a picture" did nothing here until 2027-01-01
    fun savePicture(context: Context, dataUrl: String, fileName: String?): Boolean {
        val picture = pictureBytes(dataUrl) ?: return false
        val name = safeName(fileName) ?: "Ray.png"
        val saved = try {
            store(context, picture, name)
            true
        } catch (e: Exception) {
            Log.e(TAG, "Picture not saved", e)
            false
        }
        // the page's calls come on a thread of their own, and a toast belongs to the main one
        Handler(Looper.getMainLooper()).post {
            Toast.makeText(context, if (saved) "Saved in Downloads: $name" else "The picture could not be saved", Toast.LENGTH_LONG).show()
        }
        return saved
    }

    // the PNG in a data: address; null for anything else
    internal fun pictureBytes(dataUrl: String): ByteArray? {
        val start = "data:image/png;base64,"
        if (!dataUrl.startsWith(start)) return null
        val bytes = runCatching { Base64.getDecoder().decode(dataUrl.substring(start.length)) }.getOrNull() ?: return null
        val png = byteArrayOf(0x89.toByte(), 'P'.code.toByte(), 'N'.code.toByte(), 'G'.code.toByte())
        return bytes.takeIf { it.size > png.size && it.copyOf(png.size).contentEquals(png) }
    }

    private fun store(context: Context, picture: ByteArray, name: String) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            @Suppress("DEPRECATION")
            val folder = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            // newer versions find a free name themselves
            val names = sequenceOf(name) + (1..999).asSequence().map { "${name.removeSuffix(".png")} ($it).png" }
            File(folder, names.first { !File(folder, it).exists() }).writeBytes(picture)
            return
        }
        val resolver = context.contentResolver
        val entry = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, "image/png")
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, entry) ?: throw IOException("no place in Downloads")
        try {
            (resolver.openOutputStream(uri) ?: throw IOException("cannot be written")).use { it.write(picture) }
            entry.clear()
            entry.put(MediaStore.Downloads.IS_PENDING, 0)
            resolver.update(uri, entry, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)             // no half picture is left behind
            throw e
        }
    }

    // a bare file name: no folders, nothing hidden, nothing a file system refuses
    internal fun safeName(name: String?): String? =
        name?.substringAfterLast('/')?.substringAfterLast('\\')
            ?.replace(Regex("""[\u0000-\u001f:*?"<>|]"""), "_")
            ?.trimStart('.')?.trim()
            ?.takeIf { it.isNotBlank() }

    // The file name in Content-Disposition: filename*=UTF-8''… first (any characters), then filename="…".
    // URLUtil.guessFileName only matches a header that ends after filename="…", so with the UTF-8 form after it every
    // workspace file came out as "download.<ext>"
    internal fun attachmentName(contentDisposition: String?): String? {
        if (contentDisposition.isNullOrBlank()) return null
        val name = Regex("""filename\*\s*=\s*UTF-8''([^;]+)""", RegexOption.IGNORE_CASE).find(contentDisposition)
            ?.let { runCatching { java.net.URLDecoder.decode(it.groupValues[1].trim().replace("+", "%2B"), "UTF-8") }.getOrNull() }
            ?: Regex("""filename\s*=\s*"([^"]*)"""", RegexOption.IGNORE_CASE).find(contentDisposition)?.groupValues?.get(1)
            ?: Regex("""filename\s*=\s*([^;]+)""", RegexOption.IGNORE_CASE).find(contentDisposition)?.groupValues?.get(1)?.trim()
        return safeName(name)
    }
}
