package nl.iptvpi.tv

import android.app.Activity
import android.app.admin.DeviceAdminReceiver
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.PowerManager

/** Nodig om de tv op afstand uit te zetten (Android: 'apparaatbeheer', eenmalig toestaan). */
class AdminReceiver : DeviceAdminReceiver()

object Power {
    private fun admin(ctx: Context) = ComponentName(ctx, AdminReceiver::class.java)

    /** Tv uit (stand-by). Vraagt de eerste keer op de tv om toestemming. */
    fun off(act: Activity?, ctx: Context): Boolean {
        val dpm = ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
        if (dpm.isAdminActive(admin(ctx))) {
            Remote.player.get()?.control("stop", null)
            return try {
                dpm.lockNow()
                true
            } catch (e: SecurityException) {
                false
            }
        }
        val intent = Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
            .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin(ctx))
            .putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                "Hiermee kan IPTVPi deze tv op afstand uitzetten vanaf je telefoon of pc.")
        try {
            if (act != null) act.startActivity(intent)
            else ctx.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: Exception) {
        }
        Remote.pendingError = "Geef op de tv eenmalig toestemming (scherm 'Apparaatbeheer activeren') en druk daarna nog eens op Uit."
        return false
    }

    /** Scherm aan als de tv nog half wakker is (stand-by met netwerk). */
    @Suppress("DEPRECATION")
    fun on(ctx: Context) {
        try {
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
            val wl = pm.newWakeLock(
                PowerManager.FULL_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP or PowerManager.ON_AFTER_RELEASE,
                "iptvpi:wake"
            )
            wl.acquire(5_000)
        } catch (e: Exception) {
        }
    }
}

/** Volume van de tv zelf (zoals de knoppen op de afstandsbediening), ook als er niets speelt. */
object Volume {
    private fun am(ctx: Context) = ctx.getSystemService(Context.AUDIO_SERVICE) as android.media.AudioManager

    fun handle(ctx: Context, cmd: String, value: Any?) {
        val a = am(ctx)
        val s = android.media.AudioManager.STREAM_MUSIC
        val ui = android.media.AudioManager.FLAG_SHOW_UI
        try {
            when (cmd) {
                "vol_up" -> a.adjustStreamVolume(s, android.media.AudioManager.ADJUST_RAISE, ui)
                "vol_down" -> a.adjustStreamVolume(s, android.media.AudioManager.ADJUST_LOWER, ui)
                "mute" -> a.adjustStreamVolume(s, android.media.AudioManager.ADJUST_TOGGLE_MUTE, ui)
                "volume" -> {
                    val pct = (value as? Number)?.toDouble() ?: value?.toString()?.toDoubleOrNull() ?: return
                    val max = a.getStreamMaxVolume(s)
                    a.setStreamVolume(s, Math.round(pct.coerceIn(0.0, 100.0) / 100.0 * max).toInt(), ui)
                }
            }
        } catch (e: SecurityException) {
            // sommige tv's (stille modus) staan dit niet toe
        }
    }

    /** Volume in procenten (0-100); 0 als het geluid uit staat. */
    fun percent(ctx: Context): Int = try {
        val a = am(ctx)
        val s = android.media.AudioManager.STREAM_MUSIC
        if (a.isStreamMute(s)) 0 else Math.round(a.getStreamVolume(s) * 100.0 / a.getStreamMaxVolume(s).coerceAtLeast(1)).toInt()
    } catch (e: Exception) {
        -1
    }
}
