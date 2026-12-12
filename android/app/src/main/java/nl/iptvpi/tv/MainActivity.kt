package nl.iptvpi.tv

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.view.KeyEvent
import android.view.View
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Toont de tv-interface van de Pi (dezelfde als op de Pi zelf) in een WebView.
 * Afspelen gebeurt door de tv zelf in PlayerActivity.
 */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private var errorShown = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        web.setBackgroundColor(Color.parseColor("#0B0E14"))
        with(web.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            useWideViewPort = true          // pagina is ontworpen voor 1920x1080
            loadWithOverviewMode = true
            builtInZoomControls = false
        }
        web.isFocusable = true
        web.isFocusableInTouchMode = true
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true)
        web.addJavascriptInterface(Bridge(), "IPTVAndroid")
        web.webViewClient = object : WebViewClient() {
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) showConnectError()
            }

            override fun onPageFinished(view: WebView, url: String) {
                CookieManager.getInstance().flush()
                view.requestFocus(View.FOCUS_DOWN)
            }
        }
        setContentView(web)

        if (Api.server(this).isEmpty()) askServer(first = true) else load()
        // Bedienbaar vanaf pc/telefoon zolang de app open is
        Remote.start(this)
    }

    override fun onDestroy() {
        Remote.stop()
        super.onDestroy()
    }

    private fun load() {
        errorShown = false
        web.loadUrl(Api.server(this) + "/tv")
    }

    private fun askServer(first: Boolean) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 24, 48, 8)
        }
        val hint = TextView(this).apply {
            text = "Vul het adres van je IPTVPi in. Je vindt het op de Pi onder " +
                "Instellingen → Bediening via pc (bijvoorbeeld 192.168.1.50)."
            textSize = 16f
        }
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(Api.server(this@MainActivity).removePrefix("http://").removeSuffix(":8091"))
            setHint("192.168.1.50")
        }
        box.addView(hint)
        box.addView(input)
        val dlg = AlertDialog.Builder(this)
            .setTitle(if (first) "Welkom bij IPTVPi" else "Adres van de Pi")
            .setView(box)
            .setPositiveButton("Verbinden") { _, _ ->
                val s = Api.normalize(input.text.toString())
                if (s.isEmpty()) askServer(first) else { Api.setServer(this, s); load() }
            }
            .setCancelable(!first)
        if (!first) dlg.setNegativeButton("Annuleren", null)
        dlg.show()
        input.requestFocus()
    }

    private fun showConnectError() {
        if (errorShown || isFinishing) return
        errorShown = true
        AlertDialog.Builder(this)
            .setTitle("Pi niet bereikbaar")
            .setMessage("Kan ${Api.server(this)} niet bereiken. Staat de Pi aan en zit de tv in hetzelfde netwerk?")
            .setPositiveButton("Opnieuw") { _, _ -> load() }
            .setNeutralButton("Adres wijzigen") { _, _ -> askServer(first = false) }
            .setCancelable(false)
            .show()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_UP) {
            when (event.keyCode) {
                // Terug gaat naar de pagina (als Escape); die beslist zelf wanneer de app sluit
                KeyEvent.KEYCODE_BACK -> {
                    web.evaluateJavascript(
                        "document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))", null
                    )
                    return true
                }
                // Menuknop: ander adres instellen
                KeyEvent.KEYCODE_MENU -> { askServer(first = false); return true }
            }
        }
        if (event.keyCode == KeyEvent.KEYCODE_BACK) return true
        return super.dispatchKeyEvent(event)
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
        Updater.resume(this)
        // Bij het openen kijken of er een nieuwe versie is (hooguit eens per 6 uur)
        if (Api.server(this).isNotEmpty()) Updater.check(this, ask = true, quiet = true)
    }

    override fun onPause() {
        web.onPause()
        super.onPause()
    }

    inner class Bridge {
        @JavascriptInterface
        fun play(json: String) {
            runOnUiThread {
                startActivity(
                    Intent(this@MainActivity, PlayerActivity::class.java)
                        .putExtra("stream", json)
                        .putExtra("server", Api.server(this@MainActivity))
                )
            }
        }

        @JavascriptInterface
        fun exit() {
            runOnUiThread { finish() }
        }
    }
}
