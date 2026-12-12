package nl.iptvpi.tv

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.Toast
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Houdt de app zelf bij: kijkt bij GitHub of er een nieuwere versie is, downloadt die
 * en opent het installatiescherm van Android (daar druk je op de tv alleen nog op OK).
 */
object Updater {
    private const val REPO = "https://github.com/brillie007/iptvpi/releases"
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var busy = false
    private var lastCheck = 0L

    fun currentVersion(ctx: Context): String = try {
        ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "0"
    } catch (e: Exception) {
        "0"
    }

    private fun parts(v: String) = v.substringBefore('-').split('.').map { it.toIntOrNull() ?: 0 }

    fun isNewer(latest: String, current: String): Boolean {
        val a = parts(latest)
        val b = parts(current)
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }
            val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    private fun latestVersion(): String? = try {
        val c = URL("$REPO/latest/download/latest.json").openConnection() as HttpURLConnection
        c.connectTimeout = 10_000
        c.readTimeout = 15_000
        c.instanceFollowRedirects = true
        if (c.responseCode == 200) JSONObject(c.inputStream.bufferedReader().readText()).optString("version").ifEmpty { null } else null
    } catch (e: Exception) {
        null
    }

    /**
     * Kijkt of er een update is.
     * ask = true: eerst vragen ("Nu bijwerken?"); false: meteen downloaden (knop in de webinterface).
     * quiet = true: niets zeggen als er geen update is of als het controleren mislukt.
     */
    fun check(act: Activity, ask: Boolean, quiet: Boolean) {
        if (busy) return
        if (quiet && System.currentTimeMillis() - lastCheck < 6 * 3600_000L) return
        lastCheck = System.currentTimeMillis()
        busy = true
        Thread {
            val latest = latestVersion()
            val current = currentVersion(act)
            main.post {
                busy = false
                if (act.isFinishing) return@post
                when {
                    latest == null -> if (!quiet) toast(act, "Kon niet controleren op updates (geen internet?)")
                    !isNewer(latest, current) -> if (!quiet) toast(act, "De app is al de nieuwste versie ($current)")
                    ask -> AlertDialog.Builder(act)
                        .setTitle("Nieuwe versie van IPTVPi")
                        .setMessage("Versie $latest is beschikbaar (je hebt $current). Nu bijwerken? Dat duurt ongeveer een halve minuut.")
                        .setPositiveButton("Bijwerken") { _, _ -> download(act, latest) }
                        .setNegativeButton("Later", null)
                        .show()
                    else -> download(act, latest)
                }
            }
        }.start()
    }

    private fun toast(ctx: Context, msg: String) = Toast.makeText(ctx, msg, Toast.LENGTH_LONG).show()

    private fun download(act: Activity, version: String) {
        if (busy) return
        busy = true
        toast(act, "Nieuwe versie $version downloaden…")
        Thread {
            val dir = File(act.cacheDir, "updates").apply { mkdirs() }
            val file = File(dir, "IPTVPi.apk")
            val ok = try {
                var url = URL("$REPO/download/v$version/IPTVPi.apk")
                var c = url.openConnection() as HttpURLConnection
                var hops = 0
                while (true) {
                    c.connectTimeout = 15_000
                    c.readTimeout = 60_000
                    c.instanceFollowRedirects = false
                    val code = c.responseCode
                    if (code !in 300..399 || hops++ >= 5) break
                    url = URL(url, c.getHeaderField("Location"))
                    c.disconnect()
                    c = url.openConnection() as HttpURLConnection
                }
                if (c.responseCode != 200) throw IllegalStateException("HTTP ${c.responseCode}")
                c.inputStream.use { inp -> file.outputStream().use { inp.copyTo(it) } }
                file.length() > 100_000
            } catch (e: Exception) {
                false
            }
            main.post {
                busy = false
                if (!ok) toast(act, "Downloaden van de update is mislukt. Probeer het later nog eens.")
                else install(act, file)
            }
        }.start()
    }

    private fun install(act: Activity, file: File) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !act.packageManager.canRequestPackageInstalls()) {
            AlertDialog.Builder(act)
                .setTitle("Eenmalig toestemming nodig")
                .setMessage("Zet in het volgende scherm IPTVPi aan bij \"Onbekende apps installeren\" " +
                    "en ga dan terug. Daarna kan de app zichzelf voortaan bijwerken.")
                .setPositiveButton("Naar instellingen") { _, _ ->
                    pendingFile = file
                    try {
                        act.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${act.packageName}")))
                    } catch (e: Exception) {
                        toast(act, "Ga naar Instellingen → Apps → Speciale app-toegang → Onbekende apps installeren en zet IPTVPi aan.")
                    }
                }
                .setNegativeButton("Annuleren", null)
                .show()
            return
        }
        pendingFile = null
        val uri = FileProvider.getUriForFile(act, "${act.packageName}.files", file)
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        try {
            act.startActivity(intent)
        } catch (e: Exception) {
            toast(act, "Kon het installatiescherm niet openen.")
        }
    }

    /** Na het geven van toestemming (terug in de app) alsnog installeren. */
    private var pendingFile: File? = null

    fun resume(act: Activity) {
        val f = pendingFile ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !act.packageManager.canRequestPackageInstalls()) return
        if (f.exists()) install(act, f) else pendingFile = null
    }
}
