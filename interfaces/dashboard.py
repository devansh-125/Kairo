"""Kairo dashboard: what Kairo can reach and what it is doing, live from the activity log.

Layer 5 (interface). This file has the plain functions (tested without a window)
and the ActivityView widget. The window with the round button and the chat
is in desktop_app.py. Everything here only READS logs/activity.jsonl and
config.py; nothing here can change Kairo's settings (D-12, D-17).
Tests: D-01 to D-06 in TEST_CASES.md.
"""

import json
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import ttk
from typing import Any

from config import ALLOWED_ROOTS, APPROVAL_ROOTS, EXTRA_BLOCKED, SANDBOX, WRITE_ROOTS

MAX_ROWS = 100

# A question still without an answer after this long is treated as finished (Kairo crashed or was closed).
BUSY_TIMEOUT_SECONDS = 300

COLORS = {
    "background": "#15161c", "panel": "#1e2029", "raised": "#272a36", "border": "#2e3140",
    "text": "#e8e9f0", "muted": "#8b8fa3", "accent": "#6366f1", "accent_light": "#818cf8",
    "busy": "#34d399", "ok": "#e8e9f0", "refused": "#f87171", "error": "#fbbf24", "question": "#93c5fd",
}
FONT = "Segoe UI"

# Short status words with a symbol, so the Status column stays narrow.
STATUS_LABELS = {"ok": "✓ ok", "refused": "✗ refused", "error": "! error",
                 # approvals (D-25): asked, then what I decided and what happened
                 "waiting": "⏳ waiting", "done": "✓ done", "denied": "✗ you said no", "expired": "⌛ expired",
                 "changed": "! changed", "failed": "! failed",
                 # the kill switch (D-31): a refused tool, a cancelled card, the switch itself
                 "stopped": "■ stopped", "stop": "■ STOP", "resume": "▶ resume"}
# A plan of Kairo's own loop (D-58): what I said about it.
PLAN_WORDS = {"waiting": "waits for your ok", "ok": "you said ok", "no": "you said no",
              "change": "you asked for a change"}
# Row colors in the Activity table. Anything not listed is the normal text color.
ROW_COLORS = {"refused": "refused", "error": "error", "question": "question", "waiting": "error",
              "changed": "error", "failed": "error", "denied": "muted", "expired": "muted",
              "stopped": "refused", "stop": "refused"}


def ui_scale(widget: tk.Misc) -> float:
    """How much bigger than a normal 96-dpi screen this screen is (1.5 at 150% Windows scaling).

    Fonts grow by themselves, but sizes in pixels do not, so every pixel size is multiplied by this.
    """
    return widget.winfo_fpixels("1i") / 96


# ---------- Plain functions (tested without a window) ----------


class LogReader:
    """Reads only the NEW lines of the log on each call, like `tail -f`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = 0

    def read_new(self) -> list[dict[str, Any]]:
        """Events written since the last call. Handles a missing or restarted log."""
        if not self.path.exists():
            self.offset = 0
            return []
        if self.path.stat().st_size < self.offset:  # the log was rotated: read the new one from the top
            self.offset = 0
        with self.path.open("rb") as file:
            file.seek(self.offset)
            data = file.read()
        whole_lines_end = data.rfind(b"\n") + 1  # a half-written last line waits for the next call
        self.offset += whole_lines_end
        return parse_lines(data[:whole_lines_end].decode("utf-8", errors="replace"))


def parse_lines(text: str) -> list[dict[str, Any]]:
    """Turn log lines into events. A broken line is skipped, never a crash."""
    events = []
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and "event" in event and "time" in event:
            events.append(event)
    return events


def status_line(events: list[dict[str, Any]], now: datetime) -> tuple[str, bool]:
    """What Kairo is doing right now, and whether it is busy.

    Busy = the newest question has no answer yet (and is not too old).
    """
    last_step = ""
    for event in reversed(events):
        if event["event"] == "answer":
            break
        if event["event"] == "tool" and not last_step:
            last_step = event.get("tool", "")
        if event["event"] == "question":
            if (now - _time_of(event)).total_seconds() > BUSY_TIMEOUT_SECONDS:
                break
            text = f'Working on: "{event.get("text", "")}"'
            return (text + (f"   ·   last step: {last_step}" if last_step else ""), True)
    if not events:
        return ("No activity yet", False)
    return (f"Last activity {_time_of(events[-1]):%H:%M:%S}", False)


def describe_event(event: dict[str, Any]) -> tuple[str, str, str, str]:
    """One table row: (time, what, status, details)."""
    when = f"{_time_of(event):%H:%M:%S}"
    kind = event["event"]
    status = event.get("status", "")
    label = STATUS_LABELS.get(status, status)
    if kind == "question":
        return (when, "You asked", "", event.get("text", ""))
    if kind == "answer":
        details = f"answered in {event.get('seconds', '?')} s" if status == "ok" else event.get("reason", "")
        return (when, "Kairo", label, details)
    if kind == "tool":
        target = _short(_target(event.get("args", {})))
        return (when, event.get("tool", "?"), label, f"{target}  →  {event.get('summary', '')}")
    if kind == "voice":
        return (when, "🎤 voice", "", voice_details(event))
    if kind == "approval":
        who = f"  (by {event['by']})" if event.get("by") else ""
        return (when, f"approval {event.get('ticket', '?')}", label, f"{event.get('summary', '')}{who}")
    if kind == "killswitch":
        action = event.get("action", "")
        return (when, "kill switch", STATUS_LABELS.get(action, action), f"by {event.get('by', '?')}")
    if kind == "panel_error":  # a bug inside the panel itself, never lost (see DEVLOG 2026-11-28)
        return (when, "⚠ panel", label, f"{event.get('error', '')}  ({event.get('where', '')})")
    if kind == "wake":  # "Wake up Kairo" (D-45): never the words anyone said
        return (when, "👂 wake word", label, wake_details(event))
    if kind == "loop_step":  # Kairo's own loop (D-57): which tools the model asked for, never what it said
        tools = ", ".join(event.get("tools") or []) or "answered"
        return (when, "🧠 own loop", label, f"step {event.get('step', '?')}: {tools}  ({event.get('tokens', 0):,} tokens)")
    if kind == "loop_plan":  # D-58: how many steps and what I said, never the steps' words
        said = PLAN_WORDS.get(status, status)
        return (when, "🧠 own loop", "⏳ waiting" if status == "waiting" else "",
                f"plan of {event.get('steps', '?')} steps: {said}")
    if kind == "loop_retry":  # D-58: a passing problem in Ollama, asked once more
        return (when, "🧠 own loop", "", "Ollama had a problem: asked once more")
    if kind == "loop_nudge":  # D-60: the model stopped on a promise or a question in words, told once to go on
        return (when, "🧠 own loop", "", "the model stopped too early: told once to finish")
    return (when, kind, "", "")


def wake_details(event: dict[str, Any]) -> str:
    action = event.get("action", "")
    if action == "woke":
        return f"heard “Wake up Kairo”, checked in {event.get('check_ms', '?')} ms"
    if action == "stop":  # D-56
        return f"heard “Kairo stop”: pressed the kill switch ({event.get('check_ms', '?')} ms)"
    if action == "ready":
        return f"listening on {event.get('mic', '?')} ({event.get('model', '?')} on the {event.get('device', '?')})"
    if action == "switched":
        return "turned on by you" if event.get("on") else "turned off by you"
    return event.get("reason", action)


VOICE_RESULTS = {"heard": "heard you", "echo": "ignored Kairo's own voice", "nothing": "heard nothing"}


def voice_details(event: dict[str, Any]) -> str:
    """Like 'you interrupted Kairo · heard you  (mic 0.084, needed 0.020)'. Numbers only, never audio."""
    details = VOICE_RESULTS.get(event.get("result", ""), event.get("result", ""))
    if event.get("interrupted"):
        details = "you interrupted Kairo · " + details
    if event.get("kairo_talked"):
        details += f"  (mic {event.get('loudest_while_kairo_talked')}, needed {event.get('bar')})"
    return details


def today_counts(events: list[dict[str, Any]], today: date) -> str:
    """Like 'Today: 3 questions · 12 tool calls · 2 refused'."""
    todays = [event for event in events if _time_of(event).date() == today]
    questions = sum(event["event"] == "question" for event in todays)
    tools = sum(event["event"] == "tool" for event in todays)
    refused = sum(event.get("status") == "refused" for event in todays)
    return f"Today:  {questions} questions   ·   {tools} tool calls   ·   {refused} refused"


def access_lines() -> list[tuple[str, str]]:
    """What Kairo can reach, straight from config.py (shown, never changed)."""
    blocked = "secrets  ·  Windows system  ·  other users  ·  Kairo itself"
    if EXTRA_BLOCKED:
        blocked += "  ·  " + "  ·  ".join(_short(str(folder)) for folder in EXTRA_BLOCKED)
    return [
        ("Can look in", "   ".join(str(root) for root in ALLOWED_ROOTS[1:])),
        ("Can delete", "   ".join(str(root) for root in APPROVAL_ROOTS if root != SANDBOX) + "   (only after your OK)"),
        ("Can change", "   ".join(_short(str(root)) for root in WRITE_ROOTS) + "   (without asking)"),
        ("Always blocked", blocked),
    ]


def _short(text: str) -> str:
    """Write my home folder as '~', so paths fit: '~\\Desktop\\kairo\\sandbox'."""
    home = str(Path.home())
    return "~" + text[len(home):] if text.lower().startswith(home.lower()) else text


def _target(args: dict[str, Any]) -> str:
    """The main thing a tool looked at, like 'C:\\Users\\Acer\\Downloads  (name: report)'."""
    paths = args.get("paths")
    if isinstance(paths, list) and paths:  # delete_files: the first item, and how many more
        return str(paths[0]) + (f"  (+{len(paths) - 1} more)" if len(paths) > 1 else "")
    place = args.get("path") or args.get("folder") or ""
    filters = [f"{label}: {args[key]}" for key, label in
               [("name_contains", "name"), ("extension", "type"), ("modified_within_days", "days")]
               if args.get(key)]
    return place + (f"  ({', '.join(filters)})" if filters else "")


def _time_of(event: dict[str, Any]) -> datetime:
    """The event's time. A broken time counts as very old."""
    try:
        return datetime.fromisoformat(event["time"])
    except (KeyError, ValueError):
        return datetime.min


# ---------- Widgets ----------


def apply_style(root: tk.Misc) -> None:
    """Dark theme for tabs, table and scrollbar. Every border gets the background color, so no white lines."""
    scale = ui_scale(root)
    style = ttk.Style(root)
    style.theme_use("clam")
    flat = {"bordercolor": COLORS["background"], "lightcolor": COLORS["background"],
            "darkcolor": COLORS["background"], "borderwidth": 0}

    style.configure("Treeview", background=COLORS["panel"], fieldbackground=COLORS["panel"],
                    foreground=COLORS["ok"], rowheight=round(26 * scale), font=(FONT, 9), **flat)
    style.configure("Treeview.Heading", background=COLORS["raised"], foreground=COLORS["muted"],
                    font=(FONT, 9, "bold"), relief="flat", padding=(round(6 * scale), round(4 * scale)), **flat)
    style.map("Treeview", background=[("selected", COLORS["raised"])], foreground=[("selected", COLORS["text"])])
    style.map("Treeview.Heading", background=[("active", COLORS["raised"])])
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # no outer frame line

    style.configure("TNotebook", background=COLORS["background"], tabmargins=0, **flat)
    style.configure("TNotebook.Tab", background=COLORS["background"], foreground=COLORS["muted"],
                    padding=(round(20 * scale), round(8 * scale)), font=(FONT, 10, "bold"), **flat)
    style.map("TNotebook.Tab",
              background=[("selected", COLORS["panel"]), ("active", COLORS["raised"])],
              foreground=[("selected", COLORS["accent_light"]), ("active", COLORS["text"])],
              bordercolor=[("selected", COLORS["background"])], lightcolor=[("selected", COLORS["background"])],
              expand=[("selected", (0, 0, 0, 0))])  # the selected tab does not change size
    # A tab made only of its padding and label: no border lines, no dotted focus box.
    style.layout("TNotebook.Tab", [("Notebook.tab", {"sticky": "nswe", "children": [
        ("Notebook.padding", {"side": "top", "sticky": "nswe", "children": [
            ("Notebook.label", {"side": "top", "sticky": ""})]})]})])

    style.configure("Vertical.TScrollbar", background=COLORS["raised"], troughcolor=COLORS["panel"],
                    arrowcolor=COLORS["muted"], gripcount=0, **flat)
    style.map("Vertical.TScrollbar", background=[("active", COLORS["border"])])


def access_box(parent: tk.Misc, wrap_pixels: int) -> tk.Frame:
    """The 'what Kairo can reach' box, from config.py."""
    scale = ui_scale(parent)
    box = tk.Frame(parent, bg=COLORS["panel"], padx=round(12 * scale), pady=round(8 * scale))
    box.columnconfigure(2, weight=1)
    # look = green, delete after my OK = purple, change = amber, blocked = red
    dot_colors = [COLORS["busy"], COLORS["accent_light"], COLORS["error"], COLORS["refused"]]
    for row, ((label, value), dot) in enumerate(zip(access_lines(), dot_colors, strict=True)):
        tk.Label(box, text="●", font=(FONT, 8), fg=dot, bg=COLORS["panel"]).grid(
            row=row, column=0, sticky="w", padx=(0, round(8 * scale)), pady=2)
        tk.Label(box, text=label, font=(FONT, 9, "bold"), fg=COLORS["muted"],
                 bg=COLORS["panel"]).grid(row=row, column=1, sticky="nw", padx=(0, round(14 * scale)), pady=2)
        tk.Label(box, text=value, font=(FONT, 9), fg=COLORS["text"], bg=COLORS["panel"],
                 wraplength=wrap_pixels, justify="left").grid(row=row, column=2, sticky="w", pady=2)
    return box


class ActivityView(tk.Frame):
    """Today's counts and the live table of events, newest on top. Click a row to see it in full."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, bg=COLORS["panel"])
        scale = ui_scale(parent)
        pad = round(10 * scale)
        self.counts = tk.Label(self, font=(FONT, 9), fg=COLORS["muted"], bg=COLORS["panel"], anchor="w")
        self.counts.pack(fill="x", padx=pad, pady=(pad, round(6 * scale)))

        table_area = tk.Frame(self, bg=COLORS["panel"])
        table_area.pack(fill="both", expand=True, padx=pad)
        self.table = ttk.Treeview(table_area, columns=("time", "what", "status", "details"), show="headings")
        for column, title, width in [("time", "Time", 72), ("what", "What", 112),
                                     ("status", "Status", 88), ("details", "Details", 300)]:
            self.table.heading(column, text=title, anchor="w")
            self.table.column(column, width=round(width * scale), minwidth=round(width * scale),
                              anchor="w", stretch=column == "details")
        for tag, color in ROW_COLORS.items():
            self.table.tag_configure(tag, foreground=COLORS[color])
        scrollbar = ttk.Scrollbar(table_area, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self._show_selected)

        self.full_details = tk.Label(self, font=(FONT, 9), fg=COLORS["text"], bg=COLORS["raised"],
                                     anchor="w", justify="left", text="Click a row to see it in full.")
        self.full_details.pack(fill="x", padx=pad, pady=pad, ipady=round(6 * scale), ipadx=round(8 * scale))
        self.full_details.bind("<Configure>", lambda e: self.full_details.configure(wraplength=e.width - 20))

    def show(self, new_events: list[dict[str, Any]], all_events: list[dict[str, Any]]) -> None:
        """Add new events to the top of the table and update today's counts."""
        for event in new_events:
            tag = {"question": "question", "killswitch": event.get("action", "")}.get(event["event"],
                                                                                   event.get("status", ""))
            self.table.insert("", 0, values=describe_event(event), tags=(tag,))
        for extra_row in self.table.get_children()[MAX_ROWS:]:
            self.table.delete(extra_row)
        self.counts.configure(text=today_counts(all_events, date.today()))

    def _show_selected(self, _event: tk.Event) -> None:
        selected = self.table.selection()
        if selected:
            when, what, status, details = self.table.item(selected[0])["values"]
            self.full_details.configure(text=f"{when}   {what}   {status}\n{details}")
