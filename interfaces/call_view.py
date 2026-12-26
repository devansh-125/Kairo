"""Kairo's call screen: a voice call with Kairo, like a phone call.

Layer 5 (interface). Only the picture; the conversation itself runs in chat_view.py,
which tells this screen what is happening through `handle(kind, text)`.
- A big orb in the middle shows the state:
  listening = it grows and shrinks with your voice; thinking = dots circle around it;
  speaking = ripples go out from it; muted = grey.
- Tap the orb while Kairo speaks to interrupt it (or just start talking).
- Live captions of what you said and what Kairo said, a call timer, Mute and End.
- An approval card under the orb when Kairo asks for my OK (D-25). Saying "yes" never
  approves (anyone, or Kairo's own echo, could say it); only tapping Approve does.
Tests: K-01 to K-05 and AP-24 in TEST_CASES.md.
"""

import math
import time
import tkinter as tk
from collections.abc import Callable
from typing import Any

from interfaces.dashboard import COLORS, FONT, ui_scale

FRAME_MS = 33  # about 30 pictures per second
MAX_CAPTION = 220

STATE_TEXT = {
    "connecting": "Connecting...",
    "loading": "Getting my ears ready...",
    "ready": "Listening",
    "listening": "Listening",
    "transcribing": "Got it...",
    "thinking": "Thinking...",
    "speaking": "Speaking",
    "muted": "You're muted",
    "error": "Voice problem",
}
STATE_HINT = {
    "listening": "Just talk. I stop listening when you pause.",
    "ready": "Just talk. I stop listening when you pause.",
    "thinking": "Looking through your files...",
    "speaking": "Talk over me or tap the orb to interrupt",
    "muted": "Tap Unmute to talk again",
}
STATE_COLOR = {
    "listening": "accent", "ready": "accent", "transcribing": "accent_light", "thinking": "accent_light",
    "speaking": "busy", "muted": "border", "connecting": "border", "loading": "border", "error": "error",
}


def blend(color: str, other: str, amount: float) -> str:
    """Mix two '#rrggbb' colors. amount 0 = color, 1 = other. (Tk has no see-through colors.)"""
    first = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    second = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    mixed = [round(a + (b - a) * amount) for a, b in zip(first, second, strict=True)]
    return "#" + "".join(f"{value:02x}" for value in mixed)


def short_caption(text: str) -> str:
    """Keep only the end of a long caption, so it fits under the orb."""
    text = " ".join(text.split())
    return text if len(text) <= MAX_CAPTION else "..." + text[-MAX_CAPTION:]


def call_time(seconds: float) -> str:
    """Like a phone: 0:07, 1:42, 12:05."""
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02d}"


class RoundButton(tk.Canvas):
    """A round button like on a phone call screen (tkinter's own buttons can only be square)."""

    def __init__(self, parent: tk.Misc, icon: str, color: str, command: Callable[[], None], size: int) -> None:
        super().__init__(parent, width=size, height=size, bg=COLORS["background"], highlightthickness=0,
                         cursor="hand2")
        self.command = command
        self.color = color
        self.caption: tk.Label | None = None
        self.circle = self.create_oval(1, 1, size - 1, size - 1, fill=color, outline="")
        self.icon = self.create_text(size // 2, size // 2, text=icon, fill="#ffffff", font=(FONT, 16))
        self.bind("<Button-1>", lambda _event: self.invoke())
        self.bind("<Enter>", lambda _event: self.itemconfigure(self.circle, fill=blend(self.color, "#ffffff", 0.15)))
        self.bind("<Leave>", lambda _event: self.itemconfigure(self.circle, fill=self.color))

    def invoke(self) -> None:
        """Same as clicking it (tests use this)."""
        self.command()

    def set_look(self, icon: str, color: str) -> None:
        self.color = color
        self.itemconfigure(self.circle, fill=color)
        self.itemconfigure(self.icon, text=icon)


class CallView(tk.Frame):
    """The call screen. `chat` runs the conversation; `on_hang_up` is called by the End button."""

    def __init__(self, parent: tk.Misc, chat: Any, on_hang_up: Callable[[], None]) -> None:
        super().__init__(parent, bg=COLORS["background"])
        self.chat = chat
        self.on_hang_up = on_hang_up
        self.scale = ui_scale(self)
        self.state = "connecting"
        self.started = time.monotonic()
        self.running = False
        self.smooth_level = 0.0
        self._build()

    # ---------- Layout ----------

    def _build(self) -> None:
        scale = self.scale
        top = tk.Frame(self, bg=COLORS["background"])
        top.pack(fill="x", pady=(round(4 * scale), 0))
        tk.Label(top, text="📞  Call with Kairo", font=(FONT, 10, "bold"), fg=COLORS["muted"],
                 bg=COLORS["background"]).pack(side="left")
        self.timer = tk.Label(top, text="0:00", font=(FONT, 10), fg=COLORS["muted"], bg=COLORS["background"])
        self.timer.pack(side="right")

        # Bottom parts first, so the orb (which takes the free space) can never squeeze them away.
        controls = tk.Frame(self, bg=COLORS["background"])
        controls.pack(side="bottom", pady=(round(6 * scale), round(10 * scale)))
        self.mute_button = self._round_button(controls, "🎤", "Mute", COLORS["raised"], self.mute_clicked)
        self.end_button = self._round_button(controls, "✕", "End", "#dc2626", self.end_clicked)

        captions = tk.Frame(self, bg=COLORS["background"])
        captions.pack(side="bottom", fill="x", pady=(0, round(8 * scale)))
        self.you_caption = tk.Label(captions, text="", font=(FONT, 10, "italic"), fg=COLORS["muted"],
                                    bg=COLORS["background"], justify="center")
        self.you_caption.pack(fill="x")
        self.kairo_caption = tk.Label(captions, text="", font=(FONT, 11), fg=COLORS["text"],
                                      bg=COLORS["background"], justify="center")
        self.kairo_caption.pack(fill="x", pady=(round(4 * scale), 0))
        captions.bind("<Configure>", self._rewrap)

        self.approval_area = tk.Frame(self, bg=COLORS["background"])  # approval cards appear here (D-25)
        self.approval_area.pack(side="bottom", fill="x", pady=(0, round(6 * scale)))

        self.hint = tk.Label(self, text="", font=(FONT, 9), fg=COLORS["muted"], bg=COLORS["background"])
        self.hint.pack(side="bottom")
        self.state_label = tk.Label(self, text="", font=(FONT, 15, "bold"), fg=COLORS["text"],
                                    bg=COLORS["background"])
        self.state_label.pack(side="bottom", pady=(0, round(2 * scale)))

        self.orb = tk.Canvas(self, bg=COLORS["background"], highlightthickness=0, cursor="hand2")
        self.orb.pack(side="top", fill="both", expand=True)
        self.orb.bind("<Button-1>", lambda _event: self.chat.interrupt())

    def _round_button(self, parent: tk.Misc, icon: str, label: str, color: str,
                      command: Callable[[], None]) -> "RoundButton":
        box = tk.Frame(parent, bg=COLORS["background"])
        box.pack(side="left", padx=round(22 * self.scale))
        button = RoundButton(box, icon, color, command, size=round(56 * self.scale))
        button.pack()
        button.caption = tk.Label(box, text=label, font=(FONT, 8), fg=COLORS["muted"], bg=COLORS["background"])
        button.caption.pack(pady=(round(4 * self.scale), 0))
        return button

    def _rewrap(self, event: tk.Event) -> None:
        for label in (self.you_caption, self.kairo_caption):
            label.configure(wraplength=max(100, event.width - round(40 * self.scale)))

    # ---------- What the conversation reports ----------

    def start(self) -> None:
        """A new call: reset the timer and captions, start the animation."""
        self.started = time.monotonic()
        self.state = "connecting"
        self.you_caption.configure(text="")
        self.kairo_caption.configure(text="Hi! I'm listening. Ask me about your files or your laptop.")
        self._set_mute_look(muted=False)
        self._clear_cards()
        self._show_state()
        if not self.running:
            self.running = True
            self._animate()

    def stop(self) -> None:
        self.running = False
        self._clear_cards()  # the chat puts any undecided card back into the conversation

    def handle(self, kind: str, text: Any) -> None:
        """Called by the chat: ('state', 'listening'), ('you', words), ('kairo', answer), ('error', ...),
        ('approval', ticket)."""
        if kind == "approval":
            self.chat.make_card(self.approval_area, text, compact=True).pack(fill="x")
            return
        if kind == "state":
            self.state = text
        elif kind == "hearing":  # live words while you talk (D-63)
            self.you_caption.configure(text=f"You: “{short_caption(text)}…”")
            return
        elif kind == "you":
            self.you_caption.configure(text=f"You: “{short_caption(text)}”")
            self.kairo_caption.configure(text="")  # the old answer goes away while Kairo works on the new one
        elif kind == "kairo":
            self.kairo_caption.configure(text=short_caption(text))
        elif kind == "error":
            self.state = "error"
            self.kairo_caption.configure(text=short_caption(text))
        elif kind == "ended":
            self.stop()
        self._show_state()

    def mute_clicked(self) -> None:
        muted = self.chat.toggle_mute()
        self._set_mute_look(muted)
        self.state = "muted" if muted else "listening"
        self._show_state()

    def end_clicked(self) -> None:
        self.on_hang_up()

    def _clear_cards(self) -> None:
        for card in self.approval_area.winfo_children():
            card.destroy()

    def _set_mute_look(self, muted: bool) -> None:
        self.mute_button.set_look("🔇" if muted else "🎤", COLORS["error"] if muted else COLORS["raised"])
        self.mute_button.caption.configure(text="Unmute" if muted else "Mute")

    def _show_state(self) -> None:
        self.state_label.configure(text=STATE_TEXT.get(self.state, ""))
        self.hint.configure(text=STATE_HINT.get(self.state, ""))

    # ---------- The orb ----------

    def _animate(self) -> None:
        if not self.running or not self.winfo_exists():
            self.running = False
            return
        self.timer.configure(text=call_time(time.monotonic() - self.started))
        level = getattr(self.chat.voice, "level", 0.0) if self.chat.voice else 0.0
        self.smooth_level = self.smooth_level * 0.75 + level * 0.25  # smooth, so the orb does not jitter
        self._draw(time.monotonic())
        self.after(FRAME_MS, self._animate)

    def _draw(self, now: float, size: tuple[int, int] | None = None) -> None:
        """Draw one picture of the orb. `size` is only passed by tests (a hidden canvas has no size)."""
        canvas = self.orb
        canvas.delete("all")
        width, height = size or (canvas.winfo_width(), canvas.winfo_height())
        if width < 10 or height < 10:
            return
        cx, cy = width / 2, height / 2
        base = min(width, height) * 0.26
        color = COLORS[STATE_COLOR.get(self.state, "accent")]
        background = COLORS["background"]

        if self.state in ("listening", "ready"):
            radius = base * (1 + min(self.smooth_level * 7, 0.35) + 0.02 * math.sin(now * 2))
        elif self.state == "speaking":
            radius = base * (1 + 0.05 * math.sin(now * 9))
            for ring in range(3):  # ripples going out
                progress = (now * 0.6 + ring / 3) % 1
                ring_radius = base * (1.05 + progress * 0.7)
                canvas.create_oval(cx - ring_radius, cy - ring_radius, cx + ring_radius, cy + ring_radius,
                                   outline=blend(color, background, 0.35 + 0.65 * progress), width=2)
        elif self.state in ("thinking", "transcribing"):
            radius = base * (0.92 + 0.04 * math.sin(now * 3))
        else:  # connecting, muted, error
            radius = base * (0.9 + 0.02 * math.sin(now * 1.5))

        for step, fade in enumerate((0.9, 0.8, 0.68)):  # a soft glow around the orb
            glow = radius * (1.3 - step * 0.1)
            canvas.create_oval(cx - glow, cy - glow, cx + glow, cy + glow, outline="",
                               fill=blend(color, background, fade))
        # A sphere: many circles, each a bit smaller, lighter, and higher, like light from above.
        layers = 14
        for layer in range(layers):
            share = layer / layers
            r = radius * (1 - share * 0.72)
            lift = radius * share * 0.28
            shade = blend(blend(color, "#000000", 0.18), blend(color, "#ffffff", 0.28), share ** 1.4)
            canvas.create_oval(cx - r, cy - lift - r, cx + r, cy - lift + r, outline="", fill=shade)

        if self.state in ("thinking", "transcribing"):
            for dot in range(3):  # dots circling the orb
                angle = now * 2.4 + dot * (2 * math.pi / 3)
                x = cx + math.cos(angle) * radius * 1.25
                y = cy + math.sin(angle) * radius * 1.25
                size = radius * 0.07
                canvas.create_oval(x - size, y - size, x + size, y + size, outline="", fill=COLORS["text"])
        if self.state == "muted":
            canvas.create_text(cx, cy, text="🔇", font=(FONT, 28), fill="#ffffff")
