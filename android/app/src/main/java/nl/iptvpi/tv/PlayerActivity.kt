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
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import org.json.JSONArray
import org.json.JSONObject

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

    private val hideOsd = Runnable { osd.animate().alpha(0f).setDuration(400).start() }
    private val saveTick = object : Runnable {
        override fun run() {
            saveProgress()
            main.postDelayed(this, 30_000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        server = intent.getStringExtra("server") ?: ""
        stream = JSONObject(intent.getStringExtra("stream") ?: "{}")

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
        loadLanguagePrefs()
    }

    private fun isLive() = stream.optString("kind") == "live"

    private fun buildPlayer(st: JSONObject): ExoPlayer {
        val headers = HashMap<String, String>()
        st.optJSONObject("headers")?.let { h -> h.keys().forEach { k -> headers[k] = h.optString(k) } }
        val http = DefaultHttpDataSource.Factory()
            .setUserAgent(st.optString("user_agent").ifEmpty { "IPTVPi/1.0 (Android TV)" })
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
        stream = st
        retried = false
        // Nieuwe speler bij elke stream: andere headers/user-agent per bron
        val prefs = player?.trackSelectionParameters
        player?.release()
        val p = buildPlayer(st)
        if (prefs != null) p.trackSelectionParameters = prefs
        player = p
        view.player = p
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

    private fun showOsd(text: String, ms: Long = 3000) {
        osd.text = text
        osd.alpha = 1f
        main.removeCallbacks(hideOsd)
        main.postDelayed(hideOsd, ms)
    }

    /** Ondertitel- en audiotaal uit de instellingen van de Pi. */
    private fun loadLanguagePrefs() {
        Thread {
            val cfg = Api.get(server, "/api/remote/settings") ?: return@Thread
            val subs = cfg.optJSONArray("subtitle_languages")
            val auds = cfg.optJSONArray("audio_languages")
            val subsOn = cfg.optBoolean("subtitles_enabled", true)
            main.post {
                val p = player ?: return@post
                val b = p.trackSelectionParameters.buildUpon()
                if (subs != null && subs.length() > 0) b.setPreferredTextLanguages(*Array(subs.length()) { subs.optString(it) })
                if (auds != null && auds.length() > 0) b.setPreferredAudioLanguages(*Array(auds.length()) { auds.optString(it) })
                b.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !subsOn)
                p.trackSelectionParameters = b.build()
            }
        }.start()
    }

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
        val dur = p.duration.takeIf { it > 0 }?.div(1000.0) ?: return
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
                    p.playWhenReady = !p.playWhenReady
                    showOsd(if (p.playWhenReady) "▶ Verder" else "⏸ Gepauzeerd", 1500)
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
        super.onStop()
        finish()
    }
}
