# ZETA RAYS Intelligence

The AI layer of ZETA RAYS OS: ZETA, the assistant. Since 2.5 it is **local
only**: the models run on the computer (Ollama, which uses llama.cpp), there
is no online AI service, no API key and no fallback to the cloud. A closed
catalog of system actions is checked after each action runs; a local memory
keeps the conversation and what the user asks ZETA to remember; answers are
written and read aloud at the same time. Standard-library Python: **no
dependencies to install**.

Code: `/usr/lib/zeta/intelligence/` (models, memory, store, context, speech,
voice) and `/usr/lib/zeta/intelligence/agent/` (understanding, actions,
verification).

## Local only

| What | How it is enforced |
|---|---|
| One provider | `registry.CATALOG` holds only Ollama; the clients of online AI services were removed in 2.5 |
| Only this computer | `providers/ollama.py` accepts only loopback addresses (127.0.0.0/8, ::1, localhost); any other address in the settings or in `OLLAMA_HOST` is replaced with `127.0.0.1:11434` |
| No proxy | requests to the model bypass `http_proxy` (a proxy would otherwise receive the conversation) |
| Ollama's own cloud | `OLLAMA_NO_CLOUD=1` in `ollama.service` (the log says `Ollama cloud disabled: true`); `-cloud` models are refused by ZETA and by the download field |
| Listening | `OLLAMA_HOST=127.0.0.1:11434`; `zeta-diagnostics` prints who can reach port 11434 |
| Checked by | `zeta-selftest ai` (`ai_local_only`: providers, no cloud API hosts in the code, loopback rule, service settings) |

What still uses the network, only when the user wants it: the Wikipedia
lookup for current facts and, since 3.5, the ArchWiki for technical questions
about Linux (only the question, shortened; Settings › AI), and downloading
another model from `registry.ollama.ai` (Settings › AI). None of them sends a
conversation, a memory or a file. For technical questions the manual page of
the command named in the question is read first, from this computer, with no
network at all (`websearch.technical_lookup`).

## Choosing the model

`models.py` looks at the computer once and picks a profile from its RAM
(nominal: `MemTotal` rounded up to a whole GB) and its processor; the first
installed model of the profile's list is used, unless the user picked one in
Settings › AI. The profile also sets the context sent with every request
(`num_ctx`, never above what the model supports), the longest reply
(`num_predict`; Settings › AI › Maximum Reply Length overrides it) and how
long the model stays loaded.

| Profile | When | Models, best first | Context | Longest reply | Kept loaded |
|---|---|---|---|---|---|
| `low-power` | Intel N-series processor (N100, N150, N200, N97, N95), any RAM | `granite4.2:3b`, `granite4:micro-h` (2.5, if still installed), `qwen3:4b-instruct` | 2048 | 220 tokens | as the RAM below |
| `8gb` | less than 12 GB | `granite4.2:3b`, `granite4:micro-h`, `qwen3:4b-instruct` | 4096 | 220 tokens | 5 min (10 with a small model), 1 min when memory is short |
| `16gb` | 12 to 27 GB | `qwen3:4b-instruct`, `granite4.1:8b` (download), `granite4.2:3b`, `granite4:micro-h` | 8192 | 400 tokens | 10 min on 12-15 GB, 30 min from 16 GB |
| `32gb` | 28 to 55 GB | `gemma4:26b-a4b-it-qat` (recommended, download), `granite4.1:8b`, `ministral-3:14b`, `qwen3:4b-instruct`, `granite4.2:3b`, `granite4:micro-h` | 16384 | 800 tokens | 2 h |
| `64gb` | 56 GB or more | `qwen3.6:35b-a3b` (recommended, download), `gemma4:26b-a4b-it-qat`, `granite4.1:8b`, `qwen3:4b-instruct`, `granite4.2:3b`, `granite4:micro-h` | 32768 | 1200 tokens | 2 h |

The thresholds leave room for the memory the integrated graphics keep: a
32 GB computer whose graphics take 4 GB reports about 28 GB and still gets
the `32gb` profile; one whose graphics take 8 GB reports 24 GB and gets
`16gb`, because the 26B model would leave too little for the desktop. Only
`granite4.2:3b` and `qwen3:4b-instruct` are in the image; until a larger
model is downloaded, they answer on every profile, and they stay the
fallback when free memory is short. The number of processor threads no
longer decides (3.5 asked for 8 or more): the large models of 4.0 are
mixtures of experts that run 3-4 billion parameters per word, so 4 cores
are enough.

When the first model of the profile is not installed, Settings › AI shows it
as "Recommended for this computer" with a Download button: nothing is
downloaded without the user's click, and the download checks the free disk
space and whether the model fits the memory of the computer first.

**From 2.5 to 3.0.** The image ships `qwen3:4b-instruct` and
`granite4.2:3b`; `granite4:micro-h`, the small model of 2.5, is not in the
3.0 image any more. A computer that still has it keeps using it (it is in
every list, right after the model that replaces it) and Settings › AI shows
`granite4.2:3b` as "Recommended for this computer" with its Download
button. A model the user picked in 2.5 and that is not installed any more
(the settings in a kept home folder still name it) gives way to the best
installed model instead of an error at every question (`models.resolve`);
Settings › AI › In use now says so.

When the usual model cannot be loaded because free memory is short, a
smaller installed model answers that question and the answer says so
(`models.fallback`); the next question goes back to the usual model. The
fallback is always local.

Thinking models (Granite 4.2, Qwen3.5, Qwen3.6, Gemma 4, Qwen3 hybrids) are
asked not to think (`"think": false`, also by the action chooser): a
reasoning trace costs seconds before the first useful word. Since 4.0 what a
model can do is asked to Ollama (`/api/show`: `capabilities` such as
`thinking`, `tools`, `vision`, and `model_info` `<architecture>.context_length`,
`models.model_info`), once per model; the name lists of `models.py`
(`THINKING_FAMILIES`, `TOOL_FAMILIES`) are the fallback when Ollama cannot
answer. A listed thinking family is asked not to think even when its
manifest does not declare it (`granite4.2:3b` has no template layer). Settings
› AI › Installed Models shows the context, tools, reasoning and images that
Ollama reports for each model. Models that copy ZETA's note back into the answer have the copy
removed, on screen and in the voice (`context.strip_note_echo`).

### 4.0 (December 2026): tiers for 32 and 64 GB

The 4.0 request asked for four configurations (8, 16, 32 and 64 GB) and for
the best balance of intelligence, speed, memory and answer quality, not the
largest model. Research done on 2 December 2026 (model pages on
ollama.com/library and their `/tags` pages, accessed 2026-12-02; Hugging Face
model cards; third-party tests named below). Evidence labels: **measured
here** (the benchmarks below), **third party**, **vendor** (model card or
Ollama page).

| Tier | Default | Alternatives | Context / KV cache | Why |
|---|---|---|---|---|
| 8 GB and Intel N-series | `granite4.2:3b`, 2.2 GB, in the image | `qwen3:4b-instruct` | 4096 (N-series 2048) / q8_0 | measured here: 2.47 GiB loaded, 16.7 tokens/s, 0.81 s to the first word, 10/10 commands; leaves at least 5 GB to the desktop |
| 16 GB | `qwen3:4b-instruct`, 2.5 GB, in the image | `granite4.1:8b` (5.3 GB, download) | 8192 / q8_0 | measured here: 1.0 s to the first word, the best Italian; a 9B dense model writes about 7 tokens/s on a processor |
| 32 GB | `gemma4:26b-a4b-it-qat`, 16 GB, download | `granite4.1:8b`, `ministral-3:14b` (9.1 GB) | 16384 / f16 | vendor: 25.2B parameters, 3.8B active per word, MMMLU 86.3, Tau2 68.2 (Google, Gemma 4 announcement, 2 April 2026); Apache-2.0 |
| 64 GB | `qwen3.6:35b-a3b`, 24 GB (q4_K_M), download | `gemma4:26b-a4b-it-qat` | 32768 / f16 | vendor: 35B parameters, 3B active, TAU3 67.2, MMLU-Pro 85.2 (Qwen, April 2026); the best tool-use scores among open models that fit; Apache-2.0 |

- **Why the small tiers do not change.** Measured here (October 2026, method
  below): Qwen3.5 4B reads the prompt at 61 tokens/s against 338-414 for the
  models in use, so its first word comes after 5.8 s instead of about 1 s.
  ZETA sends a system prompt and the action catalog with every request, so on
  a processor that outweighs Qwen3.5's better scores (vendor: BFCL-V4 50.3 on
  the Qwen3.5-4B model card, 2 March 2026; Qwen3 4B Instruct scores 35.7 on
  the Berkeley leaderboard updated 2026-04-12). The plan for 4.0 is to measure Qwen3.5 again on a newer Ollama
  before deciding otherwise.
- **The KV cache.** A third-party test (localbench.substack.com, 24 April
  2026) measured a KL divergence of 0.377 for a q8_0 KV cache on
  Gemma-4-26B-A4B against 0.024-0.039 on Qwen3.6: Gemma 4 needs f16. Ollama
  has one cache type for every model, so the service uses f16 from 32 GB and
  below that as soon as a Gemma model is installed (see "The Ollama
  service").
- **Quantization.** Third party (edmcman.github.io autobench, May-June 2026,
  Qwen3.5-2B): KL divergence against BF16 is 0.0012 at Q8_0, 0.0082 at
  Q5_K_M, 0.0230 at Q4_K_M; perplexity 13.38 at BF16 and 13.79 at Q4_K_M.
  Q4_K_M stays the right size for 8 and 16 GB; the large mixtures of experts
  lose less at Q4.
- **Not chosen.** `gpt-oss:20b`: weak Italian (third party: Evalita-LLM CPS
  34.9 / 37.2, huggingface.co/datasets/evalitahf/evalita_llm_results,
  2025-12-07). LFM models: a license with a revenue clause, and they leaked
  their reasoning and chose 6/10 commands here. Dense 27-31B models
  (`granite4.1:30b`, `qwen3.6:27b`, `gemma4:31b`): too slow on a processor.
- **Runtime.** Ollama stays (it runs llama.cpp's `llama-server` on Linux since
  0.30.0, May 2026); llama.cpp alone would not be faster on a processor and
  is not packaged in Debian 13.
- **Provisional.** No third-party Italian or tool-call scores exist for the
  2026 small models, and the 32 and 64 GB defaults have not been measured
  here yet: their memory figures in `models.LOADED_GB` (18.5 and 26.5 GB) are
  estimates (file, f16 cache at the tier's context, buffers). The benchmark
  below must be repeated on them, on amd64 and arm64, before they are
  trusted. Every tag is a single GGUF used on both architectures.

### 3.5 (November 2026): the models stay

The 3.5 request asked to audit the latest Ollama models, Inkling 2 Mini
included, for 8 GB and 16 GB computers. Result: no change.

- **Inkling 2 Mini** (Thinking Machines) is in the Ollama library
  (`inkling-2-mini:26b-a5b`, also an `iq4_NL` build), but it is a 26B
  mixture-of-experts model of about 18-20 GB: it does not fit a 16 GB
  computer at all, let alone next to the desktop.
- **Qwen3.5 4B** (3.4 GB, tools and vision) was measured in October with the
  method below: 10/10 commands but 5.8 s to the first word (61 tokens/s
  reading the prompt) against 1.0 s for Qwen3 4B Instruct, and 4.1 GiB
  loaded against 3.2. Qwen3.5 2B: 9/10 commands, 2.2 s.
- **Gemma 4 E2B / E4B**: 5.0 / 6.8 GiB loaded for 10/10 and 9/10 commands;
  more memory than the models in use for no better result.
- Independent tests of Granite 4.2 3B with *native* tool calling in agent
  harnesses report unreliable calls. ZETA does not depend on that: its
  action chooser asks the model for JSON constrained to the action names and
  checks every action before and after running it (`agent/`), which is
  where the 10/10 above comes from.

So `qwen3:4b-instruct` stays first from 12 GB and `granite4.2:3b` first below
12 GB and on Intel N-series processors, one model loaded at a time, unloaded
when memory runs short (`resources.py`), the choice updatable from Settings ›
AI without reinstalling.

### November 2026: Granite 4.2 3B replaces Granite 4.0 Micro

Same method as in October (below), with Ollama 0.40.16, on the two models of
2.5 and the new candidates (raw answers: `.cache/v25/bench/nov/res-*.json`):

| Model | Memory loaded | Writing (tokens/s) | Reading (tokens/s) | First word, median | Commands | Checks | Note leaks |
|---|---|---|---|---|---|---|---|
| lfm3:1.7b (think off) | 1.457GiB | 35.0 | 168 | 2.10 s | 6/10 | 5/5 | 0 |
| granite4.2:3b (think off) | 2.468GiB | 16.7 | 414 | 0.81 s | 10/10 | 4/5 | 0 |
| granite4:micro-h | 2.291GiB | 16.6 | 397 | 0.94 s | 9/10 | 5/5 | 0 |
| qwen3:4b-instruct | 3.149GiB | 15.1 | 338 | 1.01 s | 10/10 | 4/5 | 0 |
| granite4.2:8b (think off) | 5.641GiB | 7.8 | 189 | 1.81 s | 9/10 | 3/5 | 0 |
| granite4.1:8b | 5.641GiB | 6.9 | 197 | 1.66 s | 10/10 | 4/5 | 0 |

`granite4.2:3b` (IBM, Apache-2.0) chooses all 10 commands (Granite 4.0
Micro: 9), reads the prompt faster and gives the first word sooner, for
0.18 GiB more memory; its Italian is good. It missed one check: in the
apple arithmetic it wrote a wrong number first and then started correcting
itself. It thinks by default, so ZETA always sends `"think": false`. It is
the first model of the low-power and 8 GB profiles; Qwen3 4B Instruct stays
first from 12 GB (the best Italian), Granite 4.1 8B stays the optional large
model (Granite 4.2 8B scored lower). LFM3 1.7B writes twice as fast but
chose 6/10 commands and has the LFM license (see below). In the image the
model file is 2.24 GB instead of 1.94 GB (+0.30 GB): the two models
together are about 4.7 GB.

### How the models were compared (October 2026)

In 2.5 the image shipped `qwen3:4b-instruct` (Qwen3 4B Instruct 2507, Qwen
team, Apache-2.0) and `granite4:micro-h` (Granite 4.0 Micro, hybrid
Mamba-2, IBM, Apache-2.0, Italian officially supported), about 4.4 GB
together. Each was the other's smaller or larger alternative.

Method: Ollama 0.40.10 in a Debian 13 container limited to 4 processor cores
and 16 GB (Apple silicon host, arm64), q8_0 KV cache, context 4096,
temperature 0.3, at most 220 tokens per answer; the same ZETA system prompt
and per-question note as the real assistant; 13 conversation prompts
(Italian and English: explanation, e-mail, poem, two arithmetic problems,
two coding questions, summary, conversation memory, a current fact with and
without a source) and the 10 command prompts of ZETA's action chooser
(JSON constrained to the action names). "Checks" are objective: the two
arithmetic answers, the remembered name, using the given source, not naming
an office holder from memory. Raw answers: `.cache/v25/bench/res-*.json`
in the build tree. Thinking models ran with thinking off, as ZETA runs them
(with thinking on, Qwen3.5 2B and Gemma 4 E2B returned only their reasoning
within 220 tokens).

| Model | Memory loaded | Writing (tokens/s) | Reading (tokens/s) | First word, median | Commands | Checks | Note leaks |
|---|---|---|---|---|---|---|---|
| lfm2.5:8b (think off) | 5.413GiB | 26.1 | 459 | 0.69 s | 6/10 | 4/5 | 13 |
| granite4:tiny-h | 4.507GiB | 22.3 | 414 | 0.81 s | 9/10 | 4/5 | 0 |
| gemma4:e2b-it-qat (think off) | 4.98GiB | 19.0 | 609 | 0.60 s | 10/10 | 4/5 | 3 |
| granite4:micro-h | 2.402GiB | 17.7 | 459 | 0.70 s | 9/10 | 5/5 | 0 |
| qwen3.5:2b (think off) | 3.57GiB | 15.5 | 150 | 2.18 s | 9/10 | 4/5 | 1 |
| ministral-3:3b | 3.606GiB | 12.9 | 447 | 0.72 s | 10/10 | 4/5 | 0 |
| qwen3.5:4b (think off) | 4.13GiB | 12.6 | 61 | 5.78 s | 10/10 | 4/5 | 0 |
| qwen3:4b-instruct | 3.222GiB | 12.5 | 351 | 0.97 s | 10/10 | 4/5 | 0 |
| granite4.1:3b | 2.583GiB | 12.4 | 406 | 0.82 s | 10/10 | 4/5 | 0 |
| gemma4:e4b-it-qat (think off) | 6.796GiB | 8.6 | 243 | 1.39 s | 9/10 | 4/5 | 1 |
| granite4.1:8b | 5.715GiB | 7.8 | 210 | 1.53 s | 10/10 | 4/5 | 0 |
| qwen3:8b (think off) | 5.576GiB | 7.8 | 197 | 1.80 s | 9/10 | 5/5 | 0 |

Not used, and why:
- **Liquid LFM2.5**: the 8B MoE writes fastest but always emits its
  reasoning (`<think>`, also with thinking off), chose 6/10 commands, the
  small models do not list Italian, and the LFM Open License limits
  commercial use by organizations above a revenue threshold, which a free
  distribution cannot pass on.
- **Qwen3.5 (2B, 4B)**: reading the prompt is 2-6 times slower in llama.cpp
  (hybrid attention), so the first word comes after 2-6 s; the 2B made
  spelling mistakes and copied ZETA's note into its answer.
- **Gemma 4 (E2B, E4B)**: very quick to start, but 5-7 GB in memory (the
  audio and image encoders are loaded too) and it copied the note into its
  answers.
- **Granite 4.0 Tiny (hybrid MoE)**: the fastest writer of the usable ones
  (22 tokens/s) but 4.5 GB in memory and one arithmetic mistake; a good
  choice to download on a 16 GB N100 for speed.
- **Ministral 3 3B, Granite 4.1 3B**: correct and quick, but less natural
  Italian (invented words, Portuguese spellings in code) than the two chosen.
- **Qwen3 8B**: correct, but 5.6 GB and 7.8 tokens/s; Granite 4.1 8B is
  equally fast with 10/10 commands and more fluent Italian, so it is the
  optional larger model.
- **DeepSeek R1 distills**: reasoning models that always think first.
- **Gemma 3 / 3n**: Gemma Terms of Use (use restrictions passed on to every
  user), not a free license.

**Intel N100: an estimate, not a measurement.** No N100 was available for
the tests. Writing speed on a CPU is limited mostly by memory bandwidth per
token: the N100 has one memory channel and four efficiency cores, so expect
roughly a third to a half of the speeds above (about 4-6 tokens/s for
Qwen3 4B, 6-9 for Granite 4.0 Micro and Granite 4.2 3B), and 2-4 s to the
first word of a follow-up question. That is why the low-power profile
prefers the small Granite model and a 2048-token context. Measure on the real machine with
`zeta ai test` and `zeta-diagnostics` (section "local AI response").

## Memory

One SQLite file, `~/.local/share/zeta/memory.db` (permissions 600, folder
700), `store.py`:

| Table | What | Retention |
|---|---|---|
| `turns` | the conversation | 30 days by default (1, 7, 30, 90 or 365 in Settings › AI › Memory), at most 4000 messages |
| `facts` | long-term memories: only what the user asked ("remember that…", or added in Settings) | until deleted, at most 500 |
| `knowledge` | reference material with provenance: the verified facts shipped in `/usr/share/zeta/knowledge/reference.json` (date checked, source), web sources of earlier answers (address, retrieval date; reused for 30 days), documents the user gave with `zeta --learn FILE` | reference: replaced at every release; web: last 300 |

Search is SQLite full-text search with the **trigram** tokenizer: it matches
parts of words, so Italian and English inflections meet without a stemmer
per language, and multilingual keywords let an Italian question find an
English reference entry. A question with several meaningful words must
share at least two of them with a row ("president of France" does not bring
back the president of the United States). Measured: under a millisecond per
search.

Each question gets **at most three** matching long-term memories, in the
note that travels with the question, never the whole list. The history sent
to the model is a bounded window cut in blocks (see Speed). Exact duplicates
are refused and near-duplicates replace the older memory. A damaged file is
set aside (`memory.db.damaged-<time>`) and a new one is started. Deleting
uses SQL `DELETE` followed by `VACUUM`, so deleted text leaves the file.

Commands, in Italian and English (language data in
`i18n-data/memory.json`): "remember that…", "forget…", "what do you know
about me?". Settings › AI › Memory lists, deletes, exports (JSON in
Documents) and clears; `zeta --memories`, `--remember`, `--forget`,
`--forget-all`, `--learn` do the same in the terminal.

**No embedding model.** A multilingual embedding model (EmbeddingGemma 2,
Qwen3-Embedding 0.6B, bge-m3: 0.3-1.2 GB) was considered for semantic
search. It is not used: the Ollama service keeps one model in memory
(`OLLAMA_MAX_LOADED_MODELS=1`, so the chat model is never pushed out on an
8 GB computer), and every question would first load and run the embedding
model; with tens or hundreds of short memories the trigram search finds
them in under a millisecond. Encryption of the file is left to the disk
(the installer offers full-disk encryption): the file is private to the
user like the rest of the home folder.

## Current facts

A model does not know the world after its training date. Every question
carries today's date; for questions about facts that change (who holds an
office, news, prices, versions, results):

1. a **recent verified entry of the local reference** (checked less than
   180 days ago) answers at once and offline, with its date and source;
2. otherwise, with Settings › AI › "Search the web for current information"
   on (default), Wikipedia is looked up (only the question, shortened) and
   the sources are shown under the answer and kept in the store;
3. otherwise an older reference entry, with its date;
4. otherwise ZETA says it cannot verify, and the model is told not to name
   office holders or give results from its training data.

The reference is renewed with each release (`reference.json`, entries with
`verified` dates); `zeta --learn FILE` adds the user's own documents.

## Voice

Answers are **written and spoken together, by default** (new users and
users who never turned the voice off; an earlier "off" is kept). The voice
starts with the first sentence while the model is still writing: `speech.Stream`
cleans each finished sentence (`speech_text.normalize`: numbers, dates,
units, abbreviations as words; code blocks skipped) and writes it as a line
to the synthesizer, which turns lines into audio while `pw-play` plays the
previous one. The voice's model loads while the language model thinks.

| Language | Voice | Engine | License |
|---|---|---|---|
| Italian | Sara (`if_sara`), female | Kokoro-82M int8, ONNX Runtime, espeak-ng phonemes | Apache-2.0 |
| Italian (alternatives, low memory) | Serena, Paola, female | Piper | voices' own (see `/usr/share/zeta/legal/piper-voices`) |
| English | Lessac, female | Piper | voice's own |
| other languages | espeak-ng | espeak-ng | GPL-3.0-or-later |

The voice follows the language of the question (Italian or English), or the
system language when "Reply language" is set to it. One reading at a time:
a new answer stops the previous one; the microphone stops it before
listening. Under the input field: pause/resume, stop, read again. Escape
silences the voice first, then closes ZETA. Settings › AI › Voice: on/off,
voice per language, speed, volume. Kokoro falls back to Piper when less
than 900 MB are free. Synthesis runs at `nice 5`, like the model.

Measured in a 4-core virtual machine (Apple silicon host), October 2026:
Kokoro takes 1.5 s to the first audio when started cold (model load) and
synthesizes at about 0.7× real time alone, about 1× while the language model
writes; Piper starts in 0.5 s. Limiting Kokoro to two threads made no
measurable difference, so the default is kept. On an Intel N100 Kokoro may be
slower than real time while the model writes: the reading then has short
pauses between sentences; Serena (Piper) is the lighter choice there.

**Speech recognition** stays Vosk (offline, Italian and English, small
models, streaming). whisper.cpp was considered: it is not packaged in Debian
13 (only in forky/sid as of October 2026) and its smallest useful models cost
more processor time than Vosk on a 4-core machine while the language model
is loaded.

## Speed of the local model

On a processor every token of the prompt is read before the first word of
the answer, so ZETA sends the local model as little new text as possible.
The system prompt (persona and rules) is identical for every question; the
date, the web state, sources, reference, memories and reply language are a
short note added to the question and kept with it in the history, so Ollama
reuses everything it has already read (prefix cache). The history is
shortened in blocks, not one turn at a time, and its size follows the speed
measured on the computer (`~/.cache/zeta/ai-speed.json`). When the model is
loaded in advance (at login from 16 GB, or when ZETA opens) the fixed prompt
is read at the same time. At login only when the model takes at most 45% of
the RAM (`resources.PRELOAD_SHARE`): the 26B model of a 32 GB computer
loads when ZETA opens instead, the 35B model of a 64 GB computer at login.

How long the model stays loaded follows the memory (`resources.py`). On
6-11 GB a model that takes at most 36% of the RAM once loaded is "small":
`granite4.2:3b` (about 2.65 GB, a third of 8 GB) is loaded when ZETA opens
and kept 10 minutes after the last question instead of 5. That spares the
reload and the reread of the fixed prompt (about 300 tokens, several
seconds on an Intel N100) for a follow-up question; `qwen3:4b-instruct`
(3.4 GB) on 8 GB keeps the 2.5 behaviour (loaded at the first question,
released after 5 minutes). From 16 GB the model stays loaded 30 minutes
after the last question, from 28 GB two hours (a large model takes tens of
seconds to load). Never at login below 16 GB; the free memory is
checked before every load, and with less than 0.6 GB free the model is
released one minute after the reply. The memory figures of the models ZETA
ships are measured (`models.LOADED_GB`), the others estimated from the file
size. Web sources for the local model are two excerpts
of 400 characters; reference entries are a few lines.

## ZETA CORE: the engine (4.5)

Since 4.5 the local model is run by **ZETA CORE** (`intelligence/engines.py`,
`providers/core.py`). The models stay Ollama's: Ollama downloads, lists and
removes them, and no file is ever stored twice. What changes is who runs
them.

| Engine | What it is | When |
|---|---|---|
| ZETA CORE | the llama.cpp server that Ollama itself ships (`/usr/lib/ollama/llama-server`), started by ZETA as the user service `zeta-ai-engine.service` (`/usr/libexec/zeta-ai-engine`) | Automatic, whenever the runtime is there |
| Ollama | the Ollama service, as in 2.5-4.0 | chosen in Settings, or automatically when ZETA CORE can't start |
| Colibri | the Colibri engine 2.3.0 (Apache-2.0, `/usr/lib/zeta-colibri`), user service `zeta-colibri.service` | only when chosen, and only on computers it can help |

**Same speed, faster after a pause.** ZETA CORE runs the model with the
settings Ollama uses (`--load-mode none -b 512 -ub 512 -np 1`, the cache type
of the AI tier, flash attention, `--context-shift --keep 4`). With
llama.cpp's own defaults the weights stayed in memory twice on arm64
(4.1-5.1 GB against 2.4-3.1 GB), so the defaults are never used. What it
adds is the **parked conversation start**, an idea of the Colibri engine:
after the system prompt is read the first time, its state is saved to
`~/.cache/zeta/engine/park/` (14-24 MB, the last four kept, folder 0700) and restored in
3 ms when the model loads again. Measured on 6 December 2026 (arm64, 4
cores, 8 GB): first reply after a reload 7.0 → 2.4 s with granite4.2:3b, 8.1
→ 2.5 s with qwen3:4b-instruct; first word with the model loaded 0.6-0.7 s.
The park is saved only right after that warm-up, so it holds the persona and
the rules, never a question or an answer of the user.

**Private.** The engine listens only on a socket in the user's runtime folder
(`$XDG_RUNTIME_DIR/zeta/ai-engine.sock`, folder 0700): no port, no network,
no web page and no other user can reach the model. The runner accepts only a
model file inside Ollama's `blobs/` folder and numbers in range; the unit has
`NoNewPrivileges`, `RestrictAddressFamilies=AF_UNIX` and the memory limits of
the AI tier (the generator `zeta-ai-tier` also writes them for the user
services, through `/usr/lib/systemd/user-generators/zeta-ai-tier`).

**One model in memory.** Before ZETA CORE loads a model, the models Ollama
holds are unloaded; Colibri stops ZETA CORE first; Settings › AI › Engine
stops the engine that is no longer used. The engine stops by itself after the
keep time of the tier (`last-use`), or one minute after the last answer when
less than 0.6 GB is free (never while it is answering: a long answer touches
`last-use` every 30 seconds). Free Memory (Settings › AI, Windows & Memory)
stops it at once. One runner per user (a lock in the runtime folder, and a
pid file so ZETA can stop a runner started without `systemctl --user`).

**Fallback.** When ZETA CORE can't start (no runtime, a file it can't read,
a crash while loading), the reason goes to `~/.cache/zeta/engine/status.json`
and Ollama answers the same question; `fallback.json` keeps the last reason.
When the engine disappears between two questions (a crash, Free Memory), the
next question starts it again once before falling back. When Colibri can't
start, ZETA CORE answers, with the same Stop button and time limits.

**Colibri.** Built for large mixture-of-experts models: it keeps the experts
a conversation uses most in RAM and reads the others from the disk. It is
offered only with 32 GB of RAM or more (28 GB nominal) or an NVIDIA card, an
x86 processor with AVX2 or an ARM one with dot-product instructions, and
only for the Qwen 3 and Qwen 3.6 families (read from the model file's GGUF
header). It runs Colibri's own gateway on 127.0.0.1 (port 11436 + uid % 512)
with a key only that user can read (`~/.cache/zeta/colibri/key`, 0600, passed
in the environment). A port on 127.0.0.1 is open to every local user, so ZETA
sends nothing to it, not even the key, unless every socket listening on that
port belongs to the user (`/proc/net/tcp`), and it checks that the gateway
serves the model it asked for; if another user holds the port, ZETA CORE
answers; the model is imported in place (a folder with the tokenizer
that points at Ollama's file). Its engine has no JSON grammar yet, so the
action chooser gets the schema in the instructions and the answer is checked.
On a small dense model it is slower than ZETA CORE (first word about 1.4 s
against 0.6 s), which is why it is never chosen automatically. Built by
`tools/build-colibri.sh` from a pinned commit with portable flags
(x86-64-v3, armv8.2-a+dotprod, Vulkan loaded only if present; no CUDA). For
testing on small virtual machines only, `ZETA_COLIBRI_ANY_HARDWARE=1` lifts
the memory rule (never the processor one).

**Plan and check-up** (`intelligence/planner.py`, ideas of Colibri's
model_fit and doctor). The plan says which engine answers and why, where the
model lives (WARM · RAM, or COLD · disk with Colibri on a large MoE model),
how fast it should write and where the figure comes from (measured on this
computer, calibrated from another model measured here, or estimated from the
RAM bandwidth, measured once per boot with `memchr`), and how long the model
stays loaded. The check-up looks at the engine, the Ollama service, the
model file (complete or not), the memory and the service limit, the disk,
the speed against what the RAM allows, and the swap, with a fix for every
problem. Both are in Settings › AI › ZETA CORE and on the command line.

## Reading the screen and files

ZETA has no image model (one that sees pictures costs gigabytes of memory):
it reads TEXT, and says so when there is none (`reading.py`).

- **"What's on my screen?"**, "summarize / translate / explain what I'm
  looking at", "cosa c'è sullo schermo?": the window in front is captured
  with `grim` (the last window used before ZETA, from Hyprland's focus
  history; the whole screen if there is none), its text is recognized by
  `tesseract` (system language, English and Italian), and the text goes to
  the local model with the request. The capture is deleted at once.
- **"Summarize the file …"**: in Files, right-click a text, PDF, Word or
  LibreOffice document › "Ask ZETA to Summarize" (ZETA opens with the
  answer streaming), or `zeta summarize FILE` in the terminal, or write the
  path in ZETA. PDFs are read with `pdftotext` (first 40 pages); `.docx`,
  `.pptx`, `.odt`, `.odp`, `.ods` from their XML (no parser, no macro, at
  most 4 MB read); a scanned PDF has no text: ZETA says so and points to
  "Copy Text from Image".

The model gets about 25 seconds of reading at the speed measured on the
computer (400-3000 tokens) and never more than the context window leaves
for a 450-token answer: on an Intel N100 with the 2048-token context, about
1000 tokens (4000 characters). The answer says when only the first part was
read. The text goes with that one question, without the earlier turns, and
is not written to the memory: only the request and the answer are kept.

## Actions: closed catalog, verification, consent

The AI never runs arbitrary shell commands. A request goes through one chain:

1. **local understanding** (`agent/understanding.py`): English and Italian
   phrases are recognized in milliseconds, without the model; compound
   requests become several actions in order; since 4.5 also the everyday
   verbs open, close and volume up/down in Spanish, French, Portuguese and
   German, while a question such as «¿qué es una cpu?» or «was ist eine
   CPU?» goes to the model instead of reading the CPU usage;
2. if that is not enough, **the model chooses one action** from the catalog
   (a JSON answer constrained to the action names; the arguments must appear
   in the request), only when the sentence talks about one;
3. actions that need consent **ask first**, showing what will be touched;
   a request nobody answers within 2 minutes expires: the dialog closes,
   nothing is done and the answer says so (`agent.Consent`);
4. every action **checks the real state** of the system afterwards: the
   answer is the result of that check, never a courtesy "done".

The catalog (`agent/capabilities.py`) has 62 actions on apps, windows,
files and folders, settings, volume, brightness, Wi-Fi, Bluetooth, the Dock,
processes, software and the location of installed programs, with risk
levels read / normal / confirm. New in 4.5, all understood without the
model: empty the Trash (with confirmation, the number of items shown), go to
workspace N, play, pause and skip the music or video of any open player
(MPRIS, `busctl`), and the night light on or off. «Kill the program using
all the CPU» first lists what uses it: a process is never ended from a
guess. File operations are confined to the home
folder and external drives. Installing and removing programs exist only in
the agent (risk "confirm", core packages protected, then the administrator
password); the old engine's own `pkexec apt-get` path, unreachable since
3.0, was removed in 4.0, so there is one authorization path to audit. Every action is written to
`~/.local/share/zeta/actions.log`, with passwords, keys and tokens hidden.

## Command line

```bash
zeta                      interactive conversation
zeta "how much disk space do I have?"
zeta --status             the local model, the profile, the installed models
zeta --memories           long-term memories
zeta --remember TEXT      add one
zeta --forget             clear the conversation
zeta --forget-all         clear the conversation and the long-term memories
zeta --learn FILE         index a text file as reference, locally
zeta summarize FILE       a summary of a text, PDF, Word or LibreOffice file
zeta ai status | ai test  details and a real test of the local model
zeta --plan               engine, memory and speed for this computer (4.5)
zeta --doctor             the check-up, with a fix for every problem (4.5)
zeta --engine [NAME]      the engine in use; NAME: auto, core, ollama, colibri
```

`zeta-core` opens the graphical interface, with the particle sphere.

## Security and ethics

The system prompt tells the model to help willingly and to refuse only
requests that are clearly illegal or harm other people; security work on
the user's own or authorized systems is legitimate. ZETA has no action that
attacks other systems, never acts on its own initiative, and asks for
consent before anything destructive. The model runs as the `ollama` system
user, with `Nice=5`, `CPUWeight=30` and the memory limits of its tier, in a
systemd sandbox (see "The Ollama service"): it can never take the desktop
down with it.

## The Ollama service

`ollama.service` is written by the build hook `0300-zeta-ollama` (the
in-place upgrade ships the same text). Its own limits are those of an 8 GB
computer; at every boot, and at every `systemctl daemon-reload`, the systemd
generator `/usr/lib/systemd/system-generators/zeta-ai-tier` writes
`/run/systemd/generator/ollama.service.d/50-zeta-tier.conf` for the
computer's memory:

| Tier | Nominal RAM | MemoryHigh | MemoryMax | KV cache |
|---|---|---|---|---|
| 8gb | below 12 GB | 45% | 60% | q8_0, f16 if a Gemma model is installed |
| 16gb | 12-27 GB | 55% | 70% | q8_0, f16 if a Gemma model is installed |
| 32gb | 28-55 GB | 70% | 80% | f16 |
| 64gb | 56 GB or more | 75% | 85% | f16 |

Before 4.0 every computer got 45% / 60%: on 32 GB a 24 GB model could not
load at all, and a 16 GB model was throttled (the model file mapped in
memory counts towards the limit, so above `MemoryHigh` it is reread from
disk). The same values are in `models.SERVICE_LIMITS`; Settings › AI ›
Memory shows the limit in force, and a download that would not fit under it
is refused before it starts. With a q8_0 cache the flash attention is
switched on (q8_0 needs it); with f16 it is left to Ollama. The cache type
chosen after a Gemma download applies from the next boot (Settings says so).
To change a value, add a later drop-in such as
`/etc/systemd/system/ollama.service.d/90-local.conf`.

**Sandbox.** The service can write only `/usr/share/ollama` (its home: the
models, its key, its caches) and a private `/tmp`: `ProtectSystem=strict`,
`ReadWritePaths=/usr/share/ollama`, `ProtectHome=yes`, `PrivateTmp=yes`,
`PrivateDevices=yes`, `NoNewPrivileges=yes`, no capabilities,
`RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6` (it listens on 127.0.0.1
and downloads models when asked), `SystemCallFilter=@system-service`,
`ProtectKernelTunables`, `ProtectKernelModules`, `ProtectKernelLogs`,
`ProtectControlGroups`, `ProtectClock`, `ProtectHostname`,
`ProtectProc=invisible`, `RestrictNamespaces`, `RestrictRealtime`,
`RestrictSUIDSGID`, `LockPersonality`. The step that fixes the ownership of
its folder at start runs as root outside the sandbox (`ExecStartPre=+`). A
models folder moved elsewhere with `OLLAMA_MODELS` needs its own
`ReadWritePaths`.

**Processor, not graphics card.** The image removes the CUDA and ROCm
libraries, the arm64 runtime has no Vulkan backend, and the amd64 one is
switched off (`OLLAMA_VULKAN=0`, no `/dev/dri` in the sandbox): the model
runs on the processor. Settings › AI and `zeta system ai` say where a loaded
model runs from Ollama's own figures (`size_vram` of `/api/ps`), so they say
"CPU" now and would say "GPU" only if video memory were really used. The
hook point for a later, experimental Vulkan option is the line `gpu=vulkan`
in `/etc/zeta/ai.conf`: the generator then gives the service `/dev/dri` and
`OLLAMA_VULKAN=1`. It is not offered in Settings and was not tested in 4.0
(it cannot be tested in a virtual machine).
