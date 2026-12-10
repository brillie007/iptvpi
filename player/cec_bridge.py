#!/usr/bin/env python3
"""Vertaalt de LG-afstandsbediening (HDMI-CEC / SimpLink) naar toetsenbordtoetsen.

De Pi 5-kernel maakt van CEC-knoppen een invoerapparaat ("vc4-hdmi-0"/"-1").
Die stuurt codes als KEY_OK en KEY_EXIT die een browser niet begrijpt. Dit
script pakt dat apparaat exclusief en stuurt via een virtueel toetsenbord
gewone toetsen door (Enter, Escape, pijltjes, PageUp/Down, letters).

Vereist: python3-evdev, en op de tv SimpLink (HDMI-CEC) aan.
"""
import logging
import select
import subprocess
import sys
import time

try:
    from evdev import InputDevice, UInput, ecodes as e, list_devices
except ImportError:
    print("python3-evdev ontbreekt: sudo apt install python3-evdev", file=sys.stderr)
    sys.exit(1)

log = logging.getLogger("cec")

# CEC-code -> toets voor de interface/mpv
MAP = {
    e.KEY_UP: e.KEY_UP, e.KEY_DOWN: e.KEY_DOWN, e.KEY_LEFT: e.KEY_LEFT, e.KEY_RIGHT: e.KEY_RIGHT,
    e.KEY_OK: e.KEY_ENTER, e.KEY_SELECT: e.KEY_ENTER, e.KEY_ENTER: e.KEY_ENTER,
    e.KEY_EXIT: e.KEY_ESC, e.KEY_BACK: e.KEY_ESC, e.KEY_ESC: e.KEY_ESC,
    e.KEY_CHANNELUP: e.KEY_PAGEUP, e.KEY_CHANNELDOWN: e.KEY_PAGEDOWN,
    e.KEY_RED: e.KEY_S,       # ondertitels
    e.KEY_GREEN: e.KEY_A,     # audiospoor
    e.KEY_YELLOW: e.KEY_F,    # favoriet
    e.KEY_BLUE: e.KEY_I,      # info
    e.KEY_PLAY: e.KEY_SPACE, e.KEY_PAUSE: e.KEY_SPACE, e.KEY_PLAYPAUSE: e.KEY_SPACE,
    e.KEY_STOP: e.KEY_Q,
    e.KEY_FASTFORWARD: e.KEY_RIGHT, e.KEY_REWIND: e.KEY_LEFT,
    e.KEY_SUBTITLE: e.KEY_S,
    e.KEY_INFO: e.KEY_I, e.KEY_EPG: e.KEY_I,
}
for i, k in enumerate((e.KEY_NUMERIC_0, e.KEY_NUMERIC_1, e.KEY_NUMERIC_2, e.KEY_NUMERIC_3, e.KEY_NUMERIC_4,
                       e.KEY_NUMERIC_5, e.KEY_NUMERIC_6, e.KEY_NUMERIC_7, e.KEY_NUMERIC_8, e.KEY_NUMERIC_9)):
    MAP[k] = (e.KEY_0, e.KEY_1, e.KEY_2, e.KEY_3, e.KEY_4, e.KEY_5, e.KEY_6, e.KEY_7, e.KEY_8, e.KEY_9)[i]


def register_cec():
    """Meld de Pi aan op de CEC-bus als 'afspeelapparaat' zodat de tv knoppen doorstuurt."""
    for dev in ("/dev/cec0", "/dev/cec1"):
        try:
            subprocess.run(["cec-ctl", "-d", dev, "--playback", "--osd-name", "IPTV Pi", "--vendor-id", "0x000c03"],
                           check=False, capture_output=True, timeout=10)
            info = subprocess.run(["cec-ctl", "-d", dev], capture_output=True, text=True, timeout=10).stdout
            pa = next((ln.split(":", 1)[1].strip() for ln in info.splitlines()
                       if "Physical Address" in ln), None)
            if pa and pa != "f.f.f.f":
                # Vraag de tv om naar deze HDMI-ingang te schakelen
                subprocess.run(["cec-ctl", "-d", dev, "--to", "0", "--active-source", f"phys-addr={pa}"],
                               check=False, capture_output=True, timeout=10)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass


def find_cec_devices():
    """Alle invoerapparaten die op een afstandsbediening lijken (hebben KEY_OK of KEY_SELECT).

    Op de Pi 5 zijn er meerdere 'hdmi'-apparaten (CEC van beide poorten, HDMI-jack);
    alleen naar de eerste luisteren ging mis: dan kwamen pijltjes rauw door en OK niet.
    """
    out = []
    for path in list_devices():
        try:
            d = InputDevice(path)
        except OSError:
            continue
        if d.name == "iptv-remote":
            continue
        keys = set(d.capabilities().get(e.EV_KEY, []))
        name = d.name.lower()
        if ("hdmi" in name or "cec" in name) and (e.KEY_OK in keys or e.KEY_SELECT in keys):
            out.append(d)
        else:
            d.close()
    return out


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s cec %(message)s")
    register_cec()
    ui = UInput({e.EV_KEY: sorted(set(MAP.values()))}, name="iptv-remote")
    while True:
        devs = find_cec_devices()
        if not devs:
            log.info("Geen CEC-invoerapparaat gevonden; opnieuw over 10 s (staat SimpLink aan op de tv?)")
            time.sleep(10)
            register_cec()
            continue
        grabbed = {}
        for d in devs:
            try:
                d.grab()
                grabbed[d.fd] = d
                log.info("Luistert naar %s (%s)", d.name, d.path)
            except OSError as err:
                log.warning("Kan %s niet pakken: %s", d.path, err)
        try:
            while grabbed:
                r, _, _ = select.select(list(grabbed), [], [], 30)
                for fd in r:
                    for ev in grabbed[fd].read():
                        if ev.type != e.EV_KEY:
                            continue
                        out = MAP.get(ev.code)
                        if out is None:
                            if ev.value == 1:
                                log.info("Onbekende toets %s", ev.code)
                            continue
                        # 1 = ingedrukt, 2 = herhaling, 0 = losgelaten
                        ui.write(e.EV_KEY, out, ev.value)
                        ui.syn()
                if not r:
                    now = find_cec_devices()
                    changed = len(now) != len(grabbed)
                    for d in now:
                        d.close()
                    if changed:
                        break  # apparaat bijgekomen of verdwenen: opnieuw indelen
        except OSError as err:
            log.warning("CEC-apparaat weg (%s), opnieuw zoeken", err)
            time.sleep(3)
        finally:
            for d in grabbed.values():
                try:
                    d.ungrab()
                except OSError:
                    pass
                d.close()


if __name__ == "__main__":
    main()
