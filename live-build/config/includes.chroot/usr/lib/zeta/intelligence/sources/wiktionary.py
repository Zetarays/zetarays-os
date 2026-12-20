# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: what a word means, and its synonyms (6.0).

«What does ephemeral mean?», «synonyms of happy»: the entry of the word in
Wiktionary (it.wiktionary.org for a question in Italian, en.wiktionary.org
for one in English; text under CC BY-SA 4.0), read with the MediaWiki
action API (the wikitext of the page: no HTML, no scripts). The section of
the question's language is used, else the first language on the page; its
top-level senses and its synonyms are turned into plain text here and go to
the model as a Source with the page's address.

What is sent: the word, and nothing else. One request (two when the word as
written is not found but its lowercase form may be), through
websearch._wiki_json: the Wikimedia rules, 5 seconds, 1 MB.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

from i18n import tr
from i18n_data import load

from ..websearch import Source
from . import keyless

MAX_BYTES = 1024 * 1024
SENSES = 4
SYNONYMS = 12
_W = load("lookup")["wiktionary"]
_LANGS = ("it", "en")


def _site(lang: str) -> str:
    return "%s.wiktionary.org" % (lang if lang in _LANGS else "en")


# ---------------------------------------------------------- the wikitext
_TEMPLATE = re.compile(r"\{\{([^{}]*)\}\}")
_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")
_LABELS = {"lb", "lbl", "label", "term", "glossa", "gloss", "gl", "q", "qual", "qualifier", "i", "qf", "sense", "s"}
_WORDS = {"l", "m", "link", "ll", "l-self", "w", "taxlink", "vern", "non-gloss definition", "non-gloss", "ng", "n-g"}
_SKIP_PARAM = re.compile(r"^(?:_|and|or|[a-z]{2,3}(?:-[a-z]+)?)$")
# pictures and categories: their names in each Wiktionary (lookup.json)
_MEDIA = re.compile(r"\[\[(?:%s):[^\]]*\]\]" % "|".join(_W["media_namespaces"]), re.IGNORECASE)


def _template(body: str) -> str:
    """The text a known template shows; "" for the others (quotes,
    references, examples, formatting)."""
    parts = [p.strip() for p in body.split("|")]
    name, params = parts[0], [p for p in parts[1:] if "=" not in p]
    low = name.lower()
    if name in _W["it_labels"]:
        return "(%s)" % _W["it_labels"][name]
    if low in _LABELS:
        shown = [p for p in params if p and not _SKIP_PARAM.match(p)]
        return "(%s)" % ", ".join(shown) if shown else ""
    if low in _WORDS:
        if low == "w":
            return params[-1] if params else ""
        words = [p for p in params if p]
        if low in ("l", "m", "link", "ll", "l-self") and len(words) >= 2:
            return words[2] if len(words) >= 3 else words[1]
        return words[-1] if words else ""
    return ""


def plain(text: str) -> str:
    """Wikitext to one line of plain text."""
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", "", text or "", flags=re.S)
    for _ in range(4):                              # nested templates, the inner ones first
        text, n = _TEMPLATE.subn(lambda m: _template(m.group(1)), text)
        if not n:
            break
    text = _MEDIA.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"'{2,}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"\(\s*\)", "", text)
    return " ".join(text.split()).strip(" ,;")


def section(wikitext: str, lang: str, word_lang: str) -> str:
    """The part of the page about the word in `word_lang` («== {{-it-}} ==»
    on it.wiktionary, «==Italian==» on en.wiktionary), else the first
    language on the page."""
    parts = re.split(r"(?m)^==\s*([^=].*?)\s*==\s*$", wikitext or "")
    if len(parts) < 3:
        return wikitext or ""
    heads = {parts[i].strip(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}
    wanted = _W["sections"].get(lang, {}).get(word_lang, "")
    return heads.get(wanted) or parts[2]


def senses(text: str) -> list:
    """The top-level senses («# …» lines), as plain text."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^#(?![#:*])\s*(.+)$", line)
        if m:
            sense = plain(m.group(1))
            if len(sense) > 2 and sense not in out:
                out.append(sense[:220])
        if len(out) == SENSES:
            break
    return out


def synonyms(text: str, lang: str) -> list:
    """The synonyms: {{syn|…}} lines and the synonyms section."""
    found = []
    for m in re.finditer(r"\{\{(?:syn|synonyms)\|[^|}]*\|([^}]*)\}\}", text):
        found += [w for w in m.group(1).split("|") if w and "=" not in w and ":" not in w]
    heading = _W["synonyms"].get(lang, "")
    if heading:
        pattern = (r"(?m)^\s*%s\s*$" % re.escape(heading) if heading.startswith("{{")
                   else r"(?m)^=+\s*%s\s*=+\s*$" % re.escape(heading))
        m = re.search(pattern, text)
        if m:
            block = re.split(r"(?m)^(?:=|\{\{-)", text[m.end():], maxsplit=1)[0]
            for line in block.splitlines():
                if line.lstrip().startswith("*"):
                    found += [w.strip() for w in re.split(r"[,;]", plain(line.lstrip("* ")))]
    out = []
    for w in found:
        w = re.sub(r"^\(.*?\)\s*", "", w.strip()).strip(" .")
        if w and len(w) <= 40 and w not in out:
            out.append(w)
    return out[:SYNONYMS]


# --------------------------------------------------------------- the page
def _page(word: str, lang: str, token) -> tuple[str, str]:
    """(title, wikitext) of the entry, ("", "") when there is none."""
    params = {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
              "format": "json", "formatversion": "2", "redirects": "1", "titles": word[:60]}
    url = "https://%s/w/api.php?%s" % (_site(lang), urllib.parse.urlencode(params))
    data = keyless.wikimedia(_site(lang), url, token, MAX_BYTES)
    pages = ((data.get("query") or {}).get("pages") if isinstance(data, dict) else None) or []
    page = pages[0] if pages and isinstance(pages[0], dict) else {}
    if page.get("missing") or not page.get("revisions"):
        return "", ""
    slot = ((page["revisions"][0].get("slots") or {}).get("main") or {})
    return str(page.get("title") or word), str(slot.get("content") or "")


def lookup(kind: str, word: str, lang: str, token=None, today: date | None = None) -> Source | None:
    """kind "define" or "synonyms": the entry of `word` as a Source, or None
    when the dictionary has no such word (or nothing of what was asked)."""
    lang = lang if lang in _LANGS else "en"
    title, text = _page(word, lang, token)
    if not text and word != word.lower():
        title, text = _page(word.lower(), lang, token)
    if not text:
        return None
    part = section(text, lang, lang)
    found = senses(part)
    words = synonyms(part, lang)
    if kind == "synonyms" and not words:
        return None
    if not found and not words:
        return None
    lines = []
    if found:
        lines.append(tr("Meanings of “{word}”: {senses}").format(
            word=title, senses=" ".join("%d. %s" % (i, s) for i, s in enumerate(found, 1))))
    if words:
        lines.append(tr("Synonyms: {words}.").format(words=", ".join(words)))
    if kind == "synonyms":
        lines.reverse()
    return Source(title="Wiktionary: %s" % title,
                  url="https://%s/wiki/%s" % (_site(lang), urllib.parse.quote(title.replace(" ", "_"))),
                  snippet="\n".join(lines)[:700], retrieved=(today or date.today()).isoformat(), site=_site(lang))
