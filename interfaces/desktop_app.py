"""Kairo on the desktop: a round button that always stays on the right edge of the
screen, and a side panel to chat with Kairo and watch what it does, live.

Layer 5 (interface). Click the button to open or hide the panel. Drag the button
up or down to move it. Right-click it to quit. The panel can be moved, resized
or closed; the button stays. Only one copy runs at a time. It can never change
Kairo's settings (D-17). I can approve DANGEROUS actions here, but only by clicking
Approve on a card built from the ticket (D-25). Starts with Windows (Startup folder).
Because it is always running, it also empties Kairo's own trash of items older than
24 hours, at start and every hour (D-24), and listens for the kill-switch key (Ctrl+Alt+K).
The Stop button (and the key) stops everything; it then becomes Resume (D-31).
It also listens for "Wake up Kairo" on the laptop's built-in mic (D-45, wake.py): a call then starts in the
BACKGROUND, so I can watch what Kairo does on my screen; the K button's ring shows the call, and a click on K
shows the call screen. A green dot on the K button means it is listening; right-click to turn it off.
It runs without a console (pythonw), so an error inside it goes to the activity log and the
footer, never into nothing; and it says when Kairo's code changed since it started (see DEVLOG).
Run:  .\\dashboard     (or: uv run python -m interfaces.desktop_app)
"""

import ctypes
import math
import queue
import threading
import tkinter as tk
import traceback
from collections.abc import Callable
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from types import TracebackType
from typing import Any

from agent import killswitch
from agent.activity_log import log_event, log_file
from agent.brain import LiveBrain
from agent.trash import purge_old_trash, trash_dir
from config import KILL_SWITCH_KEY, PROJECT_ROOT, WAKE_WORD
from interfaces.call_view import CallView
from interfaces.chat_view import ChatView
from interfaces.dashboard import (
    COLORS,
    FONT,
    ActivityView,
    LogReader,
    access_box,
    apply_style,
    status_line,
    ui_scale,
)
from interfaces.hotkey import HotkeyListener
from interfaces.wake import WakeListener, chime

REFRESH_MS = 1000
CHECK_WAKE_MS = 100              # how often the main thread looks for a "Wake up Kairo" from the listener
WAKE_NOT_STARTED = "“Wake up Kairo” is off (WAKE_WORD in config.py)."
WAKE_STATUS_ENTRY = 2            # the menu line that says what the wake word is doing
FRONT_MS = 1500                  # an approval card in a call puts the panel above every window this long
# During a call the K button's ring shows what the call is doing (a call started by voice runs in the background)
CALL_RING = {"connecting": "error", "listening": "accent_light", "transcribing": "error", "thinking": "error",
             "speaking": "busy", "muted": "muted", "error": "refused"}
PURGE_EVERY_MS = 60 * 60 * 1000  # empty Kairo's old trash every hour
UPDATE_CHECK_MS = 30 * 1000      # look for changed code every 30 seconds
MAX_EVENTS_KEPT = 5000
CODE_FOLDERS = ("agent", "interfaces", "servers")  # with config.py: the code a running panel has loaded
RESTART_HOW = "right-click the K button → Quit Kairo desktop, then run .\\dashboard"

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
    """The round 'K' button. Always on top, always on the right edge. Its ring turns green while Kairo works,
    and during a call it shows the call: purple listening, amber thinking, green speaking. While a send waits its
    countdown (D-64) it turns red and shows the seconds, and a click on it cancels the send."""

    def __init__(self, root: tk.Tk, on_click: Callable[[], None], on_quit: Callable[[], None],
                 on_wake_switch: Callable[[bool], None] = lambda on: None,
                 on_cancel: Callable[[], None] = lambda: None) -> None:
        self.on_click = on_click
        self.on_cancel = on_cancel
        self.counting = False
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
        ring_width = self.ring_width = max(2, round(2.5 * scale))
        self.ring = self.canvas.create_oval(ring_width, ring_width, size - ring_width, size - ring_width,
                                            fill=COLORS["accent"], outline=COLORS["border"], width=ring_width)
        self.letter = self.canvas.create_text(size // 2, size // 2, text="K", fill="#ffffff", font=(FONT, 15, "bold"))
        dot = round(11 * scale)  # green while Kairo listens for "Wake up Kairo" (D-45)
        self.wake_dot = self.canvas.create_oval(size - dot - 1, size - dot - 1, size - 1, size - 1, state="hidden",
                                                fill=COLORS["busy"], outline=COLORS["background"], width=2)

        self.menu = tk.Menu(self.window, tearoff=False)
        self.menu.add_command(label="Open / hide Kairo", command=on_click)
        self.menu.add_separator()
        self.menu.add_command(label=WAKE_NOT_STARTED, state="disabled")  # WAKE_STATUS_ENTRY: what it is doing
        self.wake_on = tk.BooleanVar(master=self.window, value=True)
        self.menu.add_checkbutton(label="Listen for “Wake up Kairo”", variable=self.wake_on,
                                  command=lambda: on_wake_switch(self.wake_on.get()))
        self.menu.add_separator()
        self.menu.add_command(label="Quit Kairo desktop", command=on_quit)

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", lambda event: self.menu.tk_popup(event.x_root, event.y_root))
        self._press_y = 0
        self._window_y = 0
        self._dragged = False

    def set_busy(self, busy: bool, call_state: str = "") -> None:
        """The ring: green while Kairo works; during a call, the call's state, twice as thick."""
        color = CALL_RING.get(call_state) or ("busy" if busy else "border")
        width = self.ring_width * (2 if call_state else 1)
        self.canvas.itemconfigure(self.ring, outline=COLORS[color], width=width)

    def show_countdown(self, seconds: int | None) -> None:
        """A send waits (D-64): red, with the seconds left. None: back to the plain K."""
        self.counting = seconds is not None
        self.canvas.itemconfigure(self.letter, text="K" if seconds is None else str(seconds))
        self.canvas.itemconfigure(self.ring, fill=COLORS["refused"] if self.counting else COLORS["accent"])

    def show_wake(self, listening: bool, status: str) -> None:
        """The green dot while Kairo listens for its name; the menu says what it is doing, or why not."""
        self.canvas.itemconfigure(self.wake_dot, state="normal" if listening else "hidden")
        self.menu.entryconfigure(WAKE_STATUS_ENTRY, label=status)

    def _press(self, event: tk.Event) -> None:
        self._press_y, self._window_y, self._dragged = event.y_root, self.window.winfo_y(), False

    def _drag(self, event: tk.Event) -> None:
        """Move the button up or down along the right edge (never away from it)."""
        moved = event.y_root - self._press_y
        if abs(moved) > 4:
            self._dragged = True
            self.window.geometry(f"+{self.x}+{self._window_y + moved}")

    def _release(self, _event: tk.Event) -> None:
        if self._dragged:
            return
        if self.counting:  # during a countdown, the click means "no, don't send"
            self.on_cancel()
        else:
            self.on_click()


class KairoApp:
    """The side panel (status, access, Chat and Activity tabs) plus the launcher button."""

    def __init__(self, root: tk.Tk | tk.Toplevel, ask_function: Any = None, voice_factory: Any = None) -> None:
        self.root = root
        self.reader = LogReader(log_file())
        self.events: list[dict[str, Any]] = []
        self.was_stopped = killswitch.is_stopped()
        self.hotkey: HotkeyListener | None = None
        self.wake: Any = None  # the "Wake up Kairo" listener (D-45): main() starts it, tests give a fake
        self.wakes: queue.Queue[Any] = queue.Queue()  # sentences the listener heard, for the main thread
        self.play_chime: Callable[[], None] = chime
        apply_style(root)
        self._build_panel(ask_function, voice_factory)
        self.launcher = Launcher(root, on_click=self.toggle_panel, on_quit=root.destroy,
                                 on_wake_switch=self.switch_wake, on_cancel=self.chat.cancel_clicked)
        self.chat.on_countdown = self._show_countdown_on_button
        root.protocol("WM_DELETE_WINDOW", self.hide_panel)  # closing the panel only hides it
        self.hide_panel()
        self.refresh()
        self.trash_folder = trash_dir()  # decided now, never later inside the thread (see DEVLOG)
        self.purge_trash()
        self.code_time = newest_code_time()
        self.told_about_update = False
        self.root.after(UPDATE_CHECK_MS, self.check_for_update)

    def catch_errors(self) -> None:
        """Send errors inside the panel to report_error (main() only; tests restore Tk's own)."""
        self.root._root().report_callback_exception = self.report_error

    def report_error(self, kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
        """An error in a window callback: one line in the activity log and a note in the footer.

        pythonw has no console, so Tk's normal "print the error" went nowhere, and a half-done step
        (like the chat never leaving "Wait...") looked like a silent freeze (see DEVLOG).
        """
        text = f"{kind.__name__}: {error}"
        frames = traceback.extract_tb(trace) if trace else []
        where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno} {frames[-1].name}" if frames else ""
        log_event("panel_error", status="error", error=text, where=where)  # the error only, never file contents
        self._footer_note(f"⚠  Something went wrong inside the panel ({text[:120]}). "
                          f"If anything looks stuck: {RESTART_HOW}.")

    def check_for_update(self) -> None:
        """Every 30 s: has Kairo's code changed since this panel started? Then say so, once.

        The panel runs for days, but each question starts fresh MCP servers with the newest code,
        so an old panel can meet things it does not know, like a new kind of approval card.
        """
        if self.told_about_update:
            return
        if newest_code_time() <= self.code_time:
            self.root.after(UPDATE_CHECK_MS, self.check_for_update)
            return
        self.told_about_update = True
        note = f"Kairo was updated since this panel started. To use the new version: {RESTART_HOW}."
        self._footer_note(f"⟳  {note}")
        self.chat.note(note)

    def _footer_note(self, text: str) -> None:
        try:
            self.footer.configure(text=text, fg=COLORS["error"])
        except tk.TclError:
            pass  # the window is already closed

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
        # The kill switch (D-31). It never takes keyboard focus, so Enter or Space can never press it.
        self.stop_button = tk.Button(header, font=(FONT, 9, "bold"), relief="flat", bd=0, cursor="hand2",
                                     takefocus=0, padx=round(12 * scale), pady=round(5 * scale),
                                     command=self.press_stop_button)
        self.stop_button.pack(side="right", padx=(0, round(10 * scale)))
        self._show_stop_state(killswitch.state())
        self.status = tk.Label(root, font=(FONT, 9), fg=COLORS["muted"], bg=COLORS["background"],
                               anchor="w", justify="left")
        self.status.pack(fill="x", padx=pad, pady=(0, round(10 * scale)))
        self.status.bind("<Configure>", lambda e: self.status.configure(wraplength=e.width))
        self.pad = pad
        self.access = access_box(root, wrap_pixels=width - round(200 * scale))
        self.access.pack(fill="x", padx=pad, pady=(0, round(12 * scale)))

        # The footer is packed BEFORE the tabs, at the bottom, so the tabs can never squeeze it away.
        self.footer = tk.Label(root, text=f"Kairo can never change its own settings from here. "
                                          f"Kill switch: {KILL_SWITCH_KEY} or the Stop button.",
                               font=(FONT, 8), fg=COLORS["muted"], bg=COLORS["background"], anchor="w")
        self.footer.pack(side="bottom", fill="x", padx=pad, pady=(round(6 * scale), round(10 * scale)))
        self.tabs = ttk.Notebook(root, takefocus=False)
        self.tabs.pack(fill="both", expand=True, padx=pad)
        fakes = {"ask_function": ask_function, "voice_factory": voice_factory}  # tests pass fakes; real use passes none
        warm = {} if ask_function else {"call_brain": LiveBrain}  # real calls keep one warm brain (D-43)
        self.chat = ChatView(self.tabs, **{name: fake for name, fake in fakes.items() if fake is not None}, **warm)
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

    def press_stop_button(self) -> None:
        """Stop stops everything at once; while stopped, the same button is Resume (D-31)."""
        if killswitch.is_stopped():
            killswitch.resume("panel")
        else:
            killswitch.stop("panel")
        self._check_kill_switch()

    def listen_for_kill_key(self) -> None:
        """Reserve the kill-switch key with Windows (main() only, so tests never take my real key)."""
        self.hotkey = HotkeyListener(KILL_SWITCH_KEY, lambda: killswitch.stop("hotkey"))
        self.hotkey.start()
        if self.hotkey.error:
            self.footer.configure(text=f"Kill switch: {self.hotkey.error}", fg=COLORS["error"])

    # ---------- "Wake up Kairo" (D-45) ----------

    def listen_for_wake_word(self) -> None:
        """Listen for "Wake up Kairo" on the built-in mic (main() only, so tests never open my real mic)."""
        if not WAKE_WORD:
            self.launcher.wake_on.set(False)
            return
        self.wake = WakeListener(on_wake=self.wakes.put, may_listen=self.kairo_is_free, mic_is_free=self.mic_is_free)
        self.wake.start()
        self.check_wake()

    def kairo_is_free(self) -> bool:
        """No call, no Voice question, no answer coming. Asked from the listener's thread, so it only reads values."""
        return self.chat.mode != "call" and not self.chat.voice_busy and not self.chat.busy

    def mic_is_free(self) -> bool:
        """May the built-in mic listen (for "Kairo stop" at least, D-56)? Not while a Voice question records, and in
        a call only while the call is thinking: its own mic is closed then, and it hears "Kairo stop" itself
        whenever it listens. Never while I muted the call. Asked from the listener's thread: it only reads values."""
        chat = self.chat
        if chat.voice_busy:
            return False
        if chat.mode == "call":
            return chat.busy and not chat.listening and not chat.muted
        return True

    def switch_wake(self, on: bool) -> None:
        """My menu switch: listen for "Wake up Kairo" or not, until the panel restarts."""
        if self.wake is not None:
            self.wake.enabled = on
        log_event("wake", action="switched", on=on)

    def check_wake(self) -> None:
        """Every 0.1 s on the main thread: did the listener hear "Wake up Kairo"?"""
        try:
            sentence = self.wakes.get_nowait()
        except queue.Empty:
            pass
        else:
            self.wake_up(sentence)
        self.root.after(CHECK_WAKE_MS, self.check_wake)

    def wake_up(self, sentence: Any) -> None:
        """Kairo heard its name: a chime and a call whose first question is whatever followed the phrase.
        The call runs in the BACKGROUND: the panel stays hidden (or open) as it was, so it never covers what Kairo
        does on my screen; the K button's ring shows the call. Never while busy or stopped."""
        if not self.kairo_is_free() or killswitch.is_stopped():
            return
        self.play_chime()
        self.choose_mode("Call", wake_audio=sentence)

    def _show_countdown_on_button(self, waiting: list[Any]) -> None:
        """The K button counts down too, so I see it even with the panel hidden (D-64)."""
        self.launcher.show_countdown(max(1, math.ceil(waiting[0].seconds_left())) if waiting else None)

    def bring_to_front(self) -> None:
        """An approval card during a call (D-25): the panel comes above every window, even a full-screen video,
        so I see it. Only for a moment: pinned on top, it covered Chrome when Kairo brought Chrome forward."""
        self.show_panel()
        self.root.attributes("-topmost", True)
        self.root.after(FRONT_MS, self._unpin)

    def _unpin(self) -> None:
        try:
            self.root.attributes("-topmost", False)  # it stays in front until I click another window
        except tk.TclError:
            pass  # the panel was closed meanwhile

    def _check_kill_switch(self) -> bool:
        """Show the switch as it is now (it may have been pressed in the terminal or by the key).
        When it has just been pressed, the chat hangs up and says so. Returns True while stopped."""
        current = killswitch.state()
        self._show_stop_state(current)
        if current.stopped and not self.was_stopped:
            self.chat.on_stopped(killswitch.SWITCH_NAMES.get(current.by or "", "the kill switch"))
        self.was_stopped = current.stopped
        return current.stopped

    def _show_stop_state(self, current: killswitch.State) -> None:
        if current.stopped:
            self.stop_button.configure(text="▶  Resume", bg=COLORS["busy"], fg=COLORS["background"],
                                       activebackground=COLORS["busy"], activeforeground=COLORS["background"])
        else:
            self.stop_button.configure(text="■  Stop", bg=COLORS["refused"], fg="#ffffff",
                                       activebackground=COLORS["refused"], activeforeground="#ffffff")

    def choose_mode(self, mode: str, wake_audio: Any = None) -> None:
        """Switch between typing (Chat), one spoken question (Voice) and a hands-free call (Call)."""
        self._highlight_mode(self.mode_buttons, mode)
        if mode == "Call":
            self._show_call_screen()
            self.chat.set_mode("call", wake_audio)
        else:
            self._show_tabs()
            self.tabs.select(self.chat)
            self.chat.set_mode(mode.lower())

    def hang_up(self) -> None:
        """The End button: the chat ends the call, then tells us ("ended") to switch the screen back."""
        self.chat.end_call()

    def _on_call_event(self, kind: str, text: Any) -> None:
        self.call_view.handle(kind, text)
        if kind == "approval":
            self.bring_to_front()
        if kind == "ended":
            self._show_tabs()
            self._highlight_mode(self.mode_buttons, "Chat")
        self.launcher.set_busy(False, self.call_view.state if self.chat.mode == "call" else "")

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
        if self._check_kill_switch():
            self.badge.configure(text="■  Stopped", fg="#ffffff", bg=COLORS["refused"])
        elif self.chat.mode == "call":
            self.badge.configure(text="📞  In call", fg="#ffffff", bg=COLORS["accent"])
        else:
            self.badge.configure(text="●  Working" if busy else "○  Idle",
                                 fg=COLORS["background"] if busy else COLORS["muted"],
                                 bg=COLORS["busy"] if busy else COLORS["raised"])
        self.launcher.set_busy(busy, self.call_view.state if self.chat.mode == "call" else "")
        if self.wake is not None:
            self.launcher.show_wake(self.wake.listening, self.wake.status)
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


def newest_code_time(root: Path = PROJECT_ROOT) -> float:
    """When Kairo's code last changed: the newest .py file in its code folders, or config.py."""
    files = [root / "config.py", *(path for folder in CODE_FOLDERS for path in (root / folder).glob("*.py"))]
    times = []
    for path in files:
        try:
            times.append(path.stat().st_mtime)
        except OSError:
            continue  # deleted or being saved right now
    return max(times, default=0.0)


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
    app = KairoApp(root)
    app.catch_errors()
    app.listen_for_kill_key()
    app.listen_for_wake_word()
    root.mainloop()


if __name__ == "__main__":
    main()
