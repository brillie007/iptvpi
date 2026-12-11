package nl.iptvpi.tv

import android.content.Context
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

/** Praat met de Pi (pc-bedieningspoort). Gebruikt het koppel-cookie van de WebView. */
object Api {
    private const val PREFS = "iptvpi"
    private const val KEY_SERVER = "server"

    fun server(ctx: Context): String =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_SERVER, "") ?: ""

    fun setServer(ctx: Context, value: String) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_SERVER, value).apply()
    }

    /** "192.168.1.50" -> "http://192.168.1.50:8091" */
    fun normalize(input: String): String {
        var s = input.trim().trimEnd('/')
        if (s.isEmpty()) return ""
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://$s"
        val afterScheme = s.substringAfter("://")
        val host = afterScheme.substringBefore('/')
        if (!host.contains(':')) s = s.replaceFirst(host, "$host:8091")
        return s
    }

    private fun open(server: String, path: String): HttpURLConnection {
        val c = URL(server + path).openConnection() as HttpURLConnection
        c.connectTimeout = 8000
        c.readTimeout = 20000
        CookieManager.getInstance().getCookie(server)?.let { c.setRequestProperty("Cookie", it) }
        c.setRequestProperty("X-IPTV-Remote", "1")
        return c
    }

    fun get(server: String, path: String): JSONObject? = try {
        val c = open(server, path)
        if (c.responseCode in 200..299) JSONObject(c.inputStream.bufferedReader().readText()) else null
    } catch (e: Exception) {
        null
    }

    fun post(server: String, path: String, body: JSONObject): JSONObject? = try {
        val c = open(server, path)
        c.requestMethod = "POST"
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(c.outputStream, Charsets.UTF_8).use { it.write(body.toString()) }
        if (c.responseCode in 200..299) JSONObject(c.inputStream.bufferedReader().readText()) else null
    } catch (e: Exception) {
        null
    }
}
