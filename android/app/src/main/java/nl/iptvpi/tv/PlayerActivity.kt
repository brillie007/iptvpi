package nl.iptvpi.tv

import android.app.Activity
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.KeyEvent
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.CaptionStyleCompat
import androidx.media3.ui.PlayerView
import androidx.media3.ui.SubtitleView
import org.json.JSONArray
import org.json.JSONObject
import java.lang.ref.WeakReference

/** Speelt een stream af met de videospeler van de tv (Media3/ExoPlayer). */
@OptIn(UnstableApi::class)
class PlayerActivity : Activity() {
    private lateinit var view: PlayerView
    private lateinit var osd: TextView
    private var player: ExoPlayer? = null
    private var server = ""
    private var stream = JSONObject()
    private val main = Handler(Looper.getMainLooper())
    private var retried = false
    private var zapping = false
    private var subScale = 1.0f
    private var volumeBeforeMute = 1.0f

    private val hideOsd = Runnable { osd.animate().alpha(0f).setDuration(400).start() }
    private val saveTick = object : Runnable {
        override fun run() {
            saveProgress()
            main.postDelayed(this, 30_000)
        }
    }
    private val statusTick = object : Runnable {
        override fun run() {
            reportStatus()
            main.postDelayed(this, 2_000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        server = intent.getStringExtra("server") ?: ""
        stream = JSONObject(intent.getStringExtra("stream") ?: "{}")
        Remote.player = WeakReference(this)

        val root = FrameLayout(this)
        root.setBackgroundColor(Color.BLACK)
        view = PlayerView(this).apply {
            setShowSubtitleButton(true)
            controllerShowTimeoutMs = 4000
            setShowNextButton(false)
            setShowPreviousButton(false)
        }
        root.addView(view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        osd = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 26f
            setShadowLayer(6f, 0f, 0f, Color.BLACK)
            setPadding(60, 40, 60, 40)
            alpha = 0f
        }
        root.addView(osd, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.START))
        setContentView(root)

        startStream(stream, firstStart = true)
        main.postDelayed(statusTick, 1_000)
    }

    private fun isLive() = stream.optString("kind") == "live"

    private fun buildPlayer(st: JSONObject): ExoPlayer {
        val headers = HashMap<String, String>()
        st.optJSONObject("headers")?.let { h -> h.keys().forEach { k -> headers[k] = h.optString(k) } }
        val ua = st.optString("user_agent").takeIf { it.isNotEmpty() && it != "null" } ?: "IPTVPi/1.0 (Android TV)"
        val http = DefaultHttpDataSource.Factory()
            .setUserAgent(ua)
            .setDefaultRequestProperties(headers)
            .setAllowCrossProtocolRedirects(true)
            .setConnectTimeoutMs(20_000)
            .setReadTimeoutMs(30_000)
        return ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(this).setDataSourceFactory(http))
            .build()
    }

    private fun mediaItem(st: JSONObject): MediaItem {
        val url = st.getString("url")
        val b = MediaItem.Builder().setUri(url)
        if (url.contains(".m3u8")) b.setMimeType(MimeTypes.APPLICATION_M3U8)
        val subs = ArrayList<MediaItem.SubtitleConfiguration>()
        val arr: JSONArray? = st.optJSONArray("subtitles")
        if (arr != null) for (i in 0 until arr.length()) {
            val s = arr.optString(i)
            if (s.startsWith("http")) subs.add(
                MediaItem.SubtitleConfiguration.Builder(Uri.parse(s))
                    .setMimeType(if (s.contains(".vtt")) MimeTypes.TEXT_VTT else MimeTypes.APPLICATION_SUBRIP)
                    .setSelectionFlags(C.SELECTION_FLAG_DEFAULT)
                    .build()
            )
        }
        if (subs.isNotEmpty()) b.setSubtitleConfigurations(subs)
        return b.build()
    }

    private fun startStream(st: JSONObject, firstStart: Boolean) {
        saveProgress()
        stream = st
        retried = false
        player?.release()
        val p = buildPlayer(st)
        player = p
        view.player = p
        applySettings()
        p.addListener(object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) {
                if (!retried) {
                    retried = true
                    showOsd("Opnieuw verbinden…")
                    main.postDelayed({ p.prepare(); p.play() }, 1500)
                } else {
                    showOsd("Stream kon niet worden afgespeeld\n${error.errorCodeName}", 8000)
                }
            }

            override fun onPlaybackStateChanged(state: Int) {
                if (state == Player.STATE_ENDED && !isLive()) {
                    saveProgress(); finish()
                }
            }
        })
        p.setMediaItem(mediaItem(st))
        val resume = st.optDouble("resume", 0.0)
        if (!isLive() && resume > 30) p.seekTo(((resume - 5) * 1000).toLong())
        p.prepare()
        p.playWhenReady = true
        val num = st.optString("number").takeIf { it.isNotEmpty() && it != "null" }
        showOsd(listOfNotNull(num, st.optString("title")).joinToString("  "))
        main.removeCallbacks(saveTick)
        if (!isLive()) main.postDelayed(saveTick, 30_000)
        if (!firstStart) view.hideController()
    }

    /** Opdracht vanaf de pc/telefoon: iets anders afspelen. */
    fun playRemote(st: JSONObject) {
        startStream(st, firstStart = false)
        reportStatus()
    }

    private fun showOsd(text: String, ms: Long = 3000) {
        osd.text = text
        osd.alpha = 1f
        main.removeCallbacks(hideOsd)
        main.postDelayed(hideOsd, ms)
    }

    // ---------------- instellingen per tv ----------------

    private fun strings(a: JSONArray?): Array<String> =
        if (a == null) emptyArray() else Array(a.length()) { a.optString(it) }

    /** Ondertitels/taal/kleur/grootte zoals ingesteld voor deze tv in de webinterface. */
    fun applySettings() {
        val p = player ?: return
        val s = Remote.settings
        val b = p.trackSelectionParameters.buildUpon()
        val subs = strings(s.optJSONArray("subtitle_languages"))
        val auds = strings(s.optJSONArray("audio_languages"))
        if (subs.isNotEmpty()) b.setPreferredTextLanguages(*subs)
        if (auds.isNotEmpty()) b.setPreferredAudioLanguages(*auds)
        b.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !s.optBoolean("subtitles_enabled", true))
        p.trackSelectionParameters = b.build()
        applySubtitleStyle()
    }

    private fun applySubtitleStyle() {
        val sv = view.subtitleView ?: return
        val s = Remote.settings
        val color = if (s.optString("subtitle_color") == "geel") Color.YELLOW else Color.WHITE
        sv.setApplyEmbeddedStyles(false)
        sv.setApplyEmbeddedFontSizes(false)
        sv.setStyle(CaptionStyleCompat(color, Color.TRANSPARENT, Color.TRANSPARENT,
            CaptionStyleCompat.EDGE_TYPE_OUTLINE, Color.BLACK, null))
        val size = s.optDouble("subtitle_size", 46.0).toFloat()
        sv.setFractionalTextSize(SubtitleView.DEFAULT_TEXT_SIZE_FRACTION * (size / 46f) * subScale)
    }

    // ---------------- bediening op afstand ----------------

    private fun num(v: Any?): Double? = when (v) {
        is Number -> v.toDouble()
        is String -> v.toDoubleOrNull()
        else -> null
    }

    fun control(action: String, value: Any?) {
        val p = player ?: return
        when (action) {
            "pause" -> togglePause()
            "set_pause" -> { p.playWhenReady = !(value == true || value == "true"); showPauseOsd() }
            "stop" -> { saveProgress(); finish() }
            "seek" -> num(value)?.let { if (!isLive()) p.seekTo((it * 1000).toLong()) }
            "seek_fwd" -> if (!isLive()) p.seekTo(p.currentPosition + 30_000L)
            "seek_back" -> if (!isLive()) p.seekTo(maxOf(0L, p.currentPosition - 10_000L))
            "zap_next" -> if (isLive()) zap(1)
            "zap_prev" -> if (isLive()) zap(-1)
            "volume" -> num(value)?.let { setVolume((it / 100.0).toFloat()) }
            "vol_up" -> setVolume(p.volume + 0.05f)
            "vol_down" -> setVolume(p.volume - 0.05f)
            "mute" -> if (p.volume > 0f) { volumeBeforeMute = p.volume; setVolume(0f) } else setVolume(volumeBeforeMute)
            "sub" -> selectTrack(C.TRACK_TYPE_TEXT, value)
            "audio" -> selectTrack(C.TRACK_TYPE_AUDIO, value)
            "sub_scale" -> num(value)?.let { subScale = it.toFloat().coerceIn(0.3f, 3f); applySubtitleStyle(); showOsd("Ondertitelgrootte ${"%.1f".format(subScale)}x", 1500) }
        }
        main.postDelayed({ reportStatus() }, 300)
    }

    private fun setVolume(v: Float) {
        val p = player ?: return
        p.volume = v.coerceIn(0f, 1f)
        showOsd("Volume ${(p.volume * 100).toInt()}%", 1500)
    }

    private fun togglePause() {
        val p = player ?: return
        p.playWhenReady = !p.playWhenReady
        showPauseOsd()
    }

    private fun showPauseOsd() {
        val p = player ?: return
        showOsd(if (p.playWhenReady) "▶ Verder" else "⏸ Gepauzeerd", 1500)
        if (!p.playWhenReady) view.showController()
    }

    /** Spoor-id's zijn "groep:spoor" (zoals gemeld in de status). Leeg = ondertitels uit. */
    private fun selectTrack(type: Int, value: Any?) {
        val p = player ?: return
        val b = p.trackSelectionParameters.buildUpon()
        val id = value?.toString()?.takeIf { it.isNotEmpty() && it != "null" }
        if (id == null) {
            if (type == C.TRACK_TYPE_TEXT) b.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
            p.trackSelectionParameters = b.build()
            return
        }
        val parts = id.split(":")
        val gi = parts.getOrNull(0)?.toIntOrNull() ?: return
        val ti = parts.getOrNull(1)?.toIntOrNull() ?: return
        val group = p.currentTracks.groups.getOrNull(gi) ?: return
        if (group.type != type || ti >= group.length) return
        b.setTrackTypeDisabled(type, false)
        b.setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, ti))
        p.trackSelectionParameters = b.build()
    }

    private fun tracksJson(p: ExoPlayer): JSONArray {
        val out = JSONArray()
        p.currentTracks.groups.forEachIndexed { gi, g ->
            val kind = when (g.type) {
                C.TRACK_TYPE_TEXT -> "sub"
                C.TRACK_TYPE_AUDIO -> "audio"
                else -> return@forEachIndexed
            }
            for (ti in 0 until g.length) {
                if (!g.isTrackSupported(ti)) continue
                val f = g.getTrackFormat(ti)
                out.put(JSONObject()
                    .put("id", "$gi:$ti")
                    .put("type", kind)
                    .put("lang", f.language ?: JSONObject.NULL)
                    .put("title", f.label ?: JSONObject.NULL)
                    .put("selected", g.isTrackSelected(ti)))
            }
        }
        return out
    }

    private fun reportStatus() {
        val p = player ?: return
        val dur = p.duration.takeIf { it > 0 && it != C.TIME_UNSET }?.div(1000.0)
        Remote.report(JSONObject()
            .put("playing", true)
            .put("title", stream.optString("title"))
            .put("kind", stream.optString("kind"))
            .put("item_id", stream.optString("item_id"))
            .put("episode", stream.opt("episode") ?: JSONObject.NULL)
            .put("logo", stream.opt("logo") ?: JSONObject.NULL)
            .put("position", p.currentPosition / 1000.0)
            .put("duration", if (isLive() || dur == null) JSONObject.NULL else dur)
            .put("paused", !p.playWhenReady)
            .put("buffering", p.playbackState == Player.STATE_BUFFERING)
            .put("volume", (p.volume * 100).toInt())
            .put("sub_scale", subScale.toDouble())
            .put("tracks", tracksJson(p)))
    }

    // ---------------- zappen en voortgang ----------------

    /** Volgende of vorige zender (zelfde volgorde als op de Pi). */
    private fun zap(step: Int) {
        if (zapping) return
        zapping = true
        val id = stream.optString("item_id")
        showOsd(if (step > 0) "▲" else "▼", 1000)
        Thread {
            val nb = Api.get(server, "/api/neighbour?id=${Uri.encode(id)}&step=$step")
            val next = nb?.optString("id")?.takeIf { it.isNotEmpty() }?.let {
                Api.post(server, "/api/pcstream", JSONObject().put("item_id", it))
            }
            main.post {
                zapping = false
                if (next != null) startStream(next, firstStart = false) else showOsd("Zender niet beschikbaar")
            }
        }.start()
    }

    private fun saveProgress() {
        val p = player ?: return
        if (isLive()) return
        val pos = p.currentPosition / 1000.0
        val dur = p.duration.takeIf { it > 0 && it != C.TIME_UNSET }?.div(1000.0) ?: return
        val body = JSONObject()
            .put("item_id", stream.optString("item_id"))
            .put("episode", stream.opt("episode") ?: JSONObject.NULL)
            .put("position", pos)
            .put("duration", dur)
        Thread { Api.post(server, "/api/progress", body) }.start()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val p = player
        if (event.action == KeyEvent.ACTION_DOWN && p != null) {
            val controllerOpen = view.isControllerFullyVisible
            when (event.keyCode) {
                KeyEvent.KEYCODE_CHANNEL_UP, KeyEvent.KEYCODE_PAGE_UP -> { if (isLive()) zap(1) else p.seekForward(); return true }
                KeyEvent.KEYCODE_CHANNEL_DOWN, KeyEvent.KEYCODE_PAGE_DOWN -> { if (isLive()) zap(-1) else p.seekBack(); return true }
                KeyEvent.KEYCODE_DPAD_UP -> if (isLive() && !controllerOpen) { zap(1); return true }
                KeyEvent.KEYCODE_DPAD_DOWN -> if (isLive() && !controllerOpen) { zap(-1); return true }
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER -> if (!controllerOpen) {
                    // OK = pauze/verder, net als op de Pi
                    togglePause()
                    view.showController()
                    return true
                }
                KeyEvent.KEYCODE_DPAD_LEFT -> if (!isLive() && !controllerOpen) { p.seekTo(maxOf(0L, p.currentPosition - 10_000L)); view.showController(); return true }
                KeyEvent.KEYCODE_DPAD_RIGHT -> if (!isLive() && !controllerOpen) { p.seekTo(p.currentPosition + 30_000L); view.showController(); return true }
                KeyEvent.KEYCODE_BACK -> if (controllerOpen) { view.hideController(); return true }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onStop() {
        saveProgress()
        main.removeCallbacksAndMessages(null)
        player?.release()
        player = null
        if (Remote.player.get() === this) Remote.player = WeakReference(null)
        Remote.report(JSONObject().put("playing", false))
        super.onStop()
        finish()
    }
}
