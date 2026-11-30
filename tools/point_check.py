r"""Check the pointer ring lands where it should, on every monitor.

    uv run python tools\point_check.py

Rings the centre and the four corners of each monitor in turn, labelled, then the spot under your
mouse. Each should sit exactly on the spot it names. It also checks the ring's pixels on screen, that
clicks go through it, and that it never takes focus from the window you're in.
"""

import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import ctypes
import time

ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, same as Wingman

import mss

import chat_panel as cp

u = ctypes.windll.user32


def amber(c) -> bool:
    return c[0] > 200 and 140 < c[1] < 210 and c[2] < 80


def ring_visible(x: int, y: int) -> int:
    """In how many of 8 directions from (x, y) the ring shows up on screen, at about its radius
    (it pulses a little, so search a band). A ring centred somewhere else misses most of them."""
    r = cp.Pointer.R
    with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as s:
        shot = s.grab({"left": x - 2 * r, "top": y - 2 * r, "width": 4 * r, "height": 4 * r})
    dirs = [(1, 0), (-1, 0), (0, 1), (0, -1), (0.7071, 0.7071), (-0.7071, 0.7071), (0.7071, -0.7071), (-0.7071, -0.7071)]
    band = range(int(r * 0.8), int(r * 1.25))
    return sum(any(amber(shot.pixel(2 * r + round(dx * d), 2 * r + round(dy * d))) for d in band) for dx, dy in dirs)


def main() -> None:
    fg = u.GetForegroundWindow()
    panel = cp.ChatPanel()
    with mss.mss() as s:
        monitors = s.monitors[1:]
    m = 60  # inset from the edges
    spots = []
    for i, mon in enumerate(monitors, 1):
        l, t, w, h = mon["left"], mon["top"], mon["width"], mon["height"]
        spots += [(l + w // 2, t + h // 2, f"monitor {i} centre"), (l + m, t + m, f"monitor {i} top left"),
                  (l + w - m, t + m, f"monitor {i} top right"), (l + w - m, t + h - m, f"monitor {i} bottom right"),
                  (l + m, t + h - m, f"monitor {i} bottom left")]
    ok = True
    for x, y, label in spots:
        panel.point(x, y, label)
        time.sleep(1.5)  # past the shrinking intro
        hits = ring_visible(x, y)
        ok &= hits >= 6
        print(f"{label:<26} at {x},{y}: ring {'OK' if hits >= 6 else 'NOT SEEN'} ({hits}/8)")
    ex = u.GetWindowLongW(panel.pointer.hwnd, -20)
    through, noact = bool(ex & cp.WS_EX_TRANSPARENT), bool(ex & cp.WS_EX_NOACTIVATE)
    focus = u.GetForegroundWindow() == fg
    print(f"clicks go through: {through} | never activates: {noact} | your window kept focus: {focus}")
    ok &= through and noact and focus

    pt = ctypes.wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    print("\nNow the spot under your mouse, for 6 seconds. Move the mouse onto it: clicks go through.")
    panel.point(pt.x, pt.y, "your mouse was here")
    time.sleep(cp.POINT_SECONDS + 0.5)
    hidden = not u.IsWindowVisible(panel.pointer.hwnd)
    print(f"faded away afterwards: {hidden}")
    ok &= hidden
    print("\nall OK" if ok else "\nSOMETHING'S OFF: see above")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    import ctypes.wintypes  # noqa: F401  (POINT)

    main()
