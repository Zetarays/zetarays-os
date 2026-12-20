#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ANS (20 Dec): answer-quality bugs VM-F saw on the 6.0 images.

1. Reply language: an English question after an Italian exchange was
   answered in Italian. «holidays in Germany in 2027» has no hint word, so no
   reply language was set and the history won. The shape of the words now
   decides when it is clear (websearch.reply_language), and after a change
   of language the rule says so (context.SWITCHED).
2. Words of the rules in the answer ("This is school-book knowledge,
   confirmed by the source."): the rules no longer use that label and a copy
   is removed (context.strip_instruction_echo); the note copied at the start
   is no longer shown while the answer streams (context.LeadNoteFilter).
3. «Explain in two sentences why the sky is blue»: unrelated encyclopedia
   articles ("Copula (linguistics)", "Nebra sky disc") made the model say
   "the sources found do not say". They are dropped; the model explains from
   what it knows, with the "not verified online" note.
4. German holidays asked in Italian kept "Labor Day" and "Whit Monday":
   holidays.common_name gives ZETA's own names for those.
5. Music opened on YouTube Music: the network chip said «On your computer,
   no internet». agent.execute now tells the chip the service's site.

No network, no model: a fake provider and a fake python3-holidays. Italian
texts are in data/ans_cases.json.

    python3 tools/tests/test_ans_fixes.py
"""
import json
import os
import sys
import tempfile
import types
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
HOME = tempfile.mkdtemp(prefix="zeta-ans-test-")
os.environ["HOME"] = HOME                      # nothing of the user's is read or written
for var, sub in (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"),
                 ("XDG_CACHE_HOME", ".cache"), ("XDG_STATE_HOME", ".local/state")):
    os.environ[var] = os.path.join(HOME, sub)
os.environ["XDG_RUNTIME_DIR"] = os.path.join(HOME, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from intelligence import context, store, websearch  # noqa: E402
from intelligence import assistant as AS  # noqa: E402
from intelligence.providers.base import Message, ProviderConfig, Reply  # noqa: E402

with open(os.path.join(HERE, "data", "ans_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


class FakeProvider:
    """Answers with the pieces given, streamed; keeps what it was sent."""

    def __init__(self, pieces=("Fine.",)):
        self.config = ProviderConfig(name="ollama", label="x", model="granite4.2:3b", max_tokens=220,
                                     context=4096)
        self.cancel_token, self.sent, self.pieces = None, [], list(pieces)

    def available(self):
        return True

    def stream(self, messages, on_text):
        self.sent.append([Message(m.role, m.content) for m in messages])
        for p in self.pieces:
            on_text(p)
        return Reply(text="".join(self.pieces))

    def chat(self, messages):
        return self.stream(messages, lambda _c: None)


store.save_turn = lambda *a, **k: None
store.remember_sources = lambda *a, **k: None


def make(pieces=("Fine.",), web=("", [], [])):
    prov = FakeProvider(pieces)
    zeta = AS.Assistant(prov)
    zeta.history = []
    zeta.memory.recall = lambda _t: []
    zeta.memory.learn = lambda *_a: False
    zeta._web_context = lambda *_a: web
    return zeta, prov


def last_note(prov):
    return prov.sent[-1][-1].content.rsplit("\n\n[", 1)[-1]


# ============================================== 1. the reply language
IT = CASES["italian"]
check("an English question with no hint word is English",
      websearch.reply_language("holidays in Germany in 2027") == "en")
check("an Italian question with no hint word is Italian",
      websearch.reply_language(IT["holidays_short"]) == "it")
for short in ("ok", "42", "Canberra", "John Smith", "Mario Draghi", ""):
    check("no language from %r" % short, websearch.reply_language(short) == "")
check("clear questions keep clear_language",
      websearch.reply_language("Who wrote the novel 1984?") == "en"
      and websearch.reply_language(IT["question"]) == "it")
check("question_language: no hint word, the words' shape before the default",
      websearch.question_language("holidays in Germany in 2027", "it") == "en")
check("question_language: a name alone keeps the default",
      websearch.question_language("Canberra", "it") == "it")

zeta, prov = make()
zeta.history = [Message("user", context.with_note(IT["holidays_question"], "Today: x.\nReply in Italian.")),
                Message("assistant", IT["holidays_answer"])]
zeta.ask("holidays in Germany in 2027")
note = last_note(prov)
check("English after an Italian exchange: the note asks for English and names the change",
      note.rstrip("]").endswith(context.SWITCHED % ("English", "Italian")), note)
zeta.ask("ok")
note = last_note(prov)
check("«ok» after it: no reply language (the conversation's goes on)", "Reply in" not in note, note)
zeta, prov = make()
zeta.history = [Message("user", context.with_note(IT["question"], "Today: x.\nReply in Italian.")),
                Message("assistant", IT["holidays_answer"])]
zeta.ask(IT["question"])
check("the same language as before: the plain rule",
      last_note(prov).rstrip("]").endswith("\nReply in Italian."), last_note(prov))
check("turn_note without an earlier language: unchanged",
      context.turn_note(reply_language="en").endswith("\nReply in English."))
check("ZETA's own texts follow the question too (English system: none for English)",
      AS.Assistant._reply_language("holidays in Germany in 2027") is None
      and AS.Assistant._reply_language(IT["holidays_short"]) == "it")

# ============================================== 2. words of the rules, the streamed note
leak = ("[1] The novel 1984 was written by George Orwell, as stated in the Open Library source. "
        "This is school-book knowledge, confirmed by the source.\n\nSo: George Orwell wrote the novel 1984.")
clean = context.strip_instruction_echo(leak)
check("the copied label sentence is removed", "school" not in clean.lower() and "George Orwell" in clean
      and clean.startswith("[1] The novel 1984"), clean)
check("the label as a clause is removed",
      context.strip_instruction_echo("Canberra is the capital of Australia, this is school-book knowledge.")
      == "Canberra is the capital of Australia.")
check("an answer that is only the label is not emptied",
      context.strip_instruction_echo("This is school-book knowledge.") == "This is school-book knowledge.")
check("a text without the label is unchanged",
      context.strip_instruction_echo("Schools teach that 2 + 2 = 4.") == "Schools teach that 2 + 2 = 4.")
for said, kept in CASES["rule_echo"]:
    got = context.strip_instruction_echo(said)
    check("rule talk dropped, the answer kept: %r" % said[:40], got == (said if kept is None else kept), got)
check("the rules no longer contain the label",
      not any("school" in v.lower() for v in context._WEB.values()), context._WEB)
zeta, prov = make(pieces=("[1] George Orwell wrote it.", " This is school-book knowledge, confirmed by the source."),
                  web=("fact_sources", [], []))
answer = zeta.ask("Who wrote the novel 1984?")
check("the answer kept in the conversation has no label", "school" not in answer.lower()
      and "school" not in zeta.history[-1].content.lower(), answer)

shown = []
zeta, prov = make(pieces=("[To", "day: Sunday 20 December 2026.]", "  \n", IT["leap"][:3], IT["leap"][3:]))
answer = zeta.ask(IT["leap_question"], on_text=shown.append)
check("streamed: the note copied at the start never reaches the screen",
      "".join(shown) == IT["leap"], "".join(shown))
check("streamed: the final answer has no note", answer.startswith(IT["leap"]), answer)
shown = []
zeta, prov = make(pieces=("[1", "]", " Canberra."))
zeta.ask("capital of Australia?", on_text=shown.append)
check("streamed: a citation marker at the start is shown", "".join(shown) == "[1] Canberra.", shown)
shown = []
zeta, prov = make(pieces=("[Today: Monday 1 June 2026.]",))
zeta.ask("hello?", on_text=shown.append)
check("streamed: a reply that is only the note shows nothing", "".join(shown) == "", shown)
shown = []
zeta, prov = make(pieces=("[draft", " notes] are here",))
zeta.ask("hello?", on_text=shown.append)
check("streamed: other brackets at the start are shown whole", "".join(shown) == "[draft notes] are here", shown)

# ============================================== 3. explanations and unrelated articles
Source = websearch.Source
copula = Source("Copula (linguistics)", "https://en.wikipedia.org/wiki/Copula_(linguistics)",
                "In linguistics, a copula is a word that links the subject of a sentence to a subject "
                "complement, such as the word is in the sentence \"The sky is blue\".", "2026-12-20",
                site="en.wikipedia.org")
nebra = Source("Nebra sky disc", "https://en.wikipedia.org/wiki/Nebra_sky_disc",
               "The Nebra sky disc is a bronze disc of around 30 cm, found in Germany.", "2026-12-20",
               site="en.wikipedia.org")
sky = Source("Sky", "https://en.wikipedia.org/wiki/Sky",
             "The sky appears blue in daytime because air scatters blue sunlight more than red.",
             "2026-12-20", site="en.wikipedia.org")
QUESTION = "Explain in two sentences why the sky is blue."
from intelligence import sources as FACTS  # noqa: E402
real_context, real_online = FACTS.context, FACTS.online
FACTS.online = lambda _s: True


def web_for(text, found):
    FACTS.context = lambda _a, _t, _s: found
    zeta = AS.Assistant(FakeProvider())
    return zeta._web_context(text, {}, None)


got = web_for(QUESTION, ("sources", [copula, nebra], []))
check("unrelated articles for an explanation are dropped", got == ("explain_failed", [], []), got)
got = web_for(QUESTION, ("sources", [copula, sky], []))
check("a related article stays, read like a fact's (may add what is certain)",
      got[0] == "fact_sources" and got[1] == [sky], got)
FACTS.online = lambda _s: False
got = web_for(QUESTION, ("sources", [copula], []))
check("offline: the web-search-off note", got == ("explain_off", [], []), got)
FACTS.online = lambda _s: True
page = Source("A page", "https://example.org/x", "Text the user asked to read.", "2026-12-20", site="example.org")
got = web_for("why does it say that?", ("sources", [page], []))
check("a page the user asked to read is never dropped", got == ("sources", [page], []), got)
got = web_for("who directed Vertigo?", ("sources", [nebra], []))
check("a fact (not an explanation) is read as before", got[0] == "fact_sources" and got[1] == [nebra], got)
check("Italian explanation: key words without the request words",
      websearch.key_stems(IT["sky_question"]) == set(CASES["italian_sky_stems"]),
      websearch.key_stems(IT["sky_question"]))

zeta, prov = make(web=("explain_failed", [], []))
answer = zeta.ask(QUESTION)
note = last_note(prov)
check("the model is told to explain from its knowledge, no sources named",
      context._WEB["explain"] in note and "Sources" not in note and "source" not in context._WEB["explain"], note)
check("the answer carries the usual 'not verified online' note and no sources",
      "Not verified online" in answer and zeta.last_turn["sources"] == [], answer)
FACTS.context, FACTS.online = real_context, real_online

# ============================================== 4. holiday names
from intelligence.sources import holidays as H  # noqa: E402
LISTS = {tuple(k.split()): v for k, v in CASES["holiday_lists"].items()}


def country_holidays(code, years=None, language=None, **_k):
    if (code, language) not in LISTS:
        raise NotImplementedError(code)
    return {date(years, int(md[:2]), int(md[3:])): n for md, n in LISTS[(code, language)].items()}


sys.modules["holidays"] = types.SimpleNamespace(
    country_holidays=country_holidays, list_localized_countries=lambda: CASES["holiday_localized"],
    IT=types.SimpleNamespace(default_language="it"), DE=types.SimpleNamespace(default_language="de"))
CATALOG = CASES["holiday_catalog"]
real_trc = H.trc
H.trc = lambda ctx, text: CATALOG.get(text, text) if ctx == "public holiday" else text
H.translations.cache_clear()
de = dict(H.holidays_of("DE", 2027, "it"))
check("Germany in Italian: a name the package pairs comes from it",
      de[date(2027, 1, 1)] == CASES["holiday_lists"]["IT it"]["01-01"], de)
check("Germany in Italian: Labor Day and Whit Monday from ZETA's names",
      de[date(2027, 5, 1)] == CATALOG["Labor Day"] and de[date(2027, 5, 17)] == CATALOG["Whit Monday"], de)
check("Germany in Italian: German Unity Day from ZETA's names",
      de[date(2027, 10, 3)] == CATALOG["German Unity Day"], de)
check("Germany in Italian: no English name left", not any(n in CASES["holiday_lists"]["DE en_US"].values()
                                                          for n in de.values()), de)
en = dict(H.holidays_of("DE", 2027, "en"))
check("Germany in English stays English", en[date(2027, 5, 17)] == "Whit Monday", en)
H.trc = real_trc
check("without a catalog the English name stays", H.common_name("Whit Monday") == "Whit Monday")
check("an unknown name stays", H.common_name("Some Local Day") == "Some Local Day")
del sys.modules["holidays"]
H.translations.cache_clear()
src = open(os.path.join(CHROOT, "usr", "lib", "zeta", "intelligence", "sources", "holidays.py"), encoding="utf-8").read()
for name in CATALOG:
    check("catalog name marked for translation: %s" % name, 'trc("public holiday", "%s")' % name in src)

# ============================================== 5. music: the network chip
from intelligence.agent import agent as AG  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
told = []
websearch.set_network_listener(told.append)
real_execute = AG._execute
AG._execute = lambda *a, **k: C.Outcome(True, "I'm playing lofi on YouTube Music.",
                                        {"service": "youtube_music", "query": "lofi", "result": "playing"})
AG.execute("play_music", {"query": "lofi"}, origin="undo")
check("YouTube Music opened: the chip is told the site, then that it ended",
      told == ["music.youtube.com", None], told)
del told[:]
AG._execute = lambda *a, **k: C.Outcome(True, "Volume 40%.", {})
AG.execute("set_volume", {"level": 40}, origin="undo")
check("any other action: the chip is not told", told == [], told)
check("Spotify: its site", AG.streaming_site({"service": "spotify"}) == "open.spotify.com")
check("unknown service: nothing", AG.streaming_site({"service": "nope"}) == "")
AG._execute = real_execute
websearch.set_network_listener(None)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
