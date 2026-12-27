"""Kairo chat inside the desktop panel: type or speak a question, read (or hear) Kairo's answer.

Layer 5 (interface). It talks to the same brain as the terminal (agent/brain.py),
so it has exactly the same tools and safety rules. Claude takes seconds to
answer, so each question runs in a background thread; only the main thread
touches the window, through a queue.
Three modes (D-18, D-19):
- Chat:  type, read.
- Voice: click 🎤, speak; your words become the question. Answers stay as text.
- Call:  hands-free, like a phone call. Kairo listens, answers out loud, and keeps
         listening until you say "bye" or hang up. Talk over it to interrupt.
         The mic stays open for the whole call (D-21); Voice mode closes it after each question.
         The call screen (call_view.py) shows it; this class runs the conversation.
         A call keeps ONE warm brain for the whole call (LiveBrain, D-43): about 3 s faster per
         question, and Kairo says what it is about to do ("Let me check...") while a tool runs.
         "Wake up Kairo" (D-45) starts a call too; words after the phrase are the first question.
         The call keeps listening while Kairo works (D-63): what you say then is shown at once and
         asked right after the current answer ("...and play it full screen").
         Like Skydive (D-64), only Kairo's FIRST words of a task are said out loud ("On it."); the
         rest it does silently, then it says the result.
         The voice starts while Claude is still writing (D-69): each finished sentence is said at once
         (agent/answer_stream.py decides which), so a long answer is not waited for.
When an answer asks for a DANGEROUS action (delete, uninstall), an approval card shows the plan from the
ticket (approval_card.py, D-25): in the chat, or on the call screen during a call.
When a send waits its countdown (agent/countdown.py, D-64), a bar shows "Sending in 3..." with Cancel;
in a call Kairo says "Sending in 3.", and a short spoken "no" cancels it.
Tests: C-01 to C-07, V-15 to V-22, AP-20 to AP-27, WB-11 to WB-12 and CD-09 to CD-14 in TEST_CASES.md.
"""

import math
import queue
import re
import sqlite3
import threading
import time
import tkinter as tk
from collections.abc import Callable
from typing import Any

from agent import approvals, countdown, killswitch
from agent.activity_log import log_event
from agent.approvals import Ticket
from agent.brain import BrainError, Reply, ask
from agent.countdown import Countdown
from interfaces.approval_card import ApprovalCard
from interfaces.dashboard import COLORS, FONT, ui_scale
from interfaces.voice import (
    MAX_SPOKEN_CHARACTERS,
    REST_ON_SCREEN,
    VoiceSession,
    is_cancel_phrase,
    is_stop_phrase,
)
from interfaces.wake import is_kill_phrase, words_after_wake

CHECK_REPLY_MS = 150
CHECK_VOICE_MS = 100
FILLER_AFTER_MS = 3000  # in a call, if the answer takes longer than this, Kairo says a short filler
FILLERS = ["One moment.", "Let me check.", "Give me a second."]
CONTINUE_AFTER_MS = 600  # after a "your turn in Chrome" card is approved, Kairo goes on by itself
HANDOFF_DONE = "I have done my part in Chrome. Please continue."
CHECK_COUNTDOWN_MS = 200  # how often the chat looks for a send waiting its countdown (D-64)
SAID_NO_SECONDS = 5.0     # a whole "no" sentence that arrives this soon after a cancel is not a new question
VOICE_STATUS = {
    "loading": "⏳  Loading the speech model (first time takes a few seconds)...",
    "ready": "🎤  Ready. Click the mic and speak.",
    "listening": "🔴  Listening... speak now (I stop when you pause)",
    "transcribing": "✍  Turning your speech into text...",
    "speaking": "🔊  Speaking... click the mic to interrupt",
}
THINKING_FRAMES = ["●  ○  ○", "○  ●  ○", "○  ○  ●"]
PLACEHOLDER = "Ask Kairo anything about your files..."
SUGGESTIONS = ["What's in my Downloads?", "Why is my laptop slow?", "Find my resume"]


def plain_text(markdown: str) -> str:
    """Remove markdown marks (**bold**, `code`, # headings) that a plain text box would show as-is."""
    text = markdown.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)


class ChatView(tk.Frame):
    """The chat tab: messages, suggestion chips, an input box, Send and New chat."""

    def __init__(self, parent: tk.Misc, ask_function: Callable[[str, str | None], Reply] = ask,
                 voice_factory: Callable[[], VoiceSession] = VoiceSession,
                 approve_function: Callable[..., dict[str, Any]] = approvals.approve,
                 deny_function: Callable[..., None] = approvals.deny,
                 call_brain: Callable[[str | None], Any] | None = None,
                 countdowns: Callable[[], list[Countdown]] = countdown.active,
                 cancel_countdown: Callable[..., int] = countdown.cancel) -> None:
        super().__init__(parent, bg=COLORS["panel"])
        self.ask_function = ask_function  # tests pass a fake brain here
        # A call's warm brain (LiveBrain, D-43), made with the conversation's id when a call starts.
        # None: each question of a call starts its own brain through ask_function, like typed chat.
        self.call_brain = call_brain
        self.live: Any = None
        self.voice_factory = voice_factory  # ...and a fake microphone here
        self.approve_function = approve_function  # used by the approval cards (D-25)
        self.deny_function = deny_function
        self.countdowns = countdowns  # sends waiting their countdown (D-64); tests pass fakes
        self.cancel_countdown = cancel_countdown
        self.counting: dict[int, Countdown] = {}  # the countdowns shown right now, by number
        self.on_countdown: Callable[[list[Countdown]], None] | None = None  # the K button shows them too
        self._said_no_at = -SAID_NO_SECONDS
        self.cards: dict[int, ApprovalCard] = {}  # approval cards shown in the chat, by ticket number
        self.cards_on_call_screen: set[int] = set()  # tickets whose card is on the call screen right now
        self.voice: VoiceSession | None = None  # created the first time Voice or Call is used
        self.mode = "chat"
        self.voice_busy = False  # Voice mode: listening or transcribing right now
        # Call mode (D-19)
        self.on_call_event: Callable[[str, Any], None] | None = None  # the call screen listens here
        self.muted = False
        self.listening = False
        self.next_questions: list[str] = []  # said in a call while Kairo worked: asked after this answer (D-63)
        self.call_started = 0.0
        self._question_number = 0
        self._spoke_for = 0  # the question Kairo already said something about ("Let me check...")
        self._utterance: Any = None  # the sentences being said while Claude writes them (D-69)
        self._streamed = False       # this question's answer went to the voice while it was written
        self._streamed_characters = 0
        self._caption = ""
        self.session_id: str | None = None
        self.busy = False
        self.replies: queue.Queue[tuple[str, object]] = queue.Queue()
        self._frame = 0
        self.scale = ui_scale(self)
        self._build()
        self._add_message("Kairo", "Hi! I can find files anywhere on your PC and read what is inside them "
                                   "(text, code, PDF and Word), look at your photos and screenshots, "
                                   "except secrets and system folders. I can also check "
                                   "your battery, memory, disk space and busy programs, and delete files "
                                   "anywhere I can look, but only after you approve. "
                                   "Try a suggestion below, or type your own question.", "kairo")
        self.after(CHECK_COUNTDOWN_MS, self._check_countdowns)

    # ---------- Layout ----------

    def _build(self) -> None:
        pad = round(12 * self.scale)
        # Packed from the BOTTOM first, so the message area can never squeeze the input away (see DEVLOG).
        self.input_row = self._build_input_row(pad)
        self.input_row.pack(side="bottom", fill="x", padx=pad, pady=(0, pad))
        self.chips = self._build_chips(pad)
        self.chips.pack(side="bottom", fill="x", padx=pad, pady=(round(6 * self.scale), round(8 * self.scale)))
        self.voice_status = tk.Label(self, text="", font=(FONT, 9, "bold"), fg=COLORS["busy"],
                                     bg=COLORS["panel"], anchor="w")
        self.voice_status.pack(side="bottom", fill="x", padx=pad)
        self.countdown_bar = self._build_countdown_bar(pad)  # packed only while a send waits (D-64)
        self.transcript = self._build_transcript(pad)
        self.transcript.pack(side="top", fill="both", expand=True)

    def _build_countdown_bar(self, pad: int) -> tk.Frame:
        """'Sending in 3...' with what will be sent, and a Cancel button that never takes keyboard focus."""
        bar = tk.Frame(self, bg=COLORS["raised"], highlightthickness=1, highlightbackground=COLORS["busy"])
        self.countdown_label = tk.Label(bar, text="", font=(FONT, 9, "bold"), fg=COLORS["text"], bg=COLORS["raised"],
                                        anchor="w", justify="left", wraplength=round(420 * self.scale))
        self.countdown_label.pack(side="left", fill="x", expand=True, padx=pad, pady=round(6 * self.scale))
        self.cancel_button = tk.Button(bar, text="Cancel", command=self.cancel_clicked, bg=COLORS["refused"],
                                       fg="#ffffff", activebackground=COLORS["error"], activeforeground="#ffffff",
                                       relief="flat", bd=0, font=(FONT, 10, "bold"), cursor="hand2", takefocus=0,
                                       padx=round(14 * self.scale), pady=round(4 * self.scale))
        self.cancel_button.pack(side="right", padx=pad)
        self._bar_shown = False
        return bar

    def _build_transcript(self, pad: int) -> tk.Text:
        text = tk.Text(self, wrap="word", bg=COLORS["panel"], fg=COLORS["text"], relief="flat", font=(FONT, 10),
                       padx=pad, pady=pad, state="disabled", cursor="arrow", borderwidth=0, highlightthickness=0)
        wide = round(90 * self.scale)  # the empty space on the other side of a message
        bubble = round(10 * self.scale)
        text.tag_configure("you_name", foreground=COLORS["muted"], font=(FONT, 8, "bold"), justify="right",
                           spacing1=round(10 * self.scale))
        margins = {"lmargincolor": COLORS["panel"], "rmargincolor": COLORS["panel"]}  # bubble color only on the text
        text.tag_configure("you", background=COLORS["accent"], foreground="#ffffff", justify="right",
                           lmargin1=wide, lmargin2=wide, rmargin=bubble, spacing1=4, spacing3=4, **margins)
        text.tag_configure("kairo_name", foreground=COLORS["accent_light"], font=(FONT, 8, "bold"),
                           spacing1=round(10 * self.scale), lmargin1=bubble)
        text.tag_configure("kairo", background=COLORS["raised"], foreground=COLORS["text"],
                           lmargin1=bubble, lmargin2=bubble, rmargin=wide, spacing1=4, spacing3=4, **margins)
        text.tag_configure("error", background="#3a2a1a", foreground=COLORS["error"],
                           lmargin1=bubble, lmargin2=bubble, rmargin=wide, spacing1=4, spacing3=4, **margins)
        text.tag_configure("muted", foreground=COLORS["muted"], font=(FONT, 9, "italic"), justify="center",
                           spacing1=round(8 * self.scale))
        text.tag_configure("thinking", foreground=COLORS["accent_light"], font=(FONT, 10, "bold"),
                           lmargin1=bubble, spacing1=round(10 * self.scale))
        return text

    def _build_chips(self, pad: int) -> tk.Frame:
        """Quick questions you can click instead of typing."""
        chips = tk.Frame(self, bg=COLORS["panel"])
        for suggestion in SUGGESTIONS:
            chip = tk.Button(chips, text=suggestion, command=lambda text=suggestion: self.submit(text),
                             bg=COLORS["raised"], fg=COLORS["muted"], activebackground=COLORS["border"],
                             activeforeground=COLORS["text"], relief="flat", bd=0, font=(FONT, 9),
                             padx=round(10 * self.scale), pady=round(4 * self.scale), cursor="hand2")
            chip.pack(side="left", padx=(0, round(6 * self.scale)))
            chip.bind("<Enter>", lambda _event, button=chip: button.configure(fg=COLORS["text"]))
            chip.bind("<Leave>", lambda _event, button=chip: button.configure(fg=COLORS["muted"]))
        return chips

    def _build_input_row(self, pad: int) -> tk.Frame:
        row = tk.Frame(self, bg=COLORS["panel"])
        box = tk.Frame(row, bg=COLORS["raised"], highlightthickness=1, highlightbackground=COLORS["border"],
                       highlightcolor=COLORS["accent"])
        box.pack(side="left", fill="x", expand=True, padx=(0, round(8 * self.scale)))
        self.entry = tk.Entry(box, bg=COLORS["raised"], fg=COLORS["muted"], insertbackground=COLORS["text"],
                              relief="flat", font=(FONT, 11), borderwidth=0)
        self.entry.pack(fill="x", padx=round(10 * self.scale), ipady=round(8 * self.scale))
        self.entry.insert(0, PLACEHOLDER)
        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._restore_placeholder)
        self.entry.bind("<Return>", lambda _event: self.send())

        self.mic_button = tk.Button(row, text="🎤", command=self.mic_clicked, bg=COLORS["raised"],
                                    fg=COLORS["text"], activebackground=COLORS["border"], relief="flat", bd=0,
                                    font=(FONT, 12), padx=round(12 * self.scale), pady=round(4 * self.scale),
                                    cursor="hand2")
        self.mic_button.pack(side="left", padx=(0, round(8 * self.scale)))

        self.send_button = tk.Button(row, text="Send  ➤", command=self.send, bg=COLORS["accent"], fg="#ffffff",
                                     activebackground=COLORS["accent_light"], activeforeground="#ffffff",
                                     disabledforeground="#c7c9f9", relief="flat", bd=0, font=(FONT, 10, "bold"),
                                     padx=round(16 * self.scale), pady=round(8 * self.scale), cursor="hand2")
        self.send_button.pack(side="left")
        tk.Button(row, text="⟲", command=self.new_chat, bg=COLORS["panel"], fg=COLORS["muted"],
                  activebackground=COLORS["panel"], activeforeground=COLORS["text"], relief="flat", bd=0,
                  font=(FONT, 13), cursor="hand2", padx=round(8 * self.scale)).pack(side="left")
        return row

    # ---------- Placeholder ("Ask Kairo anything...") ----------

    def _clear_placeholder(self, _event: tk.Event | None = None) -> None:
        if self.entry.get() == PLACEHOLDER:
            self.entry.delete(0, "end")
            self.entry.configure(fg=COLORS["text"])

    def _restore_placeholder(self, _event: tk.Event | None = None) -> None:
        if not self.entry.get():
            self.entry.insert(0, PLACEHOLDER)
            self.entry.configure(fg=COLORS["muted"])

    def focus_input(self) -> None:
        self.entry.focus_set()

    # ---------- Sending and receiving ----------

    def send(self) -> None:
        """Send what is typed in the box."""
        text = self.entry.get()
        if text == PLACEHOLDER:
            return
        if self.submit(text):
            self.entry.delete(0, "end")

    def submit(self, question: str, shown: bool = False) -> bool:
        """Show the question (unless it is already `shown`) and ask the brain in a background thread.
        False if nothing was sent."""
        question = question.strip()
        if not question or self.busy:
            return False
        if not shown:
            self._add_message("You", question, "you")
        self._set_busy(True)
        self._write(f"Kairo  {THINKING_FRAMES[0]}\n", "thinking")
        self._animate_thinking()
        in_call = self.mode == "call"
        threading.Thread(target=self._ask_in_background, args=(question, self.session_id, in_call,
                                                               self.live if in_call else None),
                         daemon=True).start()
        self.after(CHECK_REPLY_MS, self._check_reply)
        if in_call:
            self._question_number += 1
            self._end_utterance()
            self._streamed, self._streamed_characters = False, 0
            self._emit("state", "thinking")
            self.after(FILLER_AFTER_MS, self._say_filler, self._question_number)
        return True

    def new_chat(self) -> None:
        """Forget the conversation, so the next question starts fresh."""
        if self.busy:
            return
        self.session_id = None
        if self.live:  # a call goes on, with a fresh conversation
            self.live.close()
            self._start_live_brain()
        self._write("— new chat —\n", "muted")

    def _ask_in_background(self, question: str, session_id: str | None, spoken: bool, live: Any = None) -> None:
        """Runs in the background thread. Never touches the window, only the queue."""
        try:
            if live:  # a call's warm brain; words before a tool come at once (D-43), sentences as written (D-69)
                reply = live.ask(question, on_progress=lambda words: self.replies.put(("progress", words)),
                                 on_speech=lambda words: self.replies.put(("speech", words)))
            elif spoken:  # a call: ask for a short answer that sounds natural out loud
                reply = self.ask_function(question, session_id, spoken=True)  # type: ignore[call-arg]
            else:
                reply = self.ask_function(question, session_id)
            self.replies.put(("ok", reply))
        except BrainError as error:
            self.replies.put(("error", str(error)))
        except Exception as error:  # noqa: BLE001 - a bug in Kairo must never leave the chat on "Wait..." (AP-36)
            log_event("panel_error", status="error", error=f"{type(error).__name__}: {error}", where="asking")
            self.replies.put(("error", f"Kairo hit an unexpected problem ({type(error).__name__}: {error})."))

    def _check_reply(self) -> None:
        """Runs on the main thread: show the answer when it arrives."""
        try:
            kind, payload = self.replies.get_nowait()
        except queue.Empty:
            self.after(CHECK_REPLY_MS, self._check_reply)
            return
        if kind in ("progress", "speech"):
            if kind == "progress":
                self._say_progress(str(payload))
            else:
                self._say_streamed(payload if isinstance(payload, str) else None)
            self.after(1, self._check_reply)  # more may be waiting already: sentences come close together
            return
        self._end_utterance()
        self._remove_thinking()
        spoken = False
        try:
            if kind == "ok" and isinstance(payload, Reply):
                spoken = payload.spoken and self._streamed
                self.session_id = payload.session_id
                answer = plain_text(payload.text)
                self._add_message("Kairo", answer, "kairo")
                for ticket in payload.tickets:  # DANGEROUS actions waiting for my OK (D-25)
                    self.show_approval(ticket)
            else:  # a kill-switch stop explains itself; anything else is a real problem
                answer = str(payload) if "kill switch" in str(payload) else f"Sorry, something went wrong. {payload}"
                self._add_message("Kairo", answer, "error")
        finally:  # the answer is here: whatever went wrong showing it, never stay on "Wait..." (see DEVLOG)
            self._set_busy(False)
        if self.mode == "call" and self.voice:
            self._emit("kairo", answer)
            if spoken:
                self.voice.answered(answer)  # already said while Claude wrote it (D-69): never twice
                if not self.muted:
                    self._keep_listening()
            elif self.muted:
                self.voice.say(answer)  # mic is off: Kairo still talks, but does not listen
            else:
                self.voice.answer(answer)  # the call is listening already: talking over Kairo interrupts it
                self._keep_listening()
            if self.next_questions:  # what you said while Kairo worked comes next (D-63)
                self._emit("you", self.next_questions[0])
                self.submit(self.next_questions.pop(0), shown=True)

    # ---------- Modes: chat, voice (one spoken question), call (a hands-free conversation) ----------

    def set_mode(self, mode: str, wake_audio: Any = None) -> None:
        """'chat', 'voice' or 'call'. Voice and Call load the speech model in the background.
        `wake_audio`: the call was started by "Wake up Kairo" (D-45), with this sentence."""
        if self.mode == "call" and mode != "call":
            self.end_call(notify=False)
        self.mode = mode
        if mode == "chat":
            self._stop_voice()
            self.voice_status.configure(text="")
            return
        self._ensure_voice()
        if mode == "call":
            self.start_call(wake_audio)
        else:
            self._write("Voice mode: click 🎤 and speak. Your words become the question.\n", "muted")

    def start_call(self, wake_audio: Any = None) -> None:
        """Start a hands-free call: listen, answer out loud, listen again, until you hang up.
        Started by "Wake up Kairo, what's my battery?" (D-45): the words after the phrase are the first question."""
        self.mode = "call"
        self.muted = False
        self.call_started = time.monotonic()
        voice = self._ensure_voice()
        woke = "You said “Wake up Kairo”. " if wake_audio is not None else ""
        self._write(f"📞  {woke}Call started. Just talk. Say \"bye\" to hang up, or \"Kairo stop\" to stop "
                    "everything.\n", "muted")
        self._start_live_brain()  # Claude Code starts while you say your first sentence
        self._emit("state", "connecting")
        self.listening = True
        if wake_audio is None:
            voice.listen(keep_mic_open=True)  # the mic stays on for the whole call, like a phone (D-21)
        else:  # only the phrase: "nothing" comes back, and the call listens as usual
            voice.hear(wake_audio, keep=words_after_wake)

    def end_call(self, notify: bool = True) -> None:
        """Hang up: stop listening and speaking, go back to typing."""
        self._end_utterance()
        if self.voice:
            self.voice.stop()
        if self.live:  # an answer still coming finishes first, then the call's brain ends
            self.live.close()
            self.live = None
        self.listening = False
        self.next_questions.clear()  # hung up (or the kill switch): nothing said before goes on
        minutes, seconds = divmod(int(time.monotonic() - self.call_started), 60)
        self._write(f"📞  Call ended ({minutes}:{seconds:02d}).\n", "muted")
        self.mode = "chat"
        self.voice_status.configure(text="")
        for ticket_id in sorted(self.cards_on_call_screen):  # undecided cards come back to the chat
            self._move_to_chat(ticket_id)
        self.cards_on_call_screen.clear()
        if notify:
            self._emit("ended", "")

    def on_stopped(self, who: str) -> None:
        """The kill switch was pressed (D-31): hang up, stop talking and listening, and say so."""
        if self.mode == "call":
            self.end_call()
        elif self.voice:
            self._stop_voice()
        self._write(f"■  Kairo stopped ({who}). Everything it was doing has ended, and waiting approvals "
                    "were cancelled. Press Resume to go on.\n", "error")

    def note(self, text: str) -> None:
        """A line from Kairo's window itself, not from the AI (like "Kairo was updated")."""
        self._write(f"⟳  {text}\n", "error")

    def toggle_mute(self) -> bool:
        """Mute or unmute the mic during a call. Returns True if now muted."""
        self.muted = not self.muted
        if self.voice and self.muted:
            self.voice.stop_listening()
            self.listening = False  # so Unmute always opens the mic again, even while Kairo works (D-63)
            self._emit("state", "muted")
        else:
            self._keep_listening()  # even while Kairo works (D-63)
        return self.muted

    def _keep_listening(self) -> None:
        """A call listens all the time, also while Kairo works (D-63), unless muted or already listening."""
        if self.mode == "call" and self.voice and not self.muted and not self.listening:
            self.listening = True
            self.voice.listen(keep_mic_open=True)

    def interrupt(self) -> None:
        """Make Kairo stop talking right now, and listen (like tapping the orb in a call)."""
        if self.voice:
            self.voice.interrupt()

    def _say_filler(self, question_number: int) -> None:
        """If an answer takes a while, say "One moment" like a person on a call would
        (not when Kairo already said what it is doing)."""
        if (self.mode == "call" and self.busy and question_number == self._question_number
                and self._spoke_for != question_number and self.voice):
            self.voice.say(FILLERS[question_number % len(FILLERS)], filler=True)

    def _say_progress(self, words: str) -> None:
        """Words Claude wrote before using a tool ("On it."): show them, and in a call say them now, while
        the tool runs. Like Skydive (D-64), only the FIRST words of a question are said; later ones are only
        shown, so Kairo never narrates every step. The dots go on: the answer is still coming."""
        words = plain_text(words)
        self._remove_thinking()
        self._add_message("Kairo", words, "kairo")
        self._write(f"Kairo  {THINKING_FRAMES[self._frame]}\n", "thinking")
        if self.mode == "call" and self.voice and self._spoke_for != self._question_number:
            self._spoke_for = self._question_number
            self._emit("kairo", words)
            self.voice.say(words)

    def _say_streamed(self, words: str | None) -> None:
        """A sentence of the answer while Claude is still writing it (D-69): in a call it is said at once, after
        what Kairo is saying, and the caption shows the words so far. None: that block of text is done.
        Like a typed answer, speech stops at MAX_SPOKEN_CHARACTERS with "The rest is on your screen.\""""
        if words is None:
            self._end_utterance()
            return
        if self.mode != "call" or not self.voice or self._streamed_characters >= MAX_SPOKEN_CHARACTERS:
            return
        words = plain_text(words)
        if self._utterance is None:
            self._utterance = self.voice.say_stream()
            self._spoke_for = self._question_number  # no filler, and the progress does not say "On it." again
            self._streamed, self._caption = True, ""
        if self._streamed_characters and self._streamed_characters + len(words) > MAX_SPOKEN_CHARACTERS:
            self._streamed_characters = MAX_SPOKEN_CHARACTERS  # nothing more is said of this answer
            self._utterance.add(REST_ON_SCREEN)
            return
        self._streamed_characters += len(words)
        self._caption = f"{self._caption} {words}".strip()
        self._emit("kairo", self._caption)
        self._utterance.add(words)

    def _end_utterance(self) -> None:
        """The streamed words are complete (or the call ended): the voice says what it has, then moves on."""
        if self._utterance is not None:
            self._utterance.end()
            self._utterance = None

    def _start_live_brain(self) -> None:
        """A call's warm brain (D-43), started in the background so the window never waits."""
        if self.call_brain:
            self.live = self.call_brain(self.session_id)
            threading.Thread(target=self.live.start, daemon=True).start()

    def _emit(self, kind: str, text: Any) -> None:
        """Tell the call screen what is happening (the orb, the state, live captions, approval cards)."""
        if self.on_call_event:
            self.on_call_event(kind, text)

    # ---------- Countdowns: a send waits a few seconds, and I can say no (D-64) ----------

    def _check_countdowns(self) -> None:
        """Runs on the main thread, all the time: show the sends that are waiting their countdown."""
        if not self.winfo_exists():
            return
        try:
            current = self.countdowns()
        except (OSError, sqlite3.Error) as error:  # never let a busy file break the chat
            log_event("panel_error", status="error", error=f"{type(error).__name__}: {error}", where="countdown")
            current = []
        self.show_countdowns(current)
        self.after(CHECK_COUNTDOWN_MS, self._check_countdowns)

    def show_countdowns(self, current: list[Countdown]) -> None:
        """The bar shows the first waiting send and its seconds; a new one is said out loud in a call."""
        new = [waiting for waiting in current if waiting.id not in self.counting]
        self.counting = {waiting.id: waiting for waiting in current}
        if self.on_countdown:
            self.on_countdown(current)
        if not current:
            if self._bar_shown:
                self.countdown_bar.pack_forget()
                self._bar_shown = False
            return
        first = current[0]
        seconds = max(1, math.ceil(first.seconds_left()))
        detail = f"\n“{first.detail}”" if first.detail else ""
        self.countdown_label.configure(text=f"⏳  Sending in {seconds}…   {first.what}{detail}")
        if not self._bar_shown:
            self.countdown_bar.pack(side="bottom", fill="x", padx=round(12 * self.scale),
                                    pady=(0, round(6 * self.scale)), before=self.transcript)
            self._bar_shown = True
        if new and self.mode == "call" and self.voice:
            self._emit("kairo", f"Sending in {seconds}… say “no” to cancel.")
            self.voice.say(f"Sending in {seconds}.")  # no "no" in it: its echo must never cancel it

    def cancel_clicked(self) -> None:
        """My click on Cancel (or on the K button while it counts): nothing waiting is sent."""
        if self.cancel_countdown("panel"):
            self._write("✗  You cancelled it, so it was not sent.\n", "muted")

    def _cancel_by_voice(self) -> None:
        """A short spoken "no" during a countdown."""
        self._said_no_at = time.monotonic()
        if self.counting and self.cancel_countdown("voice"):
            self._write("✗  You said no, so it was not sent.\n", "muted")
            self.voice_status.configure(text="🎤  Cancelled.")

    def _stopped_by_voice(self, value: str) -> bool:
        """A sentence that stops something, from me or anyone in the room (D-66): "Kairo stop" (the kill switch,
        D-56), a "no" during a send's countdown (D-64), or "bye" in a call. True if it was one of them."""
        if is_kill_phrase(value):  # the kill switch, never a question for the AI
            self._emit("you", value)
            self.voice_status.configure(text=f"🎤  Heard: \"{value}\"")
            killswitch.stop("voice")  # the panel sees it within a second and hangs up (on_stopped)
            return True
        if self._is_countdown_no(value):  # never a new question, never a hang-up
            self._emit("you", value)
            self._cancel_by_voice()
            self._keep_listening()
            return True
        if self.mode == "call" and is_stop_phrase(value):
            self._emit("you", value)
            self.end_call()  # stops the mic and the voice first...
            if self.voice:
                self.voice.say("Okay, bye!")  # ...then says goodbye
            return True
        return False

    def _is_countdown_no(self, words: str) -> bool:
        """A short "no" while a send counts down, or the whole sentence of a "no" that already cancelled one."""
        recent = time.monotonic() - self._said_no_at < SAID_NO_SECONDS
        return (bool(self.counting) or recent) and is_cancel_phrase(words)

    # ---------- Approvals (D-25) ----------

    def show_approval(self, ticket: Ticket) -> None:
        """A DANGEROUS action waits for my OK: show its card in the chat, or on the call screen in a call.

        A card that cannot be built (a kind this window does not know, or any bug) never breaks the
        chat, the other cards or the call: Kairo says so in one line instead (see DEVLOG 2026-11-28).
        """
        try:
            if self.mode == "call" and self.on_call_event:
                self.cards_on_call_screen.add(ticket.id)
                self._emit("approval", ticket)
            else:
                self._add_card(ticket)
        except Exception as error:  # noqa: BLE001 - one bad card must never freeze the panel
            self.cards_on_call_screen.discard(ticket.id)
            self._card_failed(ticket, error)

    def _card_failed(self, ticket: Ticket, error: Exception) -> None:
        """Nothing runs without my OK, so a card that cannot be shown simply waits, then expires."""
        log_event("panel_error", status="error", error=f"{type(error).__name__}: {error}",
                  where=f"approval card {ticket.id}")
        self._write(f"⚠  Approval {ticket.id} could not be shown here ({error}). Nothing happens without "
                    "your OK. If Kairo was just updated, restart the panel: right-click the K button → Quit "
                    "Kairo desktop, then run .\\dashboard, and ask again.\n", "error")

    def make_card(self, parent: tk.Misc, ticket: Ticket, compact: bool = False) -> ApprovalCard:
        """The one place cards are made, so the chat and the call screen behave the same."""
        return ApprovalCard(parent, ticket, on_decided=self._approval_decided, compact=compact,
                            approve_function=self.approve_function, deny_function=self.deny_function)

    def _add_card(self, ticket: Ticket) -> None:
        """Put the card into the conversation, under Kairo's answer."""
        card = self.make_card(self.transcript, ticket)
        self.cards[ticket.id] = card
        bubble = round(10 * self.scale)
        self.transcript.configure(state="normal")
        self.transcript.window_create("end", window=card, padx=bubble, pady=round(6 * self.scale))
        self.transcript.insert("end", "\n")
        self.transcript.configure(state="disabled")
        # Scroll only after Tk has measured the card: before that it counts as tiny, and the
        # chat stopped at the card's top edge, hiding the plan and the buttons (see DEVLOG).
        self.transcript.update_idletasks()
        self.transcript.yview_moveto(1.0)
        self.transcript.see(str(card))  # ...and then its top line too, when it fits

    def _approval_decided(self, ticket: Ticket, message: str, done: bool) -> None:
        """A card reports what happened. A card on the call screen also leaves a line in the chat.
        After my turn in Chrome (a login, a code), Kairo goes on by itself (D-37)."""
        if done and ticket.action == "browser_handoff":
            self.after(CONTINUE_AFTER_MS, self._continue_after_handoff)
        if ticket.id in self.cards_on_call_screen:
            self.cards_on_call_screen.discard(ticket.id)
            self._write(f"{'✓' if done else '✗'}  {message}\n", "muted")
            self._emit("kairo", message)  # shown as Kairo's caption on the call screen
        elif ticket.id in self.cards and self._is_last_in_chat(self.cards[ticket.id]):
            self.transcript.update_idletasks()
            self.transcript.yview_moveto(1.0)  # the card grew with its outcome: keep it in view

    def _continue_after_handoff(self) -> None:
        """Tell Kairo I finished my part in Chrome, as soon as it is free to listen."""
        if self.busy:
            self.after(CONTINUE_AFTER_MS, self._continue_after_handoff)
            return
        self.submit(HANDOFF_DONE)

    def _is_last_in_chat(self, card: ApprovalCard) -> bool:
        """True if nothing was written under this card since it appeared."""
        return bool(self.transcript.compare(self.transcript.index(str(card)), ">=", "end-2l"))

    def _move_to_chat(self, ticket_id: int) -> None:
        """The call ended before I decided: the card comes back in the chat (or what happened to it)."""
        ticket = approvals.get(ticket_id)
        if ticket is None:
            return
        if ticket.status == "waiting":
            self.show_approval(ticket)  # the chat again by now; a card that fails never stops the hang-up
        else:
            self._write(f"Approval {ticket.id}: {approvals.status_text(ticket)}\n", "muted")

    def mic_clicked(self) -> None:
        """Start listening (works in every mode), or stop whatever voice work is going on."""
        if self.voice_busy:
            self._stop_voice()
            return
        if self.busy:
            return
        voice = self._ensure_voice()
        self.voice_busy = True
        self.mic_button.configure(bg=COLORS["refused"])
        voice.listen()

    def _ensure_voice(self) -> VoiceSession:
        """Create the voice session the first time, start checking its events, and load the model."""
        if self.voice is None:
            self.voice = self.voice_factory()
            self.after(CHECK_VOICE_MS, self._check_voice)
            self.voice.prepare()
        return self.voice

    def _stop_voice(self) -> None:
        if self.voice:
            self.voice.stop()
        self.voice_busy = False
        self.mic_button.configure(bg=COLORS["raised"])
        if self.mode != "chat":
            self.voice_status.configure(text=VOICE_STATUS["ready"])

    def _check_voice(self) -> None:
        """Runs on the main thread: handle what the voice session reports."""
        if not self.winfo_exists():
            return
        # Only the events waiting right now: handling one can create more (a call listens again),
        # and those wait for the next check instead of looping here forever.
        for _ in range(self.voice.events.qsize() if self.voice else 0):
            kind, value = self.voice.events.get_nowait()
            self._on_voice_event(kind, value)
        self.after(CHECK_VOICE_MS, self._check_voice)

    def _on_voice_event(self, kind: str, value: str) -> None:
        if kind == "partial":  # live words while you talk (D-63): shown, never sent
            if self.counting and is_cancel_phrase(value):  # "no" cancels a send at once, before you finish (D-64)
                self._cancel_by_voice()
                return
            if self.listening or self.voice_busy:
                self.voice_status.configure(text=f"🎤  {value}…", fg=COLORS["busy"])
                if self.mode == "call":
                    self._emit("hearing", value)
            return
        if kind == "status":
            self.voice_status.configure(text=VOICE_STATUS.get(value, ""), fg=COLORS["busy"])
            if self.mode == "call" and not (self.muted and value == "listening"):
                self._emit("state", value)
            return
        self.voice_busy = False
        self.listening = False
        self.mic_button.configure(bg=COLORS["raised"])
        if kind == "someone":  # a person in the room who is not me (the voice lock, D-66): may only stop or cancel
            if not self._stopped_by_voice(value):
                self.voice_status.configure(text="🎤  Another voice: ignored (only yours can ask).")
                if self.mode == "call":
                    self._keep_listening()
            return
        if kind == "heard":
            if self._stopped_by_voice(value):
                return
            self.voice_status.configure(text=f"🎤  Heard: \"{value}\"")
            if self.mode == "call" and self.busy:  # Kairo is still working: this comes next (D-63)
                self._add_message("You", value, "you")
                self._write("    (Kairo will do this right after the current task)\n", "muted")
                self.next_questions.append(value)
                if self.voice:
                    self.voice.say("Got it, right after this.")
            else:
                self.submit(value)
            self._emit("you", value)
            self._keep_listening()
        elif kind == "nothing":
            if self.mode == "call":
                self._keep_listening()  # a call keeps listening until you hang up, also while Kairo works
            else:
                self.voice_status.configure(text="🎤  I didn't hear anything. Click the mic to try again.")
        elif kind == "error":
            self.voice_status.configure(text="⚠  Voice is not available right now.", fg=COLORS["error"])
            self._emit("error", value)
            self._add_message("Kairo", value, "error")

    def _animate_thinking(self) -> None:
        """Move the dots while Kairo thinks."""
        if not self.busy:
            return
        self._frame = (self._frame + 1) % len(THINKING_FRAMES)
        ranges = self.transcript.tag_ranges("thinking")
        if ranges:
            self.transcript.configure(state="normal")
            self.transcript.delete(ranges[0], ranges[1])
            self.transcript.insert(ranges[0], f"Kairo  {THINKING_FRAMES[self._frame]}\n", "thinking")
            self.transcript.configure(state="disabled")
        self.after(400, self._animate_thinking)

    def _remove_thinking(self) -> None:
        ranges = self.transcript.tag_ranges("thinking")
        if ranges:
            self.transcript.configure(state="normal")
            self.transcript.delete(ranges[0], ranges[1])
            self.transcript.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.send_button.configure(state="disabled" if busy else "normal", text="Wait..." if busy else "Send  ➤")

    # ---------- Writing into the message area ----------

    def _add_message(self, who: str, text: str, tag: str) -> None:
        """A name line, then the message as a colored block (right side for you, left for Kairo)."""
        name_tag = "you_name" if tag == "you" else "kairo_name"
        self._write(f"{who}\n", name_tag)
        self._write(f" {text} \n", tag)

    def _write(self, text: str, tag: str) -> None:
        self.transcript.configure(state="normal")
        self.transcript.insert("end", text, tag)
        self.transcript.configure(state="disabled")
        self.transcript.see("end")
