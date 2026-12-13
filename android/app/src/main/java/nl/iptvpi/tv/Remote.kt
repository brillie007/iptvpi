package nl.iptvpi.tv

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.net.Uri
import org.json.JSONObject
import java.lang.ref.WeakReference

/**
 * Laat deze tv bedienen vanaf de pc of telefoon: meldt zich aan bij de Pi,
 * wacht op opdrachten (afspelen, pauze, volume, ondertitels, ...) en voert ze uit.
 */
object Remote {
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var running = false
    private var thread: Thread? = null
    private var app: Context? = null
    private var activity = WeakReference<Activity>(null)
    var player = WeakReference<PlayerActivity>(null)

    /** Instellingen voor deze tv (ondertitels, talen), ingesteld in de webinterface. */
    @Volatile var settings: JSONObject = JSONObject()
    @Volatile var name: String = ""
    /** Melding die met de volgende status mee naar de Pi gaat (verschijnt op telefoon/pc). */
    @Volatile var pendingError: String? = null

    fun start(act: Activity) {
        activity = WeakReference(act)
        app = act.applicationContext
        if (running) return
        running = true
        thread = Thread({ loop() }, "iptvpi-remote").apply { isDaemon = true; start() }
    }

    fun stop() {
        running = false
        thread?.interrupt()
        thread = null
    }

    private fun server() = app?.let { Api.server(it) } ?: ""

    private fun loop() {
        var hello = false
        while (running) {
            val ctx = app ?: break
            val srv = server()
            if (srv.isEmpty()) { sleep(3000); continue }
            val id = Api.deviceId(ctx)
            if (!hello) {
                val r = Api.post(srv, "/api/tv/hello",
                    JSONObject().put("id", id).put("name", Api.deviceName(ctx)).put("model", android.os.Build.MODEL ?: "").put("version", Updater.currentVersion(ctx)))
                if (r == null) { sleep(5000); continue }
                r.optJSONObject("settings")?.let { settings = it }
                name = r.optString("name")
                hello = true
            }
            val screen = try {
                if ((ctx.getSystemService(Context.POWER_SERVICE) as android.os.PowerManager).isInteractive) "on" else "off"
            } catch (e: Exception) { "on" }
            val res = Api.get(srv, "/api/tv/wait?id=${Uri.encode(id)}&timeout=25&screen=$screen", readTimeout = 35000)
            if (res == null) { hello = false; sleep(3000); continue }
            val cmds = res.optJSONArray("commands") ?: continue
            for (i in 0 until cmds.length()) {
                val c = cmds.optJSONObject(i) ?: continue
                main.post { handle(c) }
            }
        }
    }

    private fun sleep(ms: Long) = try { Thread.sleep(ms) } catch (e: InterruptedException) { }

    private fun handle(c: JSONObject) {
        when (val cmd = c.optString("cmd")) {
            "play" -> {
                c.optJSONObject("settings")?.let { settings = it }
                val stream = c.optJSONObject("stream") ?: return
                val p = player.get()
                if (p != null && !p.isFinishing) {
                    p.playRemote(stream)
                } else {
                    val ctx: Context = activity.get() ?: app ?: return
                    val intent = Intent(ctx, PlayerActivity::class.java)
                        .putExtra("stream", stream.toString())
                        .putExtra("server", server())
                    if (ctx !is Activity) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    try { ctx.startActivity(intent) } catch (e: Exception) { }
                }
            }
            "settings" -> {
                c.optJSONObject("value")?.let { settings = it }
                player.get()?.applySettings()
            }
            "name" -> name = c.optString("value")
            "update_app" -> activity.get()?.let { Updater.check(it, ask = false, quiet = false) }
            "power_off" -> {
                val ctx: Context = activity.get() ?: app ?: return
                Power.off(activity.get(), ctx)
                if (player.get() == null) report(JSONObject().put("playing", false))
            }
            "power_on" -> app?.let { Power.on(it) }
            "vol_up", "vol_down", "volume", "mute" -> {
                val ctx: Context = app ?: return
                Volume.handle(ctx, c.optString("cmd"), c.opt("value"))
                val p = player.get()
                if (p != null) main.postDelayed({ p.control("refresh", null) }, 300)
                else report(JSONObject().put("playing", false).put("volume", Volume.percent(ctx)))
            }
            else -> player.get()?.control(cmd, c.opt("value"))
        }
    }

    /** Status naar de Pi sturen (wat er speelt, positie, sporen). */
    fun report(status: JSONObject) {
        val ctx = app ?: return
        val srv = server()
        if (srv.isEmpty()) return
        pendingError?.let { status.put("error", it); pendingError = null }
        val body = JSONObject().put("id", Api.deviceId(ctx)).put("status", status)
        Thread { Api.post(srv, "/api/tv/status", body) }.start()
    }
}
