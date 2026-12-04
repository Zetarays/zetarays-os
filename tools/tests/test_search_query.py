#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/search/query.py: the filter tokens of the search
(type: kind: after: before: size:), the find/plocate arguments made from
them and the Pango markup of highlighted matches. Pure logic, no GTK.

    python3 tools/tests/test_search_query.py
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from search import query as Q  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


NOW = time.mktime((2026, 12, 2, 15, 30, 0, 0, 0, -1))
EN = {}                                   # English words only
# another language: the shipped language data (words are data, not code)
with open(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "share",
                       "zeta", "i18n-data", "search-filters.json"), encoding="utf-8") as f:
    IT = json.load(f)
KIND_WORD = IT["prefixes"]["kind"][0]
AFTER_WORD = IT["prefixes"]["after"][0]
IMAGES_WORD = IT["kinds"]["image"][1]
FOLDER_WORD = IT["kinds"]["folder"][0]
TODAY_WORD = IT["dates"]["today"][0]


def p(text, lang=EN):
    return Q.parse_query(text, now=NOW, language=lang)


# ---- plain text
q = p("invoice march")
check("plain text", q.text == "invoice march" and not q.has_filters(), q)
check("empty", p("").text == "" and not p("").has_filters())

# ---- types
q = p("report type:pdf")
check("type:pdf ext", q.exts == {"pdf"} and q.text == "report", q)
check("type:.PDF", p("type:.PDF").exts == {"pdf"})
q = p("kind:image holiday")
check("kind:image", q.kinds == {"image"} and q.text == "holiday", q)
check("kind plural", p("kind:videos").kinds == {"video"})
check("kind music", p("kind:music").kinds == {"audio"})
check("kind archive", p("type:archives").kinds == {"archive"})
check("kind folder", p("kind:folder").wants_folders())
check("kind document has pdf and docx", {"pdf", "docx", "odt"} <= p("kind:document").all_exts())
check("two kinds", p("kind:image kind:video").kinds == {"image", "video"})
check("unknown kind stays text", p("kind:???").text == "kind:???" and not p("kind:???").has_filters())
check("prefix without value stays text", p("type:").text == "type:")
check("other colon words stay text", p("http://example").text == "http://example")

# ---- dates
q = p("after:2026-01")
check("after month", q.after == Q.day_start(2026, 1, 1), q.after)
q = p("after:2026-01-15 before:2026-03")
check("after day", q.after == Q.day_start(2026, 1, 15))
check("before month", q.before == Q.day_start(2026, 3, 1))
check("after year", p("after:2025").after == Q.day_start(2025, 1, 1))
check("after slashes", p("after:2026/02/03").after == Q.day_start(2026, 2, 3))
check("invalid date stays text", p("after:2026-13").text == "after:2026-13" and p("after:2026-13").after is None)
check("bad day stays text", p("before:2026-02-30").before is None)
check("after 7d", p("after:7d").after == Q.day_start(2026, 11, 25))
check("after 2w", p("after:2w").after == Q.day_start(2026, 11, 18))
check("after today", p("after:today").after == Q.day_start(2026, 12, 2))
check("after yesterday", p("after:yesterday").after == Q.day_start(2026, 12, 1))
check("two after: the later wins", p("after:2025 after:2026-06").after == Q.day_start(2026, 6, 1))
check("two before: the earlier wins", p("before:2026 before:2025-06").before == Q.day_start(2025, 6, 1))

# ---- sizes
M = 1024 * 1024
check("size >10M", p("size:>10M").min_size == 10 * M + 1 and p("size:>10M").max_size is None)
check("size <1G", p("size:<1G").max_size == 1024 * M - 1 and p("size:<1G").min_size is None)
check("size >=500K", p("size:>=500K").min_size == 500 * 1024)
check("size <=2MB", p("size:<=2MB").max_size == 2 * M)
check("size bare = at least", p("size:2M").min_size == 2 * M and p("size:2M").max_size is None)
check("size =1K exact", (p("size:=1K").min_size, p("size:=1K").max_size) == (1024, 1024))
check("size decimal", p("size:>1.5M").min_size == int(1.5 * M) + 1)
check("size decimal comma", p("size:>1,5M").min_size == int(1.5 * M) + 1)
check("size GiB suffix", p("size:<1GiB").max_size == 1024 * M - 1)
check("size range", (p("size:>1M size:<5M").min_size, p("size:>1M size:<5M").max_size)
      == (M + 1, 5 * M - 1))
check("size garbage stays text", p("size:big").text == "size:big")

# ---- other languages
q = p("%s:%s %s:%s sea" % (KIND_WORD, IMAGES_WORD, AFTER_WORD, TODAY_WORD), IT)
check("other language words", q.kinds == {"image"} and q.after == Q.day_start(2026, 12, 2) and q.text == "sea", q)
check("english still works with language data", p("kind:image", IT).kinds == {"image"})
check("other language folder", p("%s:%s" % (KIND_WORD, FOLDER_WORD), IT).wants_folders())
check("shipped language data loads", isinstance(Q._language_data(), dict))

# ---- merging chips
chips = Q.Query(kinds=frozenset({"video"}), after=Q.day_start(2026, 11, 1), min_size=M)
q = p("cat kind:image after:2026-11-15 size:>2M").merged(chips)
check("merge kinds", q.kinds == {"image", "video"})
check("merge after: later", q.after == Q.day_start(2026, 11, 15))
check("merge size: larger min", q.min_size == 2 * M + 1)
check("merge keeps text", q.text == "cat")

# ---- matching
q = p("kind:image after:2026-01 size:>1M")
ok_time = Q.day_start(2026, 5, 1)
check("match ok", Q.matches(q, "/h/a.JPG", False, ok_time, 2 * M))
check("match wrong type", not Q.matches(q, "/h/a.pdf", False, ok_time, 2 * M))
check("match too old", not Q.matches(q, "/h/a.png", False, Q.day_start(2025, 5, 1), 2 * M))
check("match too small", not Q.matches(q, "/h/a.png", False, ok_time, 1000))
check("match folder refused for image", not Q.matches(q, "/h/pics", True, ok_time, 0))
check("folder kind", Q.matches(p("kind:folder"), "/h/pics", True, ok_time, 0))
check("folder kind refuses files", not Q.matches(p("kind:folder"), "/h/a.txt", False, ok_time, 0))
check("size filter refuses folders", not Q.matches(p("size:>1K"), "/h/d", True, ok_time, None))
check("before exclusive", not Q.matches(p("before:2026-05"), "/h/a", False, Q.day_start(2026, 5, 1), 1))
check("no filters match all", Q.matches(p("x"), "/h/a", True, None, None))
check("extension", Q.extension("/a/b.tar.GZ") == "gz" and Q.extension("/a/.bashrc") == ""
      and Q.extension("/a/b") == "" and Q.extension("/a.d/b") == "")
check("kind_of", Q.kind_of("x.mkv") == "video" and Q.kind_of("x.flac") == "audio"
      and Q.kind_of("x.7z") == "archive" and Q.kind_of("d", True) == "folder" and Q.kind_of("x.zzz") == "")

# ---- find predicates
args = Q.find_filters(p("kind:folder type:pdf after:2026-01 before:2026-02 size:>10 size:<100"))
check("find type", args[:8] == ["(", "-type", "d", "-o", "-type", "f", "(", "-iname"], args)
check("find ext", "*.pdf" in args)
check("find after", args[args.index("-newermt") + 1] == "@%d" % int(Q.day_start(2026, 1, 1)))
check("find before negated", args[args.index("!") + 2] == "@%d" % int(Q.day_start(2026, 2, 1)))
sizes = [args[i + 1] for i, a in enumerate(args) if a == "-size"]
check("find sizes", sizes == ["+10c", "-100c"], sizes)        # >10 = 11.. ; <100 = ..99
check("find nothing without filters", Q.find_filters(p("abc")) == [])
check("find parens balanced", args.count("(") == args.count(")"))

# ---- plocate regex
rx = Q.plocate_regex(p("a.b type:pdf"), "/home/u")
check("plocate regex", rx == r"^/home/u/(.*/)?[^/]*a\.b[^/]*\.(pdf)$", rx)
check("plocate regex none without types", Q.plocate_regex(p("abc"), "/home/u") is None)
check("plocate regex several", Q.plocate_regex(p("type:png type:jpg"), "/x").endswith(r"\.(jpg|png)$"))

# ---- markup
O, C = Q.MARK_OPEN, Q.MARK_CLOSE
check("highlight", Q.highlight_markup("the %sinvoice%s of <May> & co" % (O, C))
      == "the <b>invoice</b> of &lt;May&gt; &amp; co")
check("highlight unclosed", Q.highlight_markup("%sabc" % O) == "<b>abc</b>")
check("highlight stray close", Q.highlight_markup("a%sb" % C) == "ab")
check("highlight newline", Q.highlight_markup("a\nb") == "a b")
check("strip marks", Q.strip_marks("x%sy%sz" % (O, C)) == "xyz")
check("name markup", Q.name_markup("Report <final>.pdf", ["rep", "final"])
      == "<b>Rep</b>ort &lt;<b>final</b>&gt;.pdf", Q.name_markup("Report <final>.pdf", ["rep", "final"]))
check("name markup overlapping", Q.name_markup("aaaa", ["aa", "aaa"]) == "<b>aaaa</b>")
check("name markup no match", Q.name_markup("a&b", ["z"]) == "a&amp;b")
check("name markup quotes", Q.name_markup("it's", []) == "it&#39;s")

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
