"""A small always-on-top chat panel for text you need exactly: commands, code, paths, URLs.

Wingman speaks normally and puts the exact text here instead of spelling it out. The newest item is
also copied to the clipboard, so you can paste straight away. It appears without taking focus from
whatever you're typing in, and closing it just hides it until the next message.

Tk runs on its own thread; other threads only call ChatPanel.show(), which hands work over via a queue.
"""

from __future__ import annotations

import ctypes
import os
import queue
import threading
import time
import tkinter as tk

MAX_ITEMS = 30
BG, FG, MUTED, CODE_BG, ACCENT = "#1e1f22", "#e6e6e6", "#9a9ca3", "#2b2d31", "#5865f2"
SW_SHOWNOACTIVATE = 4
GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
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
        self.q.put((text, copy))

    # --- Tk thread only
    def _run(self) -> None:
        prev = ctypes.windll.user32.GetForegroundWindow()
        self.root = root = tk.Tk()
        root.withdraw()
        root.title(os.environ.get("WINGMAN_NAME", "Wingman"))
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._hide)  # close = hide until the next message
        scale = root.winfo_fpixels("1i") / 72
        self.w, self.h = int(330 * scale), int(200 * scale)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(head, text="Commands and text to copy", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.status = tk.Label(head, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.status.pack(side="right")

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
        self.ready.set()
        root.after(100, self._poll)
        root.mainloop()

    def _poll(self) -> None:
        try:
            while True:
                text, copy = self.q.get_nowait()
                self._add(text, copy)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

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


if __name__ == "__main__":  # quick look: python chat_panel.py
    p = ChatPanel()
    p.show('az group create --name rg-shoebox --location eastus')
    p.show('Get-ChildItem -Path $env:USERPROFILE\\Downloads | Sort-Object Length -Descending | Select-Object -First 10')
    time.sleep(30)
