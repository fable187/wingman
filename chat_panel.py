"""A small always-on-top chat panel for text you need exactly: commands, code, paths, URLs.

Wingman speaks normally and puts the exact text here instead of spelling it out. The newest item is
also copied to the clipboard, so you can paste straight away. It appears without taking focus from
whatever you're typing in, and closing it just hides it until the next message.

It also draws the pointer: a glowing ring on your real screen around something Wingman wants you to
find ("the Save button, bottom right"). The ring can't be clicked (clicks go straight through to
what's underneath), never takes focus, and fades after a few seconds.

Tk runs on its own thread; other threads only call ChatPanel.show() / point(), which hand work over
via a queue.
"""

from __future__ import annotations

import ctypes
import math
import os
import queue
import threading
import time
import tkinter as tk

MAX_ITEMS = 30
BG, FG, MUTED, CODE_BG, ACCENT = "#1e1f22", "#e6e6e6", "#9a9ca3", "#2b2d31", "#5865f2"
OFF_RED = "#da373c"  # Mic / Screen turned off
# Pointer ring: amber with a dark edge, so it shows up on both white portal pages and dark themes.
RING, RING_EDGE, KEY = "#ffb000", "#1b1b1b", "#ff00fe"  # KEY is the see-through colour
POINT_SECONDS = 6.0
SW_SHOWNOACTIVATE = 4
GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x80000, 0x20, 0x80, 0x8
HWND_TOPMOST, SWP_FLAGS = -1, 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
# 64-bit handles: without argtypes ctypes passes -1 as a 32-bit int and the call silently fails.
from ctypes import wintypes as _w

ctypes.windll.user32.SetWindowPos.argtypes = [_w.HWND, _w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
ctypes.windll.user32.SetWindowPos.restype = _w.BOOL


class ChatPanel:
    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="chat-panel")
        self.thread.start()
        self.ready.wait(5)

    # --- called from any thread
    def show(self, text: str, copy: bool = True) -> None:
        self.q.put(("show", text, copy))

    def point(self, x: int, y: int, label: str = "") -> None:
        """Ring the spot at screen pixel (x, y), with an optional short label beside it."""
        self.q.put(("point", x, y, label))

    def clear_point(self) -> None:
        self.q.put(("clear",))

    def set_brains(self, choices: list[tuple[str, str, bool]], current: str, on_pick) -> None:
        """Show a row of model buttons. choices: (key, label, available). on_pick(key) is called on
        the Tk thread, so it must hand real work to another thread."""
        self.q.put(("brains", choices, current, on_pick))

    def set_current_brain(self, key: str) -> None:
        self.q.put(("current", key))

    def set_local_models(self, choices: list[tuple[str, str]], current: str, on_pick) -> None:
        """Make the Local button open a list of local models. choices: (model id, label). on_pick(id) is
        called on the Tk thread, so it must hand real work to another thread. With no choices, Local
        is a plain button again."""
        self.q.put(("locals", choices, current, on_pick))

    def set_current_local(self, model: str) -> None:
        self.q.put(("local", model))

    def set_voices(self, choices: list[tuple[str, str, str]], current: str, on_pick) -> None:
        """A Voice row that opens a grid of voices. choices: (key, label, accent). on_pick(key) is
        called on the Tk thread, so it must hand real work to another thread."""
        self.q.put(("voices", choices, current, on_pick))

    def set_current_voice(self, key: str) -> None:
        self.q.put(("voice", key))

    def set_controls(self, mic_on: bool, screen_on: bool, follow: int, follow_choices: list[tuple[int, str]],
                     on_mic, on_screen, on_follow, keys: tuple[str, str] = ("", "")) -> None:
        """A row with Mic and Screen toggles and the follow-along pace. The callbacks run on the Tk
        thread, so they must hand real work to another thread. keys: the hotkeys, shown when hovered."""
        self.q.put(("controls", mic_on, screen_on, follow, follow_choices, on_mic, on_screen, on_follow, keys))

    def set_controls_state(self, mic_on: bool, screen_on: bool, follow: int) -> None:
        self.q.put(("controls_state", mic_on, screen_on, follow))

    def set_info(self, text: str) -> None:
        """Short text beside the model buttons, e.g. this session's cost."""
        self.q.put(("info", text))

    def set_spend(self, text: str) -> None:
        """'Spent $12.30 since 1 Dec', on the Voice row, beside the Reset button."""
        self.q.put(("spend", text))

    def set_spend_reset(self, on_reset) -> None:
        """Show the Reset button. It takes two clicks (a stray click can't wipe the count; a dialog would
        take focus). on_reset() runs on the Tk thread, so it must hand real work to another thread."""
        self.q.put(("spend_reset", on_reset))

    def set_build(self, text: str) -> None:
        """One line of Claude Code build progress under the model buttons; empty hides it."""
        self.q.put(("build", text))

    def reveal(self) -> None:
        """Show the panel now, even with nothing new in it."""
        self.q.put(("reveal",))

    # --- Tk thread only
    def _run(self) -> None:
        prev = ctypes.windll.user32.GetForegroundWindow()
        self.root = root = tk.Tk()
        root.withdraw()
        root.title(os.environ.get("WINGMAN_NAME", "Wingman"))
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._hide)  # close = hide until the next message
        scale = root.winfo_fpixels("1i") / 72
        self.w, self.h = int(330 * scale), int(270 * scale)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(head, text="Commands and text to copy", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.status = tk.Label(head, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.status.pack(side="right")
        # Privacy and pacing: Mic and Screen toggles (red when off), and how often it follows along.
        self.control_bar = tk.Frame(root, bg=BG)
        self.control_bar.pack(fill="x", padx=10, pady=(0, 2))
        self.mic_button: tk.Label | None = None
        self.screen_button: tk.Label | None = None
        self.follow_buttons: dict[int, tk.Label] = {}
        self.control_keys = ("", "")
        # Model picker: plain labels that act as buttons. A dropdown would need keyboard focus,
        # which this panel never takes.
        self.brain_bar = tk.Frame(root, bg=BG)
        self.brain_bar.pack(fill="x", padx=10, pady=(0, 2))
        self.brain_buttons: dict[str, tk.Label] = {}
        self.brain_available: dict[str, bool] = {}
        self.info = tk.Label(self.brain_bar, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.info.pack(side="right")
        # Local model list: opened from the Local button, laid out like the voice grid.
        self.local_grid = tk.Frame(root, bg=BG)
        self.local_buttons: dict[str, tk.Label] = {}
        self.local_current = ""
        self.local_open = False
        # Voice picker: the row shows the current voice; clicking it opens a grid of them in the panel
        # (a separate popup window would fight the no-focus rules).
        self.voice_bar = tk.Frame(root, bg=BG)
        self.voice_bar.pack(fill="x", padx=10, pady=(0, 2))
        self.voice_grid = tk.Frame(root, bg=BG)
        self.voice_buttons: dict[str, tk.Label] = {}
        self.voice_labels: dict[str, str] = {}
        self.voice_current = ""
        self.voice_open = False
        self.voice_toggle: tk.Label | None = None
        # Spending since the last Reset, at the right of the Voice row (kept when the voices are rebuilt).
        self.spend_box = tk.Frame(self.voice_bar, bg=BG)
        self.spend_box.pack(side="right")
        self.spend_reset = tk.Label(self.spend_box, text="Reset", bg=CODE_BG, fg=FG, font=("Segoe UI", 8),
                                    padx=5, pady=0, cursor="hand2")
        self.spend_label = tk.Label(self.spend_box, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.spend_label.pack(side="left", padx=(0, 4))
        self.spend_armed = None  # the pending "click again" timer
        # Claude Code build progress, shown only while there's a build.
        self.build = tk.Label(root, text="", bg=BG, fg="#f0b232", font=("Segoe UI", 9), anchor="w",
                              justify="left", wraplength=int(310 * scale))
        self.build_after = self.voice_bar

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=(10, 4), pady=(2, 10))
        self.log = tk.Text(body, bg=BG, fg=FG, bd=0, highlightthickness=0, wrap="word",
                           font=("Segoe UI", 10), padx=0, pady=0, cursor="arrow")
        bar = tk.Scrollbar(body, command=self.log.yview)
        self.log.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("time", foreground=MUTED, font=("Segoe UI", 8))
        self.log.tag_configure("code", background=CODE_BG, font=("Cascadia Mono", 10),
                               lmargin1=6, lmargin2=6, rmargin=6, spacing1=4, spacing3=4)
        self.log.configure(state="disabled")
        self.items = 0
        # Never take keyboard focus, even when clicked (Copy and scrolling still work): it sits beside
        # whatever they're typing in, like a notification.
        root.update_idletasks()
        self.hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        u = ctypes.windll.user32
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, u.GetWindowLongW(self.hwnd, GWL_EXSTYLE) | WS_EX_NOACTIVATE)
        try:  # dark title bar to match (DWMWA_USE_IMMERSIVE_DARK_MODE)
            on = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(_w.HWND(self.hwnd), 20, ctypes.byref(on), 4)
        except OSError:
            pass
        # Creating a Tk window grabs focus even while hidden; hand it straight back.
        if prev and u.GetForegroundWindow() != prev:
            u.SetForegroundWindow(prev)
        self.pointer = Pointer(root)
        self.ready.set()
        root.after(50, self._poll)
        root.mainloop()

    def _poll(self) -> None:
        try:
            while True:
                kind, *args = self.q.get_nowait()
                if kind == "show":
                    self._add(*args)
                elif kind == "point":
                    self.pointer.show(*args)
                elif kind == "clear":
                    self.pointer.hide()
                elif kind == "brains":
                    self._make_brains(*args)
                elif kind == "current":
                    self._mark_brain(*args)
                elif kind == "locals":
                    self._make_locals(*args)
                elif kind == "local":
                    self._mark_local(*args)
                elif kind == "voices":
                    self._make_voices(*args)
                elif kind == "voice":
                    self._mark_voice(*args)
                elif kind == "controls":
                    self._make_controls(*args)
                elif kind == "controls_state":
                    self._mark_controls(*args)
                elif kind == "spend":
                    self.spend_label.configure(text=args[0])
                elif kind == "spend_reset":
                    self.on_reset = args[0]
                    self.spend_reset.pack(side="left")
                    self.spend_reset.bind("<Button-1>", lambda e: self._click_reset(self.on_reset))
                elif kind == "info":
                    self.info.configure(text=args[0])
                elif kind == "reveal":
                    self._appear()
                elif kind == "build":
                    text = args[0]
                    if text:
                        self.build.configure(text="Claude Code: " + text)
                        if not self.build.winfo_ismapped():
                            self.build.pack(fill="x", padx=10, pady=(0, 2), after=self.build_after)
                    else:
                        self.build.pack_forget()
        except queue.Empty:
            pass
        self.root.after(50, self._poll)

    def _add(self, text: str, copy: bool) -> None:
        text = text.strip("\n")
        log = self.log
        log.configure(state="normal")
        if self.items:
            log.insert("end", "\n")
        log.insert("end", time.strftime("%H:%M") + "  ", "time")
        btn = tk.Button(log, text="Copy", bg=ACCENT, fg="white", activebackground=ACCENT, bd=0,
                        font=("Segoe UI", 8), padx=6, cursor="hand2",
                        command=lambda t=text: self._copy(t))
        log.window_create("end", window=btn)
        log.insert("end", "\n")
        log.insert("end", text + "\n", "code")
        self.items += 1
        if self.items > MAX_ITEMS:  # drop the oldest item
            log.delete("1.0", log.search("\n\n", "1.0") + "+2c")
            self.items -= 1
        log.configure(state="disabled")
        log.see("end")
        if copy:
            self._copy(text)
        self._appear()

    def _click_reset(self, on_reset) -> None:
        """First click arms it for 4 seconds ("Sure?"); a second click in that time resets."""
        def disarm() -> None:
            self.spend_armed = None
            self.spend_reset.configure(text="Reset", bg=CODE_BG)

        if self.spend_armed is None:
            self.spend_reset.configure(text="Sure? Click again", bg=OFF_RED)
            self.spend_armed = self.root.after(4000, disarm)
            return
        self.root.after_cancel(self.spend_armed)
        disarm()
        self.status.configure(text="spending count reset")
        self.root.after(4000, lambda: self.status.configure(text=""))
        on_reset()

    def _make_controls(self, mic_on, screen_on, follow, follow_choices, on_mic, on_screen, on_follow, keys) -> None:
        for w in self.control_bar.winfo_children():
            w.destroy()
        self.follow_buttons.clear()
        self.control_keys = keys
        button = lambda text: tk.Label(self.control_bar, text=text, bg=CODE_BG, fg=FG, font=("Segoe UI", 9),
                                       padx=7, pady=1, cursor="hand2")
        self.mic_button = button("Mic")
        self.mic_button.pack(side="left", padx=(0, 3))
        self.mic_button.bind("<Button-1>", lambda e: on_mic())
        self.screen_button = button("Screen")
        self.screen_button.pack(side="left", padx=(0, 10))
        self.screen_button.bind("<Button-1>", lambda e: on_screen())
        # Hovering shows the hotkey in the status line (no tooltips in plain Tk).
        for b, key in ((self.mic_button, keys[0]), (self.screen_button, keys[1])):
            if key:
                b.bind("<Enter>", lambda e, k=key: self.status.configure(text=k))
                b.bind("<Leave>", lambda e: self.status.configure(text=""))
        tk.Label(self.control_bar, text="Follow", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        for seconds, label in follow_choices:
            b = tk.Label(self.control_bar, text=label, bg=CODE_BG, fg=FG, font=("Segoe UI", 9), padx=6, pady=1, cursor="hand2")
            b.pack(side="left", padx=(0, 3))
            b.bind("<Button-1>", lambda e, s=seconds: on_follow(s))
            self.follow_buttons[seconds] = b
        # A pace set by voice that has no button ("every 2 minutes"): shown as its own highlighted chip.
        self.follow_custom = tk.Label(self.control_bar, text="", bg=ACCENT, fg="white", font=("Segoe UI", 9), padx=6, pady=1)
        self._mark_controls(mic_on, screen_on, follow)

    def _mark_controls(self, mic_on: bool, screen_on: bool, follow: int) -> None:
        if self.mic_button:
            self.mic_button.configure(text="Mic" if mic_on else "Mic off",
                                      bg=ACCENT if mic_on else OFF_RED, fg="white")
        if self.screen_button:
            self.screen_button.configure(text="Screen" if screen_on else "Screen off",
                                         bg=ACCENT if screen_on else OFF_RED, fg="white")
        for seconds, b in self.follow_buttons.items():
            on = seconds == follow
            b.configure(bg=ACCENT if on else CODE_BG, fg="white" if on else (FG if screen_on else MUTED))
        custom = getattr(self, "follow_custom", None)
        if custom is not None:
            if follow in self.follow_buttons:
                custom.pack_forget()
            else:
                custom.configure(text=f"{follow // 60}m" if follow % 60 == 0 else f"{follow}s")
                custom.pack(side="left", padx=(0, 3))

    def _make_brains(self, choices, current: str, on_pick) -> None:
        for b in self.brain_buttons.values():
            b.destroy()
        self.brain_buttons.clear()
        if not getattr(self, "brain_title", None):
            self.brain_title = tk.Label(self.brain_bar, text="Model", bg=BG, fg=MUTED, font=("Segoe UI", 9))
            self.brain_title.pack(side="left", padx=(0, 6))
        for key, label, available in choices:
            b = tk.Label(self.brain_bar, text=label, bg=CODE_BG, fg=FG if available else MUTED,
                         font=("Segoe UI", 9), padx=7, pady=1, cursor="hand2" if available else "arrow")
            b.pack(side="left", padx=(0, 3))
            if available and key == "local":
                # With a list of local models, Local opens it; without one it just switches.
                b.bind("<Button-1>", lambda e: self._toggle_locals() if self.local_buttons else on_pick("local"))
            elif available:
                b.bind("<Button-1>", lambda e, k=key: on_pick(k))
            self.brain_buttons[key] = b
            self.brain_available[key] = available
        if self.local_buttons and "local" in self.brain_buttons:
            self.brain_buttons["local"].configure(text="Local ▾")
        self._mark_brain(current)

    def _make_locals(self, choices, current: str, on_pick) -> None:
        for w in self.local_grid.winfo_children():
            w.destroy()
        self.local_buttons.clear()

        def pick(model: str) -> None:
            self._toggle_locals(False)
            on_pick(model)

        cols = 2
        for i, (model, label) in enumerate(choices):
            b = tk.Label(self.local_grid, text=label, bg=CODE_BG, fg=FG, font=("Segoe UI", 9),
                         padx=5, pady=1, cursor="hand2", anchor="w")
            b.grid(row=i // cols, column=i % cols, sticky="ew", padx=(0, 3), pady=(0, 3))
            b.bind("<Button-1>", lambda e, m=model: pick(m))
            self.local_buttons[model] = b
        for c in range(cols):
            self.local_grid.columnconfigure(c, weight=1)
        if "local" in self.brain_buttons:
            self.brain_buttons["local"].configure(text="Local ▾" if choices else "Local")
        if not choices:
            self._toggle_locals(False)
        self._mark_local(current)

    def _toggle_locals(self, show: bool | None = None) -> None:
        show = (not self.local_open) if show is None else show
        if show and not self.local_open:
            self.local_grid.pack(fill="x", padx=10, pady=(0, 2), after=self.brain_bar)
        elif not show and self.local_open:
            self.local_grid.pack_forget()
        self.local_open = show
        if "local" in self.brain_buttons and self.local_buttons:
            self.brain_buttons["local"].configure(text="Local ▴" if show else "Local ▾")

    def _mark_local(self, current: str) -> None:
        self.local_current = current
        for model, b in self.local_buttons.items():
            on = model == current
            b.configure(bg=ACCENT if on else CODE_BG, fg="white" if on else FG)

    def _mark_brain(self, current: str) -> None:
        for key, b in self.brain_buttons.items():
            on = key == current
            b.configure(bg=ACCENT if on else CODE_BG,
                        fg="white" if on else (FG if self.brain_available.get(key) else MUTED))

    def _make_voices(self, choices, current: str, on_pick) -> None:
        for w in list(self.voice_bar.winfo_children()) + list(self.voice_grid.winfo_children()):
            if w is not self.spend_box:
                w.destroy()
        self.voice_buttons.clear()
        tk.Label(self.voice_bar, text="Voice", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        self.voice_toggle = tk.Label(self.voice_bar, text="", bg=CODE_BG, fg=FG, font=("Segoe UI", 9),
                                     padx=7, pady=1, cursor="hand2")
        self.voice_toggle.pack(side="left")
        self.voice_toggle.bind("<Button-1>", lambda e: self._toggle_voices())
        self.voice_labels = {key: label for key, label, _ in choices}

        def pick(key: str) -> None:
            self._toggle_voices(False)
            on_pick(key)

        cols = 4
        for i, (key, label, accent) in enumerate(choices):
            b = tk.Label(self.voice_grid, text=f"{label} {accent}", bg=CODE_BG, fg=FG, font=("Segoe UI", 9),
                         padx=5, pady=1, cursor="hand2", anchor="w")
            b.grid(row=i // cols, column=i % cols, sticky="ew", padx=(0, 3), pady=(0, 3))
            b.bind("<Button-1>", lambda e, k=key: pick(k))
            self.voice_buttons[key] = b
        for c in range(cols):
            self.voice_grid.columnconfigure(c, weight=1)
        self._mark_voice(current)

    def _toggle_voices(self, show: bool | None = None) -> None:
        # A flag, not winfo_ismapped(): that only turns true once Tk has drawn the grid.
        show = (not self.voice_open) if show is None else show
        if show and not self.voice_open:
            self.voice_grid.pack(fill="x", padx=10, pady=(0, 2), after=self.voice_bar)
        elif not show and self.voice_open:
            self.voice_grid.pack_forget()
        self.voice_open = show
        self._mark_voice(self.voice_current)

    def _mark_voice(self, current: str) -> None:
        self.voice_current = current
        if self.voice_toggle:
            arrow = "▴" if self.voice_open else "▾"
            self.voice_toggle.configure(text=f"{self.voice_labels.get(current, 'Custom')} {arrow}")
        for key, b in self.voice_buttons.items():
            on = key == current
            b.configure(bg=ACCENT if on else CODE_BG, fg="white" if on else FG)

    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()  # make the clipboard hold it now, not lazily
        self.status.configure(text="copied to clipboard")
        self.root.after(4000, lambda: self.status.configure(text=""))

    def _hide(self) -> None:
        self.root.withdraw()
        self.visible = False

    def _appear(self) -> None:
        root = self.root
        if not getattr(self, "visible", False):
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            # Bottom-right corner, clear of the taskbar.
            root.geometry(f"{self.w}x{self.h}+{sw - self.w - 24}+{sh - self.h - 72}")
            root.update_idletasks()
            # The window never activates (WS_EX_NOACTIVATE); if Windows hands it focus anyway, give it back.
            u = ctypes.windll.user32
            prev = u.GetForegroundWindow()
            root.deiconify()
            root.update_idletasks()
            if prev and prev != self.hwnd and u.GetForegroundWindow() != prev:
                u.SetForegroundWindow(prev)
            self.visible = True
        # Always on top, without activating (Tk's -topmost attribute activates the window).
        ctypes.windll.user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)


class Pointer:
    """A borderless, see-through, click-through window holding a pulsing ring. Tk thread only."""

    R = 30  # ring radius at rest, in pixels at 100% scaling

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        r = int(self.R * self.scale)
        self.pad = int(r * 2.2)                     # room for the pulse
        self.label_w = int(260 * self.scale)        # room for the label to the right
        self.win = win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)                  # no title bar or border
        win.configure(bg=KEY)
        win.attributes("-transparentcolor", KEY)    # KEY pixels are fully see-through
        self.canvas = tk.Canvas(win, bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        win.update_idletasks()
        self.hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        u = ctypes.windll.user32
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, u.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
                         | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
        # Hidden from screen capture (you still see it), so Wingman's own screenshots never contain the ring:
        # otherwise follow-along reads its appearance as a screen change, and the brain sees a labelled ring
        # it may point at instead of the real thing. WDA_EXCLUDEFROMCAPTURE needs Windows 10 2004 or later.
        u.SetWindowDisplayAffinity(self.hwnd, 0x11)
        self.job = None
        self.started = 0.0
        self.where: tuple[int, int, str] | None = None

    def show(self, x: int, y: int, label: str = "") -> None:
        self.where = (x, y, label.strip()[:60])
        size = 2 * self.pad
        extra = self.label_w if self.where[2] else 0
        # Label to the right of the ring, or to the left near the right edge of the desktop.
        u = ctypes.windll.user32
        right_edge = u.GetSystemMetrics(76) + u.GetSystemMetrics(78)  # virtual screen left + width
        self.label_left = bool(extra) and x + self.pad + extra > right_edge
        self.cx = self.pad + (extra if self.label_left else 0)  # ring centre inside the window
        width, left, top = size + extra, x - self.cx, y - self.pad
        self.win.geometry(f"{width}x{size}")  # Tk sizes the canvas...
        prev = u.GetForegroundWindow()
        self.win.deiconify()
        self.win.update_idletasks()
        # ...but ignores positions for a borderless window, so place it directly (negative
        # coordinates are fine: monitors left of or above the main one). NOACTIVATE | SHOWWINDOW.
        u.SetWindowPos(self.hwnd, HWND_TOPMOST, left, top, width, size, 0x0010 | 0x0040)
        if prev and u.GetForegroundWindow() != prev:
            u.SetForegroundWindow(prev)
        self.started = time.time()
        if self.job is None:
            self._frame()

    def hide(self) -> None:
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        self.where = None
        self.canvas.delete("all")
        self.win.withdraw()

    def _frame(self) -> None:
        t = time.time() - self.started
        if self.where is None or t > POINT_SECONDS:
            self.hide()
            return
        c, p, cx, s = self.canvas, self.pad, self.cx, self.scale
        c.delete("all")
        r = self.R * s
        # Draw the eye in: a big ring shrinking onto the spot, twice, then a steady ring with a soft pulse.
        if t < 1.2:
            k = (t % 0.6) / 0.6
            rr = r * (2.0 - k)
        else:
            rr = r * (1.0 + 0.08 * math.sin((t - 1.2) * 5))
        w = 3 * s
        c.create_oval(cx - rr, p - rr, cx + rr, p + rr, outline=RING_EDGE, width=w + 4 * s)
        c.create_oval(cx - rr, p - rr, cx + rr, p + rr, outline=RING, width=w)
        label = self.where[2]
        if label:
            font = ("Segoe UI Semibold", 11)
            if self.label_left:
                item = c.create_text(cx - r - 18 * s, p, text=label, font=font, fill="#ffffff", anchor="e")
            else:
                item = c.create_text(cx + r + 18 * s, p, text=label, font=font, fill="#ffffff", anchor="w")
            x0, y0, x1, y1 = c.bbox(item)
            back = c.create_rectangle(x0 - 8 * s, y0 - 4 * s, x1 + 8 * s, y1 + 4 * s, fill=RING_EDGE, outline=RING, width=2)
            c.tag_lower(back, item)
        self.job = self.root.after(33, self._frame)


if __name__ == "__main__":  # quick look: python chat_panel.py
    p = ChatPanel()
    p.show('az group create --name rg-shoebox --location eastus')
    p.show('Get-ChildItem -Path $env:USERPROFILE\\Downloads | Sort-Object Length -Descending | Select-Object -First 10')
    time.sleep(30)
