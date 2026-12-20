# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — ZETA.

Ties together the local model, the action engine and memory. A turn: local
commands first (actions, memory commands), then the action chooser of the
local model, then the conversation, streamed. Everything runs on this
computer: there is no online AI service to fall back to.
"""
from __future__ import annotations

import re
import threading
from typing import Callable

from i18n import language, speaking, tr
from i18n_data import load

from . import context, store, websearch
from .providers.ollama import InsufficientMemoryError
from .memory import HISTORY_TURNS, MAX_TURNS, Memory, approx_tokens, history_budget, trim_history
from .providers.base import CancelToken, Canceled, ProviderError, Message, Provider, Reply, turn
from .registry import REPLY_LANGUAGE, Registry, always_language, current_system_prompt, load_settings
from .agent import agent as _agent
from .agent.agent import ConfirmationRequest
from .agent.understanding import is_howto_question, not_a_command, understanding as _understand

NOT_CONFIGURED = tr(
    "ZETA has no local model to answer with yet.\n"
    "Open Settings › AI to start Ollama or download a model: it runs on this computer, "
    "also without Internet.")

# How long a verified fact of the local reference is used without looking
# the question up on the web (the reference is renewed with every release)
REFERENCE_FRESH_DAYS = 180


def _public_fact(text: str) -> bool:
    """A fact about a person, a place, a work or an idea that a public source
    answers («who directed Vertigo?», «capital of Peru»), not an
    explanation and not something about this computer (sources/lookup.py)."""
    from .sources import lookup
    route = lookup.route(text)
    return route is not None and route.name != "sun" and (
        route.name != "encyclopedia" or bool(websearch.encyclopedic_subject(text)))


class Assistant:
    def __init__(self, provider: Provider | None = None):
        self.registry = Registry()
        self.provider = provider or self.registry.resolve_default()
        self.memory = Memory()
        self.history: list[Message] = self._clean(self.memory.load_history())
        # one request at a time (see respond)
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._issued = 0
        self._canceled_upto = 0
        self._token: CancelToken | None = None
        self._notes = []
        self.last_turn = self._fresh_turn()
        # the previous turn ended with a reply of the model (not a command):
        # «translate it», «make it shorter» are then about that reply
        self._last_was_reply = False

    @classmethod
    def _clean(cls, history: list[Message]) -> list[Message]:
        """Remove from the history the replies that were function calls written
        as text (and the question that caused them): when the model read them
        back, they pushed it to answer that way again."""
        out: list[Message] = []
        for m in history:
            if m.role == "assistant" and cls._is_raw_tool_call(m.content):
                if out and out[-1].role == "user":
                    out.pop()
                continue
            out.append(m)
        return out

    def adopt(self, question: str, answer: str) -> None:
        """A question already answered by the local model elsewhere (the
        search panel, 6.0) joins the conversation as if it was asked here,
        without asking the model again."""
        with self._lock:
            self.history += [Message("user", question), Message("assistant", answer)]
            self._last_was_reply = True
            self._close_history()
            self.memory.save_turn(question, answer)

    def local_command(self, text: str,
                      confirm: Callable[[ConfirmationRequest], bool] | None = None,
                      on_text: Callable[[str], None] | None = None) -> str | None:
        """Run a command recognized locally, without an AI model: the agent
        understands it, runs it and verifies it. None = not a command. A
        plan (several steps) shows its ticks through on_text and stops
        between two steps when the request is canceled."""
        actions = _understand(text)
        if actions:
            return _agent.run_all(actions, confirm, origin="local", on_text=on_text, stop=self._canceled)
        return None

    # --- one request at a time -------------------------------------------
    def cancel(self) -> None:
        """Stop the request in progress, from any thread: its connection is
        closed (the HTTP stream really stops) and its turn is discarded."""
        with self._state_lock:
            self._canceled_upto = self._issued
            token = self._token
        if token is not None:
            token.cancel()

    def _cancel_older(self, ticket: int) -> None:
        with self._state_lock:
            self._canceled_upto = max(self._canceled_upto, ticket - 1)
            token = self._token
        if token is not None:
            token.cancel()

    def _canceled(self) -> bool:
        token = self._token
        return token is not None and token.canceled

    def respond(self, text: str,
                confirm: Callable[[ConfirmationRequest], bool] | None = None,
                allow_ai: bool = True,
                on_text: Callable[[str], None] | None = None,
                consent: Callable[[list], str | None] | None = None) -> str:
        """A full turn: local commands first, then (if needed) the AI model.

        One request per conversation: a new one cancels the one still running
        (no duplicate replies, no two requests fighting over the history).
        `consent(services)` asks «Search the web?» and returns "yes",
        "always", "no" or None. After the call, `last_turn` tells the
        interface what else to show (sources, the model that answered,
        whether the turn was canceled).
        """
        with self._state_lock:
            self._issued += 1
            ticket = self._issued
        self._cancel_older(ticket)
        if not self._lock.acquire(timeout=30):
            return tr("ZETA is still finishing the previous request. Try again in a moment.")
        try:
            with self._state_lock:
                canceled = ticket <= self._canceled_upto
                self._token = CancelToken()
            self.last_turn = self._fresh_turn()
            if canceled:
                self.last_turn["canceled"] = True
                return tr("Request canceled.")
            self.last_turn["language"] = self._reply_language(text)
            with speaking(self.last_turn["language"]), turn(self._token):
                return self._respond(text, confirm, allow_ai, on_text, consent)
        finally:
            with self._state_lock:
                self._token = None
            self.provider.cancel_token = None
            restore = getattr(self, "_restore_model", None)
            if restore is not None:                  # back to the usual model
                restore[0].config.model = restore[1]
                self._restore_model = None
            self._lock.release()

    @staticmethod
    def _reply_language(text: str):
        """Language of ZETA's own texts for this question (confirmations,
        quick answers, notes): the one the user wrote in when it is clearly a
        different language with a ZETA translation, unless Settings › AI ›
        Reply language says "always the system language". None = system."""
        if load_settings().get(REPLY_LANGUAGE) == "system":
            return None
        lang = websearch.reply_language(text)
        return lang if lang and lang != language() else None

    def _earlier_language(self) -> str:
        """The language of the previous question in the history ("it",
        "en", or "" when it did not show one), read from the question
        without ZETA's note."""
        for m in reversed(self.history):
            if m.role == "user":
                asked = (m.content or "").split("\n\n[", 1)[0]
                return websearch.reply_language(asked)
        return ""

    @staticmethod
    def _fresh_turn() -> dict:
        # language: the one of ZETA's texts for this turn (None = system),
        # for the notes shown with the answer. model: the local model that
        # answered, when it is not the usual one (a smaller fallback).
        # reference: local reference entries used for a current fact.
        return {"sources": [], "reference": [], "canceled": False, "error": "", "web": "",
                "language": None, "model": ""}

    def _reply_follow_up(self, text: str) -> bool:
        """«translate it», «make it shorter» right after a reply of the model,
        without naming the selection or the clipboard and with no text
        selected anywhere: about that reply (the model has it in the
        conversation). Text the user has selected always comes first."""
        if not getattr(self, "_last_was_reply", False):
            return False
        try:
            from . import texts
            req = texts.parse(text)
            if not (req and req.action == "rewrite" and not req.explicit):
                return False
            return not (texts.paste(True) or "").strip()
        except Exception:  # noqa: BLE001 - never in the way of the request
            return False

    def _respond(self, text, confirm, allow_ai, on_text, consent) -> str:
        empty = self._says_nothing(text)
        if empty is not None:
            return empty
        follow_up = self._reply_follow_up(text)
        self._last_was_reply = False
        self.provider.cancel_token = self._token
        from . import guest                  # guest mode (5.0): another conversation, nothing
        closed = guest.screen(self, text)    # of the owner's is read or written
        if closed is not None:
            return closed
        # 6.0 «use the computer to ...», «do it for me», and the answer to a
        # session that is waiting for the user (agent/cap_computer.py)
        if allow_ai:
            from .agent import cap_computer
            used = cap_computer.respond(self, text, on_text, confirm)
            if used is not None:
                return used
        remembered = self.memory_command(text, confirm)
        if remembered is not None:
            return remembered
        # 5.0 «read me this page: <address>», «tell me more about the second
        # one» after the headlines (sources/): before read_and_ask, which
        # would take «this page» for the screen
        from . import sources as _facts
        known = _facts.answer(self, text, on_text, confirm, consent, allow_ai)
        if known is not None:
            return known
        # «what's on my screen?», «summarize the file …»: the text is read
        # here, the local model answers (reading.py)
        if allow_ai:
            # 5.0 «what's on the screen?», «describe this image», «what does this
            # error say?»: the local model that sees, or the text read (vision.py)
            from . import vision
            seen = vision.respond(self, text, on_text, confirm, consent)
            if seen is not None:
                return seen
            read = self.read_and_ask(text, on_text=on_text, confirm=confirm, consent=consent)
            if read is not None:
                return read
            # «in which document do I talk about the mortgage?»: answered from
            # the user's own indexed files, with the file and the page
            from . import documents
            found = documents.respond(self, text, on_text)
            if found is not None:
                return found
            # 5.0 «why is the computer slow?», «why doesn't the Wi-Fi work?»:
            # read-only checks, the local model explains them (repair.py)
            from . import repair
            fixed = repair.respond(self, text, on_text)
            if fixed is not None:
                return fixed
        local = None if follow_up else self.local_command(text, confirm, on_text)
        if local is not None:
            self.memory.save_turn(text, local, operation=True)
            if is_howto_question(text):
                # «how do I change the wallpaper?» answered here: it joins the
                # conversation, so «do it for me» finds it (cap_computer)
                self.history += [Message("user", text), Message("assistant", local)]
                self._close_history()
            return local
        if not allow_ai:
            return tr("I didn't understand the command. Try, for example: “open documents”, "
                      "“how much RAM am I using”, “open the terminal”, “close the window”.")
        # the model picks an action from the catalog (only if the sentence
        # talks about one), otherwise we just chat; «what is a CPU?», «how do
        # I take a screenshot?» are questions, never an action; nor is a fact
        # a public source answers («where is the Birth of Venus?»)
        actions = None
        if not (follow_up or not_a_command(text) or _public_fact(text)):
            # several steps, some of them only the model understands (agent.plan_with_model)
            report = {}
            actions = _agent.plan_with_model(text, self.provider, stop=self._canceled, report=report)
            # a request with several steps is never run in part, nor replaced
            # by one action chosen from the whole sentence: nothing is done,
            # and the answer says which step was not understood
            refused = None if actions or self._canceled() else _agent.half_plan(report)
            if refused:
                return refused
            if not actions and not self._canceled():
                actions = _agent.choose_with_model(text, self.provider)
        if self._canceled():
            self.last_turn["canceled"] = True
            return tr("Request canceled.")
        if actions:
            answer = _agent.run_all(actions, confirm, origin="model", on_text=on_text, stop=self._canceled)
            self.memory.save_turn(text, answer, operation=True)
            return answer
        return self.ask(text, on_text=on_text, confirm=confirm, consent=consent)

    def memory_command(self, text: str, confirm=None) -> str | None:
        """«remember that…», «forget…», «what do you know about me?», «call me
        Fra»: answered from the local store, without the model
        (agent/cap_memory.py). None = not one of them."""
        from .agent import cap_memory
        return cap_memory.run(text, confirm)

    def read_and_ask(self, text: str, on_text: Callable[[str], None] | None = None,
                     confirm: Callable[[ConfirmationRequest], bool] | None = None,
                     consent: Callable[[list], str | None] | None = None) -> str | None:
        """«What's on my screen?», «translate what I'm looking at»,
        «summarize the file “…”»: read the text (screen: the window in front,
        recognized locally; file: its text), then the local model answers
        the request with it. None = not such a request."""
        from . import reading
        request = reading.parse(text)
        if request is None:
            return None
        kind, path = request
        if kind == "which_file":
            return tr("Which file? Write its path (for example “summarize ~/Documents/report.pdf”), "
                      "or right-click it in Files and choose “Ask ZETA to Summarize”.")
        if kind == "missing":
            return tr("I can't find the file “{path}”.").format(path=path)
        try:
            doc = reading.screen_text() if kind == "screen" else reading.file_text(path)
        except reading.ReadError as e:
            return str(e)
        if self._canceled():
            self.last_turn["canceled"] = True
            return tr("Request canceled.")
        if not reading.has_words(doc.text):
            if kind == "screen":
                return tr("I found no text in the window in front ({window}). I can read the "
                          "text on the screen, but I can't see pictures: there is no image model "
                          "on this computer.").format(window=doc.source)
            return tr("I found no text in “{name}”. If it is a scanned document, use "
                      "“Copy Text from Image” on it first (right-click in Files).").format(name=doc.source)
        # a summary or a translation needs a longer answer than a chat reply
        config = self.provider.config
        usual = config.max_tokens
        config.max_tokens = max(usual or 0, reading.ANSWER_TOKENS)
        try:
            return self.ask(text, on_text=on_text, confirm=confirm, consent=consent, document=doc)
        finally:
            config.max_tokens = usual

    @staticmethod
    def _says_nothing(text: str) -> str | None:
        """Immediately discard input there is nothing to answer to.

        Without this check an empty line, or one made only of symbols, went to
        the language model: tens of seconds of waiting for a meaningless reply.
        """
        t = (text or "").strip()
        if not t:
            return tr("You didn't write anything. Try “open documents”, "
                      "“what time is it”, “how much RAM am I using”.")
        if not any(c.isalnum() for c in t):
            return tr("I didn't understand “{text}”. Try writing it in words: "
                      "“open settings”, “what time is it”.").format(text=t[:30])
        return None

    def provider_label(self) -> str:
        return tr("{name} (local)").format(name=self.provider.config.label)

    # on_network(site | None): called with the name of the site when ZETA
    # starts looking something up online and with None when it has finished,
    # from the thread of the request; the screen lights a small indicator
    @property
    def on_network(self):
        return websearch.network_listener()

    @on_network.setter
    def on_network(self, callback) -> None:
        websearch.set_network_listener(callback)

    def ask(self, text: str, on_text: Callable[[str], None] | None = None,
            confirm: Callable[[ConfirmationRequest], bool] | None = None,
            consent: Callable[[list], str | None] | None = None,
            document=None, passages=None, facts: str = "") -> str:
        """A conversation turn with the local model.

        `on_text` receives the pieces of the reply as they arrive (streaming);
        without it, or with streaming off in Settings, it is called once, at
        the end. `document`: a reading.Document the request is about (the
        screen, a file): its text goes with this question only, cut to what
        the model reads quickly; the memory keeps the question, not the text.
        `passages`: passages of the user's own files (documents.py) given as
        Sources with this question; no web lookup runs for it.
        `facts`: the state of this computer read just now (repair.py), the
        same way.
        """
        prov = self.provider
        if self._token is None:                  # called directly, not through respond()
            self._token = CancelToken()
        prov.cancel_token = self._token
        self._notes = []
        if not prov.available():
            fallback = self._smaller_model(prov)
            if not fallback:
                return self._not_ready(prov)
        settings = load_settings()
        if document is not None or passages or facts:
            web, sources, reference = "", [], []     # the answer is in the text read
        else:
            web, sources, reference = self._web_context(text, settings, consent)
        if self._canceled():
            self.last_turn["canceled"] = True
            return tr("Request canceled.")
        self.last_turn["web"] = web
        # fixed system prompt + a note with what changes, kept with the
        # question in the history: the local model rereads nothing it has
        # already read (context.py explains why)
        prov.config.system = current_system_prompt(settings)
        note = context.turn_note(web=web, sources=sources, reference=reference,
                                 memories=self.memory.recall(text),
                                 reply_language=websearch.reply_language(text),
                                 always_language=always_language(settings),
                                 spoken=getattr(self, "spoken", False),
                                 earlier_language=self._earlier_language())
        if passages:
            # passages of the user's own files (documents.py), as Sources
            from . import documents
            note = documents.note_with_sources(note, passages)
        if facts:
            from . import repair
            note = repair.note_with_facts(note, facts)

        start = len(self.history)
        asked = text
        if document is not None:
            from . import reading
            body, cut = reading.trim(document.text, reading.budget(prov.config.context,
                                                                   prov.config.max_tokens))
            asked = reading.frame(document, body, cut) + "\n\n" + text
            if cut:
                self._notes.append(tr("(I read only the first part of the text: {shown} of {total} "
                                      "characters.)").format(shown=len(body), total=len(document.text)))
        self.history.append(Message("user", context.with_note(asked, note)))
        if document is not None:
            # the text goes with this question only: the earlier turns stay
            # out of this request (the context of a small computer is short)
            self._window_first = self.history[-1]
        streaming = bool(on_text and getattr(prov.config, "stream", True))
        reply = self._stream_turn(on_text) if streaming else self._turn()
        if reply.error == "memory" and not self._canceled():
            # not enough free memory for the usual model: a smaller installed
            # local model answers this question, if one fits
            if self._smaller_model(prov):
                reply = self._stream_turn(on_text) if streaming else self._turn()

        if reply.error == "canceled" or self._canceled():
            del self.history[start:]
            self.last_turn["canceled"] = True
            return tr("Request canceled.")
        if reply.error:
            # an error is not an answer: it stays out of the history (the
            # model would read it back next time)
            del self.history[start:]
            self.last_turn["error"] = reply.error
            return reply.text
        # no copy of the note, no words of the rules (a text written for
        # the user, texts.py, keeps whatever it says: only answers here)
        final = context.strip_instruction_echo(context.strip_note_echo(reply.text)).strip()
        if getattr(reply, "cut", False):
            final = context.end_at_sentence(final)
        if not final:
            del self.history[start:]
            self.last_turn["error"] = "empty"
            return tr("The model sent an empty reply. Try again, or ask in another way.")
        if on_text and not streaming and not self._is_raw_tool_call(final):
            on_text(final)
        answer = self._close_turn(text, final, start)
        # 5.0 durable facts the user just stated about themselves (memory.learn)
        if document is None and not passages and not facts and answer and self.memory.learn(
                text, websearch.clear_language(text) or language()):
            self._notes.append(tr("(I'll remember it)"))
        if web in ("sources", "fact_sources"):
            self.last_turn["sources"] = sources
            try:
                store.remember_sources(websearch.worth_keeping(sources))
            except Exception:  # noqa: BLE001 - keeping sources is a bonus, not a duty
                pass
        elif web == "reference":
            self.last_turn["reference"] = reference
        elif web in ("off", "fact_off", "explain_off"):
            self._notes.append(tr("(Not verified online: web search is off. You can turn it on "
                                  "in Settings › AI.)"))
        elif web in ("failed", "fact_failed", "explain_failed"):
            self._notes.append(tr("(Not verified online: the web search found no useful source, "
                                  "or the network is unavailable.)"))
        return "\n\n".join([answer] + self._notes) if answer else answer

    def _smaller_model(self, prov) -> str:
        """Switch this turn to a smaller installed model that fits the free
        memory now; "" when there is none. The usual model comes back with
        the next question (respond() restores it)."""
        try:
            smaller = prov.fallback_model()
        except Exception:  # noqa: BLE001
            smaller = ""
        if not smaller:
            return ""
        usual = prov._model()
        self._restore_model = (prov, prov.config.model)
        prov.config.model = smaller
        self.last_turn["model"] = smaller
        self._notes.append(tr("(Answered by the smaller model {small}: there isn't enough free "
                              "memory for {usual} right now.)").format(small=smaller, usual=usual))
        return smaller

    # --- context for the model ---------------------------------------------
    def _window(self) -> list[Message]:
        """The history sent with this request: the latest turns that fit the
        budget (memory.trim_history).

        The window keeps its first message as long as it fits, and when it
        no longer does it is cut down to half the budget: dropping the oldest
        turn at every question would change the beginning of the prompt every
        time, and a local model would reread the whole conversation for each
        question instead of only the new one."""
        budget = history_budget()
        turns = HISTORY_TURNS
        first = getattr(self, "_window_first", None)
        start = next((i for i, m in enumerate(self.history) if m is first), None)
        if start is not None:
            window = self.history[start:]
            if (sum(approx_tokens(m.content) for m in window) <= budget
                    and sum(1 for m in window if m.role == "user") <= turns):
                return window
        window = trim_history(self.history, max(1, turns // 2), budget // 2)
        self._window_first = window[0] if window else None
        return window

    def _web_context(self, text: str, settings: dict, consent) -> tuple[str, list, list]:
        """("", [], []) for ordinary questions; for time-sensitive ones the
        state of the lookup ("sources", "reference", "off", "failed"), the web
        sources found and the local reference entries. Only the question goes
        to the search service; the local reference never leaves the computer."""
        # 5.0 today's facts (sources/): the page just read, the forecast just
        # told, the headlines, the Wikipedia article a question is about
        from . import sources as _facts
        known = _facts.context(self, text, settings)
        if known is not None and known[0] == "sources" and websearch.is_explanation(text) \
                and not websearch.is_time_sensitive(text):
            # ANS 20 Dec: an explanation with only unrelated encyclopedia
            # articles («why is the sky blue» brought "Copula (linguistics)"):
            # they are dropped, and the model explains from what it knows,
            # with the usual "not verified online" note; related ones are
            # read like an encyclopedic fact's (the model may add what it is
            # certain of, saying it is not in them)
            articles = websearch.encyclopedia_sources(known[1])
            if articles:
                kept = websearch.related_sources(text, known[1])
                if not kept:
                    return ("explain_failed" if _facts.online(settings) else "explain_off"), [], []
                if websearch.encyclopedia_sources(kept):
                    return ("fact_sources", kept) + tuple(known[2:])
                known = ("sources", kept) + tuple(known[2:])
        if known is not None:
            if known[0] == "sources" and _public_fact(text) and not websearch.is_time_sensitive(text):
                return ("fact_sources",) + tuple(known[1:])     # 6.0 an encyclopedic fact
            return known
        if not websearch.is_time_sensitive(text):
            # a question about Linux or this system: the command's manual page
            # (offline) and, when online lookups are on, the ArchWiki
            if websearch.is_technical(text):
                try:
                    tech = websearch.technical_lookup(text, settings, token=self._token,
                                                      online=websearch.mode(settings) == "on")
                except Canceled:
                    tech = []
                if tech:
                    return "sources", tech, []
            if _public_fact(text):
                # 6.0 a fact no source checked («who directed …», «capital of
                # …»): only well-known basics; explanations stay as they were
                return ("fact_failed" if _facts.online(settings) else "fact_off"), [], []
            return "", [], []
        # A recent verified entry of the local reference answers at once and
        # offline: nothing is sent, and the model reads a few lines instead
        # of two web excerpts (on an N100 every token is read before the first
        # word). Older entries give way to the web, when it is on.
        try:
            fresh = [k for k in store.search_knowledge(text, limit=2, origins=("reference",))
                     if store.fresh(k.retrieved, REFERENCE_FRESH_DAYS)]
        except Exception:  # noqa: BLE001
            fresh = []
        if fresh:
            return "reference", [], fresh
        state = websearch.mode(settings)
        if state == "ask":
            choice = None
            if consent is not None:
                try:
                    choice = consent(websearch.services(settings))
                except Exception:  # noqa: BLE001 - no answer = no search
                    choice = None
            if choice in ("always", "no"):
                try:
                    websearch.save_choice(choice)
                except OSError:
                    pass
            state = "on" if choice in ("yes", "always") else "off"
        web, sources = "off", []
        if state != "off":
            try:
                sources, _reachable = websearch.lookup(text, settings, lang=language(),
                                                       token=self._token, compact=True)
            except Canceled:
                sources = []
            web = "sources" if sources else "failed"
        if web == "sources":
            return web, sources, []
        try:
            reference = store.search_knowledge(text, limit=2, origins=("reference", "web"))
        except Exception:  # noqa: BLE001 - no reference: say it can't be verified
            reference = []
        return ("reference", [], reference) if reference else (web, [], [])

    def _not_ready(self, prov: Provider) -> str:
        """The local model can't answer at all: say why."""
        self.last_turn["error"] = "setup"
        from . import brain
        if brain.needed():
            return brain.missing_text()
        if getattr(prov, "list_models", lambda: [])():
            from . import resources
            need = prov._model_gb() if hasattr(prov, "_model_gb") else 0.0
            return resources.memory_reason(need)
        return NOT_CONFIGURED

    # A small model sometimes writes a function call as text instead of
    # answering: {"type":"function","name":...}. Showing it helps nobody, and
    # saving it in the history is worse: the model reads it back and keeps
    # imitating it in later replies (actually observed).
    @staticmethod
    def _is_raw_tool_call(text: str) -> bool:
        t = text.lstrip()[:120].replace(" ", "")
        return t.startswith("{") and ('"function"' in t or t.startswith('{"name":'))

    # «I opened Firefox» said by the model when no action ran is a lie: the
    # model doesn't touch the computer. The reply is kept, but we say clearly
    # that nothing happened. The "I did it" phrases are in Italian and English
    # (the model answers in the user's language): language data in
    # assistant.json (see i18n_data.py).
    _PROMISE = re.compile(load("assistant")["promise"])
    # a negation just before the phrase: the sentence says nothing was done
    _NEGATION_BEFORE = re.compile(load("assistant")["negation_before"])

    @classmethod
    def _honest(cls, final: str, executed: bool) -> str:
        if executed or not final:
            return final
        # «I didn't open anything» is honest: only affirmative sentences count
        promises = [m for m in cls._PROMISE.finditer(final)
                    if not cls._NEGATION_BEFORE.search(final[max(0, m.start() - 8):m.start()])]
        if not promises:
            return final
        return (final + "\n\n" + tr("(Note: I didn't perform any action on the computer. "
                                      "If you want me to, ask for it as a command, for example "
                                      "“open Firefox”.)"))

    def _close_turn(self, text: str, final: str, start: int) -> str:
        final = self._honest(final, False)
        if self._is_raw_tool_call(final):
            # the whole turn stays out of the history: it got no answer
            del self.history[start:]
            return tr("I couldn't understand the request. Try saying it another "
                      "way, or with a command: “open the terminal”, "
                      "“how much RAM am I using”.")
        self.history.append(Message("assistant", final))
        self._last_was_reply = True
        self._close_history()
        self.memory.save_turn(text, final)
        return final

    # --- internals ---
    def _close_history(self) -> None:
        """The conversation kept in memory stays bounded."""
        limit = MAX_TURNS * 2
        if len(self.history) > limit:
            self.history = self.history[-limit:]
            while self.history and self.history[0].role != "user":
                self.history.pop(0)

    def _error_reply(self, e: ProviderError) -> Reply:
        return Reply(text=str(e), error=getattr(e, "kind", "error") or "error")

    def _stream_turn(self, on_text: Callable[[str], None]) -> Reply:
        """A streaming round. Errors become a readable reply, as in `_turn`;
        if streaming breaks off halfway, keep what has already arrived and
        say the rest is missing. No hidden second request."""
        shown = context.LeadNoteFilter(on_text)    # no "[Today: …]" on screen while it streams
        try:
            return self._stream_round(shown)
        finally:
            shown.flush()

    def _stream_round(self, chunk) -> Reply:
        received: list[str] = []

        def keep(c: str) -> None:
            received.append(c)
            chunk(c)

        try:
            return self.provider.stream(self._window(), keep)
        except InsufficientMemoryError as e:
            return Reply(text=str(e), error="memory")
        except Canceled:
            return Reply(text="".join(received), error="canceled")
        except ProviderError as e:
            if received:
                return Reply(text="".join(received) + "\n\n" +
                             tr("(The reply was cut off: {reason})").format(reason=e))
            return self._error_reply(e)
        except Exception as e:  # noqa: BLE001 - a bug must not freeze the turn
            if received:
                return Reply(text="".join(received) + "\n\n" + tr("(The reply was cut off.)"))
            return Reply(text=tr("Unexpected error: {error}").format(error=e), error="error")

    def _turn(self) -> Reply:
        try:
            return self.provider.chat(self._window())
        except InsufficientMemoryError as e:
            # Typical on the live system: little memory and no swap on disk.
            # Say so plainly, instead of making the computer crawl.
            return Reply(text=str(e), error="memory")
        except Canceled:
            return Reply(error="canceled")
        except ProviderError as e:
            return self._error_reply(e)
        except Exception:  # noqa: BLE001
            if not self.provider.available():
                return Reply(text=NOT_CONFIGURED, error="setup")
            return Reply(text=tr("The local model isn't responding. Check it in Settings › AI."),
                         error="network")
