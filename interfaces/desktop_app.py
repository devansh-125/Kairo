"""Kairo on the desktop: a round button that always stays on the right edge of the
screen, and a side panel to chat with Kairo and watch what it does, live.

Layer 5 (interface). Click the button to open or hide the panel. Drag the button
up or down to move it. Right-click it to quit. The panel can be moved, resized
or closed; the button stays. Only one copy runs at a time. It can never change
Kairo's settings (D-17). I can approve DANGEROUS actions here, but only by clicking
Approve on a card built from the ticket (D-25). Starts with Windows (Startup folder).
Because it is always running, it also empties Kairo's own trash of items older than
24 hours, at start and every hour (D-24).
Run:  .\\dashboard     (or: uv run python -m interfaces.desktop_app)
"""

import ctypes
import threading
import tkinter as tk
from collections.abc import Callable
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import Any

from agent.activity_log import log_file
from agent.trash import purge_old_trash, trash_dir
from interfaces.call_view import CallView
from interfaces.chat_view import ChatView
from interfaces.dashboard import (
    COLORS, FONT, ActivityView, LogReader, access_box, apply_style, status_line, ui_scale,
)

REFRESH_MS = 1000
PURGE_EVERY_MS = 60 * 60 * 1000  # empty Kairo's old trash every hour
MAX_EVENTS_KEPT = 5000

# Sizes in normal (96-dpi) pixels. They are multiplied by ui_scale(), so they look the same at any Windows scaling.
PANEL_WIDTH = 760
PANEL_HEIGHT = 640  # close to square, so the whole log line fits
BUTTON_SIZE = 42
EDGE_GAP = 6
TRANSPARENT = "#010203"  # a color nobody uses: Windows makes it see-through, so the button looks round
MODES = [("Chat", "💬"), ("Voice", "🎤"), ("Call", "📞")]


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """The screen without the taskbar: (left, top, right, bottom)."""
    try:
        rect = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
        return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 48


class Launcher:
    """The round 'K' button. Always on top, always on the right edge. Its ring turns green while Kairo works."""

    def __init__(self, root: tk.Tk, on_click: Callable[[], None], on_quit: Callable[[], None]) -> None:
        self.on_click = on_click
        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)  # no title bar, no taskbar icon
        self.window.attributes("-topmost", True)
        self.window.configure(bg=TRANSPARENT)
        self.window.attributes("-transparentcolor", TRANSPARENT)

        scale = ui_scale(root)
        size = round(BUTTON_SIZE * scale)
        _, top, right, bottom = work_area(root)
        self.x = right - size - round(EDGE_GAP * scale)
        self.window.geometry(f"{size}x{size}+{self.x}+{(top + bottom - size) // 2}")

        self.canvas = tk.Canvas(self.window, width=size, height=size, bg=TRANSPARENT,
                                highlightthickness=0, cursor="hand2")
        self.canvas.pack()
        ring_width = max(2, round(2.5 * scale))
        self.ring = self.canvas.create_oval(ring_width, ring_width, size - ring_width, size - ring_width,
                                            fill=COLORS["accent"], outline=COLORS["border"], width=ring_width)
        self.canvas.create_text(size // 2, size // 2, text="K", fill="#ffffff", font=(FONT, 15, "bold"))

        self.menu = tk.Menu(self.window, tearoff=False)
        self.menu.add_command(label="Open / hide Kairo", command=on_click)
        self.menu.add_separator()
        self.menu.add_command(label="Quit Kairo desktop", command=on_quit)

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", lambda event: self.menu.tk_popup(event.x_root, event.y_root))
        self._press_y = 0
        self._window_y = 0
        self._dragged = False

    def set_busy(self, busy: bool) -> None:
        self.canvas.itemconfigure(self.ring, outline=COLORS["busy"] if busy else COLORS["border"])

    def _press(self, event: tk.Event) -> None:
        self._press_y, self._window_y, self._dragged = event.y_root, self.window.winfo_y(), False

    def _drag(self, event: tk.Event) -> None:
        """Move the button up or down along the right edge (never away from it)."""
        moved = event.y_root - self._press_y
        if abs(moved) > 4:
            self._dragged = True
            self.window.geometry(f"+{self.x}+{self._window_y + moved}")

    def _release(self, _event: tk.Event) -> None:
        if not self._dragged:
            self.on_click()


class KairoApp:
    """The side panel (status, access, Chat and Activity tabs) plus the launcher button."""

    def __init__(self, root: tk.Tk | tk.Toplevel, ask_function: Any = None, voice_factory: Any = None) -> None:
        self.root = root
        self.reader = LogReader(log_file())
        self.events: list[dict[str, Any]] = []
        apply_style(root)
        self._build_panel(ask_function, voice_factory)
        self.launcher = Launcher(root, on_click=self.toggle_panel, on_quit=root.destroy)
        root.protocol("WM_DELETE_WINDOW", self.hide_panel)  # closing the panel only hides it
        self.hide_panel()
        self.refresh()
        self.trash_folder = trash_dir()  # decided now, never later inside the thread (see DEVLOG)
        self.purge_trash()

    def purge_trash(self) -> None:
        """Remove what has been in Kairo's own trash longer than 24 hours (D-24). Now, then every hour.

        Runs in a background thread, so a big folder being removed never freezes the panel.
        """
        threading.Thread(target=_purge_quietly, args=(self.trash_folder,), daemon=True).start()
        self.root.after(PURGE_EVERY_MS, self.purge_trash)

    def _build_panel(self, ask_function: Any, voice_factory: Any) -> None:
        root = self.root
        scale = ui_scale(root)
        pad = round(16 * scale)
        root.title("Kairo")
        root.configure(bg=COLORS["background"])
        self.icon = make_icon()  # kept on self, so Python does not throw the image away
        root.iconphoto(True, self.icon)
        root.minsize(round(520 * scale), round(460 * scale))
        width, height = round(PANEL_WIDTH * scale), round(PANEL_HEIGHT * scale)
        _, top, right, bottom = work_area(root)
        height = min(height, bottom - top - round(60 * scale))
        x = right - round((BUTTON_SIZE + 3 * EDGE_GAP) * scale) - width
        y = top + (bottom - top - height) // 2
        root.geometry(f"{width}x{height}+{x}+{y}")

        header = tk.Frame(root, bg=COLORS["background"])
        header.pack(fill="x", padx=pad, pady=(round(14 * scale), round(4 * scale)))
        logo_size = round(34 * scale)
        logo = tk.Canvas(header, width=logo_size, height=logo_size, bg=COLORS["background"], highlightthickness=0)
        logo.create_oval(1, 1, logo_size - 1, logo_size - 1, fill=COLORS["accent"], outline="")
        logo.create_text(logo_size // 2, logo_size // 2, text="K", fill="#ffffff", font=(FONT, 12, "bold"))
        logo.pack(side="left", padx=(0, round(10 * scale)))
        title = tk.Frame(header, bg=COLORS["background"])
        title.pack(side="left")
        tk.Label(title, text="Kairo", font=(FONT, 15, "bold"), fg=COLORS["text"],
                 bg=COLORS["background"]).pack(anchor="w")
        tk.Label(title, text="your personal PC assistant", font=(FONT, 8), fg=COLORS["muted"],
                 bg=COLORS["background"]).pack(anchor="w")
        self.badge = tk.Label(header, font=(FONT, 9, "bold"), padx=round(10 * scale), pady=round(3 * scale))
        self.badge.pack(side="left", padx=round(14 * scale), anchor="n", pady=(round(4 * scale), 0))
        self.mode_buttons = self._build_mode_switch(header, scale)
        self.mode_buttons_frame = self.mode_buttons["Chat"].master
        self.mode_buttons_frame.pack(side="right")
        self.status = tk.Label(root, font=(FONT, 9), fg=COLORS["muted"], bg=COLORS["background"],
                               anchor="w", justify="left")
        self.status.pack(fill="x", padx=pad, pady=(0, round(10 * scale)))
        self.status.bind("<Configure>", lambda e: self.status.configure(wraplength=e.width))
        self.pad = pad
        self.access = access_box(root, wrap_pixels=width - round(200 * scale))
        self.access.pack(fill="x", padx=pad, pady=(0, round(12 * scale)))

        # The footer is packed BEFORE the tabs, at the bottom, so the tabs can never squeeze it away.
        tk.Label(root, text="Kairo can never change its own settings from here.", font=(FONT, 8),
                 fg=COLORS["muted"], bg=COLORS["background"], anchor="w").pack(
                     side="bottom", fill="x", padx=pad, pady=(round(6 * scale), round(10 * scale)))
        self.tabs = ttk.Notebook(root, takefocus=False)
        self.tabs.pack(fill="both", expand=True, padx=pad)
        fakes = {"ask_function": ask_function, "voice_factory": voice_factory}  # tests pass fakes; real use passes none
        self.chat = ChatView(self.tabs, **{name: fake for name, fake in fakes.items() if fake is not None})
        self.activity = ActivityView(self.tabs)
        self.tabs.add(self.chat, text="Chat")
        self.tabs.add(self.activity, text="Activity")
        self.call_view = CallView(root, self.chat, on_hang_up=self.hang_up)  # shown only during a call
        self.chat.on_call_event = self._on_call_event
        dark_title_bar(root)

    def _build_mode_switch(self, parent: tk.Misc, scale: float) -> dict[str, tk.Button]:
        """Chat / Voice / Talk (D-18). The active mode is highlighted."""
        frame = tk.Frame(parent, bg=COLORS["raised"])
        buttons: dict[str, tk.Button] = {}
        for mode, icon in MODES:
            button = tk.Button(frame, text=f"{icon}  {mode}", font=(FONT, 9, "bold"), relief="flat", bd=0,
                               command=lambda name=mode: self.choose_mode(name), cursor="hand2",
                               padx=round(12 * scale), pady=round(5 * scale))
            button.pack(side="left", padx=1, pady=1)
            buttons[mode] = button
        self._highlight_mode(buttons, "Chat")
        return buttons

    def choose_mode(self, mode: str) -> None:
        """Switch between typing (Chat), one spoken question (Voice) and a hands-free call (Call)."""
        self._highlight_mode(self.mode_buttons, mode)
        if mode == "Call":
            self._show_call_screen()
            self.chat.set_mode("call")
        else:
            self._show_tabs()
            self.tabs.select(self.chat)
            self.chat.set_mode(mode.lower())

    def hang_up(self) -> None:
        """The End button: the chat ends the call, then tells us ("ended") to switch the screen back."""
        self.chat.end_call()

    def _on_call_event(self, kind: str, text: Any) -> None:
        self.call_view.handle(kind, text)
        if kind == "ended":
            self._show_tabs()
            self._highlight_mode(self.mode_buttons, "Chat")

    def _show_call_screen(self) -> None:
        """During a call: hide the access box and tabs, show the big orb."""
        self.access.pack_forget()
        self.tabs.pack_forget()
        self.call_view.pack(fill="both", expand=True, padx=self.pad)
        self.call_view.start()

    def _show_tabs(self) -> None:
        if self.call_view.winfo_manager():
            self.call_view.stop()
            self.call_view.pack_forget()
            self.access.pack(fill="x", padx=self.pad, pady=(0, round(12 * ui_scale(self.root))))
            self.tabs.pack(fill="both", expand=True, padx=self.pad)

    @staticmethod
    def _highlight_mode(buttons: dict[str, tk.Button], active: str) -> None:
        for mode, button in buttons.items():
            on = mode == active
            button.configure(bg=COLORS["accent"] if on else COLORS["raised"], fg="#ffffff" if on else COLORS["muted"],
                             activebackground=COLORS["accent_light"] if on else COLORS["border"],
                             activeforeground="#ffffff")

    def toggle_panel(self) -> None:
        if self.root.state() == "withdrawn":
            self.show_panel()
        else:
            self.hide_panel()

    def show_panel(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.chat.focus_input()

    def hide_panel(self) -> None:
        self.root.withdraw()

    def refresh(self) -> None:
        """Every second: read new log lines, update the Activity tab, the status and the button ring."""
        if not self.root.winfo_exists():
            return  # the window was closed: stop the loop
        new_events = self.reader.read_new()
        self.events.extend(new_events)
        del self.events[:-MAX_EVENTS_KEPT]
        self.activity.show(new_events, self.events)
        text, busy = status_line(self.events, datetime.now())
        self.status.configure(text=text, fg=COLORS["text"] if busy else COLORS["muted"])
        if self.chat.mode == "call":
            self.badge.configure(text="📞  In call", fg="#ffffff", bg=COLORS["accent"])
        else:
            self.badge.configure(text="●  Working" if busy else "○  Idle",
                                 fg=COLORS["background"] if busy else COLORS["muted"],
                                 bg=COLORS["busy"] if busy else COLORS["raised"])
        self.launcher.set_busy(busy)
        self.root.after(REFRESH_MS, self.refresh)


def dark_title_bar(window: tk.Tk) -> None:
    """Ask Windows 11 for a dark title bar in Kairo's background color (instead of the white one)."""
    try:
        window.update_idletasks()
        handle = ctypes.windll.user32.GetParent(window.winfo_id())
        dark = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        red, green, blue = (int(COLORS["background"][i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_int(blue << 16 | green << 8 | red)  # Windows wants the color as 0x00BBGGRR
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 35, ctypes.byref(color), ctypes.sizeof(color))
    except (AttributeError, OSError):
        pass  # older Windows: keep the normal title bar


def make_icon(size: int = 32) -> tk.PhotoImage:
    """A small purple circle as the window icon, instead of the tkinter feather."""
    icon = tk.PhotoImage(width=size, height=size)
    middle = (size - 1) / 2
    for y in range(size):
        row = [COLORS["accent"] if (x - middle) ** 2 + (y - middle) ** 2 <= middle**2 else "" for x in range(size)]
        for x, color in enumerate(row):
            if color:
                icon.put(color, (x, y))
    return icon


def _purge_quietly(folder: Path) -> None:
    """A failed clean-up (a file in use) is tried again next hour; it must never crash the panel."""
    try:
        purge_old_trash(folder=folder)
    except OSError:
        pass


def already_running() -> bool:
    """True if another Kairo desktop is open. Uses a named Windows lock (a mutex) that lives while we run."""
    global _single_instance_lock
    _single_instance_lock = ctypes.windll.kernel32.CreateMutexW(None, False, "Kairo.Desktop.SingleInstance")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


_single_instance_lock = None


def main() -> None:
    """Start the button and the hidden panel, unless Kairo desktop is already running."""
    if already_running():
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-resolution screens
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    KairoApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
