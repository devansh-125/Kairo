"""An approval card: how I approve or refuse a DANGEROUS action in the desktop panel (D-25).

Layer 5 (interface). The card shows the plan FROM THE TICKET (agent/approvals.py), never the
AI's words, so what I approve is exactly what will run. Only my click decides:
- Approve works only after ARM_DELAY_MS (1 second), so a click meant for something else
  (a double-click on Send, a card appearing under the mouse) can never approve.
- Its buttons never take keyboard focus, so pressing Enter in the chat can never approve.
- approve() runs in a background thread (a big folder can take a while); only the main
  thread touches the window, through a queue.
The chat shows cards in the conversation; during a call, the call screen shows them.
Tests: AP-20 to AP-25 in TEST_CASES.md.
"""

import math
import queue
import sqlite3
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from tkinter import ttk
from typing import Any

from agent import approvals
from agent.approvals import Ticket
from interfaces.dashboard import COLORS, FONT, ui_scale

ARM_DELAY_MS = 1000
CHECK_MS = 100
CLOSE_AFTER_MS = 4000      # a decided card on the call screen goes away after this
LIST_WIDTH = 64            # characters
MAX_LIST_LINES = 5         # a longer plan scrolls inside the card, so the title and buttons always fit
COMPACT_LIST_LINES = 4     # on the call screen


class ApprovalCard(tk.Frame):
    """One ticket: the whole plan, then Approve and Don't. `on_decided(ticket, message, done)` hears the outcome."""

    def __init__(self, parent: tk.Misc, ticket: Ticket,
                 on_decided: Callable[[Ticket, str, bool], None] | None = None,
                 approve_function: Callable[..., dict[str, Any]] = approvals.approve,
                 deny_function: Callable[..., None] = approvals.deny, compact: bool = False) -> None:
        # First, before any widget exists: a ticket this window cannot describe (a kind it does not
        # know) raises here and leaves nothing half-built behind (see DEVLOG 2026-11-28).
        description = approvals.describe(ticket)  # from the ticket, never from the AI's answer
        super().__init__(parent, bg=COLORS["raised"], highlightthickness=1, highlightbackground=COLORS["error"])
        self.ticket = ticket
        self.on_decided = on_decided
        self.approve_function = approve_function  # tests pass fakes here
        self.deny_function = deny_function
        self.compact = compact
        self.armed = False
        self.decided = False
        self.results: queue.Queue[tuple[str, str]] = queue.Queue()
        self.scale = ui_scale(self)
        self.pad = round(10 * self.scale)
        self._jobs: list[str] = []
        self._build(description)
        self._later(ARM_DELAY_MS, self._arm)

    # ---------- Layout ----------

    def _build(self, description: approvals.Description) -> None:
        pad, wrap = self.pad, round(520 * self.scale)
        # One line for what it is and that it waits for me, so a tall card still fits the chat (D-28).
        header = tk.Frame(self, bg=COLORS["raised"])
        header.pack(fill="x", padx=pad, pady=(pad, round(6 * self.scale)))
        tk.Label(header, text=f"⚠  {description.title}", font=(FONT, 11, "bold"), fg=COLORS["error"],
                 bg=COLORS["raised"]).pack(side="left")
        tk.Label(header, text=f"needs your OK  ·  approval {self.ticket.id}  ·  until {self.ticket.expires:%H:%M}",
                 font=(FONT, 8), fg=COLORS["muted"], bg=COLORS["raised"]).pack(side="right")
        self._plan_box(description.lines).pack(fill="x", padx=pad)
        tk.Label(self, text=description.footer, font=(FONT, 8), fg=COLORS["muted"], bg=COLORS["raised"],
                 anchor="w", justify="left", wraplength=wrap).pack(fill="x", padx=pad, pady=(round(4 * self.scale), 0))

        self.buttons = tk.Frame(self, bg=COLORS["raised"])
        self.buttons.pack(fill="x", padx=pad, pady=(round(8 * self.scale), pad))
        style = {"relief": "flat", "bd": 0, "font": (FONT, 10, "bold"), "cursor": "hand2", "takefocus": 0,
                 "padx": round(16 * self.scale), "pady": round(5 * self.scale)}
        self.approve_button = tk.Button(self.buttons, text="Approve", command=self.approve_clicked, state="disabled",
                                        bg=COLORS["accent"], fg="#ffffff", activebackground=COLORS["accent_light"],
                                        activeforeground="#ffffff", disabledforeground="#9fa2f5", **style)
        self.approve_button.pack(side="left")
        self.deny_button = tk.Button(self.buttons, text="Don't", command=self.deny_clicked, bg=COLORS["border"],
                                     fg=COLORS["text"], activebackground=COLORS["panel"],
                                     activeforeground=COLORS["text"], **style)
        self.deny_button.pack(side="left", padx=(round(8 * self.scale), 0))
        self.outcome = tk.Label(self, text="", font=(FONT, 9, "bold"), bg=COLORS["raised"], anchor="w",
                                justify="left", wraplength=wrap)

    def _plan_box(self, lines: list[str]) -> tk.Frame:
        """Every line of the plan. A long plan scrolls instead of making the card huge."""
        box = tk.Frame(self, bg=COLORS["panel"])
        most = COMPACT_LIST_LINES if self.compact else MAX_LIST_LINES
        shown = sum(max(1, math.ceil(len(line) / LIST_WIDTH)) for line in lines)  # long paths wrap
        self.plan_text = tk.Text(box, height=min(shown, most), width=LIST_WIDTH, wrap="char", bg=COLORS["panel"],
                                 fg=COLORS["text"], font=(FONT, 9), relief="flat", borderwidth=0,
                                 highlightthickness=0, padx=8, pady=6, takefocus=0, cursor="arrow")
        self.plan_text.insert("1.0", "\n".join(lines))
        self.plan_text.configure(state="disabled")
        if shown > most:
            scrollbar = ttk.Scrollbar(box, orient="vertical", command=self.plan_text.yview)
            self.plan_text.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side="right", fill="y")
        self.plan_text.pack(side="left", fill="both", expand=True)
        return box

    # ---------- My decision ----------

    def approve_clicked(self) -> None:
        """My click on Approve: run the ticket in the background, then show what happened."""
        if not self.armed or self.decided:
            return
        self.decided = True
        count = len(self.ticket.plan.get("items", []))
        self._show_outcome("Working on it..." if count <= 100 else
                           f"Working on it: {count:,} items, this can take a minute...", COLORS["muted"])
        threading.Thread(target=self._approve_in_background, daemon=True).start()
        self._later(CHECK_MS, self._check_result)

    def deny_clicked(self) -> None:
        """My click on Don't: nothing runs, and this ticket can never be approved later."""
        if self.decided:
            return
        self.decided = True
        try:
            self.deny_function(self.ticket.id, by="panel")
        except (ValueError, OSError, sqlite3.Error) as error:  # e.g. it had already expired
            self._finish("error", str(error))
            return
        self._finish("refused", "You said no, so nothing was changed.")

    def _approve_in_background(self) -> None:
        """Runs in the background thread. Never touches the window, only the queue."""
        try:
            result = self.approve_function(self.ticket.id, by="panel")
        except (ValueError, OSError, sqlite3.Error) as error:  # ApprovalError: expired, used, or things changed
            self.results.put(("error", str(error)))
            return
        self.results.put(("done", approvals.status_text(replace(self.ticket, status="done", result=result))))

    def _check_result(self) -> None:
        try:
            kind, message = self.results.get_nowait()
        except queue.Empty:
            self._later(CHECK_MS, self._check_result)
            return
        self._finish(kind, message)

    def _finish(self, kind: str, message: str) -> None:
        """Show the outcome in place of the buttons, and tell whoever shows the card."""
        mark, color = {"done": ("✓", COLORS["busy"]), "refused": ("✗", COLORS["muted"])}.get(
            kind, ("!", COLORS["error"]))
        self._show_outcome(f"{mark}  {message}", color)
        if self.on_decided:
            self.on_decided(self.ticket, message, kind == "done")
        if self.compact:
            self._later(CLOSE_AFTER_MS, self.destroy)

    def _arm(self) -> None:
        if not self.decided:
            self.armed = True
            self.approve_button.configure(state="normal")

    def _show_outcome(self, text: str, color: str) -> None:
        self.buttons.pack_forget()
        self.outcome.configure(text=text, fg=color)
        self.outcome.pack(fill="x", padx=self.pad, pady=(round(8 * self.scale), self.pad))

    # ---------- Timers ----------

    def _later(self, milliseconds: int, function: Callable[[], None]) -> None:
        self._jobs.append(self.after(milliseconds, function))

    def destroy(self) -> None:
        """Cancel the card's timers first, so none fires after the card is gone (the call can end any time)."""
        for job in self._jobs:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        super().destroy()
