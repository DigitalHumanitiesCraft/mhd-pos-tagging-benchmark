# Journal — MHD POS Tagging Benchmark

## 2026-03-16 — Initial build + corpus validation

### Decisions
- Repo scaffold built: pyproject.toml, CLI, parser, mapper, evaluator, tests (17/17 pass)
- Parser uses `<tok_anno>` + `<pos>` (instance-level) as per CLAUDE.md decisions
- Multi-mod tokens (clitics) → one Token per `<tok_anno>` element
- Gold passthrough adapter validates pipeline (should produce 100% accuracy)

### Corpus Scan Results
- **406 documents** parsed (407 in dir, 1 apparently skipped or empty)
- **2,579,276 tokens** total (tok_anno elements with POS)
- **73 unique HiTS tags** in actual corpus data

### Critical Finding: YAML Draft vs. Real Tags

The draft YAML mapping was based on HiTS documentation (Dipper et al. 2013). The actual ReM v2.1 annotations use a **suffix system** not fully described in the publication:

| Suffix | Meaning | Example |
|--------|---------|---------|
| `A` | attributiv (modifies noun) | `DDA`, `DIA`, `DPOSA`, `CARDA` |
| `S` | substituierend (replaces noun) | `DDS`, `DIS`, `DPOSS`, `CARDS` |
| `D` | adverbial | `DDD`, `DID`, `DPOSD`, `CARDD` |
| `N` | nominalisiert | `DDN`, `DIN`, `DPOSN`, `CARDN` |

**32 tags unmapped**, covering **~500k tokens** (~20% of corpus). See TAGSET-MAPPING.md for full gap analysis.

Additionally found:
- `$_` (286k occurrences) — undocumented punctuation variant, not in YAML
- `KO*` (22k) — ambiguous conjunction marker (asterisk = unresolved)
- `AVD-KO*` (503) — comparative demonstrative adverb, asterisk variant
- `DRELS` (26k) — relative determiner/pronoun, substituierend
- `PAV*` (33k total) — pronominal adverbs (PAVD, PAVAP, PAVW, PAVG)
- `PTKANT` (349) — answer particle (ja, nein)
- `ADJ` (2), `VV` (2) — bare base tags (annotation errors or edge cases)

### Open Questions for Katharina
1. Suffix-System: Ist `A`=attributiv, `S`=substituierend, `D`=adverbial, `N`=nominalisiert korrekt?
2. `DRELS` — immer PRO (Relativpronomen ist substituierend), oder gibt es attributive Relative?
3. `PAV*` — alles ADV? Oder PAVW → IPA (interrogativ)?
4. `KO*` — was bedeutet der Asterisk? Ambig zwischen KON/KOUS?
5. `$_` — welche Interpunktion? Abgrenzen von `$.` / `$,`?
6. `PTKANT` — nach MHDBDB-Tagset: INJ? ADV? Eigene Kategorie fehlt.

### Status
- **Pipeline:** funktionsfähig, Tests pass, CLI works
- **Blocker:** YAML-Mapping muss auf echte Tags aktualisiert werden (warten auf Katharina)
- **Next:** HITS-TAGSET.md, TAGSET-MAPPING.md distillen, dann Mapping fixen

## 2026-03-16 — Mapping decisions: DRELS, PAV*

### Confirmed by Christian (nach Korpusbeispiel-Review)
- `DRELS → PRO` — Relativpronomen sind immer substituierend, alle Formen dër-Paradigma
- `PAVD → ADV` — demonstrative Pronominaladverbien (dâr+Präp: darzuo, dâmite)
- `PAVAP → ADV` — präpositionale Pronominaladverbien (Präp+dâr: zuo/dâr+, mite/dâr+)
- `PAVG → ADV` — generalisierte Pronominaladverbien (swâr+Präp)
- `PAVW → ADV` (nicht IPA!) — interrogative Pronominaladverbien (warumbe, warzuo)

### Linguistische Begründung für PAVW → ADV
IPA im MHDBDB-Tagset ist für Partikeln gedacht, die eine Frage einleiten, nicht für lexikalische Frageadverbien. Formen wie warumbe/warzuo sind kompositionell (wâr + Präposition) und syntaktisch Adverbien.

### Distillation completed
- `docs/journal.md` — angelegt
- `docs/HITS-TAGSET.md` — alle 73 Tags mit Frequenzen aus echtem Korpus
- `docs/TAGSET-MAPPING.md` — vollständige Gap-Analyse, 7 Fragen für Katharina
- `docs/CORA-XML-FORMAT.md` — Suffix-System ergänzt

### Still open
- Q2 (DG vs DPOS), Q4 (KO*), Q5 (PTKANT), Q7 (DPOSD) — need Katharina
- DD/DI suffix mappings (DDA, DDS, etc.) — proposed but not yet confirmed
- YAML not yet updated — waiting for remaining decisions

## 2026-03-16 — Katharina's confirmations + YAML rewrite

### Suffix system confirmed
A=attributiv, S=substituierend, D=adverbial, N=nominalisiert. Katharina consulted multiple LLMs and finds the system reasonable.

### All mappings confirmed
| Tag(s) | → MHDBDB | Decision |
|--------|----------|----------|
| DGA | DET | Generalized (swelch-), attributiv |
| DGS | PRO | Generalized (swelch-), substituierend |
| DPOSD | POS | Stays POS even when adverbial |
| PTKANT | INJ | Answer particle (jâ, nein) |
| KO* | null | Context-dependent (SCNJ/CCNJ/ADV), excluded Phase 1 |
| DD* suffix | A→DET, S→PRO, D→ADV, N→PRO | Follows suffix system |
| DI* suffix | A→DET, S→PRO, D→ADV, N→PRO | Follows suffix system |
| DW* suffix | A→DET, S→PRO, D→ADV | Follows suffix system |
| CARD* suffix | All→NUM | Function doesn't change word class |
| PAV* | All→ADV | Already confirmed earlier |
| DRELS | PRO | Already confirmed earlier |

### YAML rewritten (v0.2.0)
- All 73 corpus tags now mapped
- **0 unmapped tags** against full corpus
- Corpus coverage: 2,122,630 mappable (82.3%) / 456,646 excluded (17.7%)
- Excluded: $_ (286k), -- (122k), KO* (22k), FM (26k)
- Removed ~30 stale tags from HiTS documentation that don't appear in ReM v2.1
- Tests updated: 23/23 pass

### Verify results (web search)
- ReM URL, HiTS citation, institutional affiliations: all verified
- **License correction found:** ReM is CC BY-SA 4.0 (not NC). Benchmark code stays CC BY-NC-SA 4.0 (intentional).
- ReM citation added to docs: Roussel et al. (2024), ISLRN 937-948-254-174-0
- HiTS defines 84 tags total, 73 appear in ReM v2.1

### Status
- **Mapping:** COMPLETE — all 73 tags mapped, validated
- **Pipeline:** ready for gold passthrough evaluation
- **Next:** run `mhd-bench evaluate --adapter passthrough` on full corpus (should be 100%)

## 2026-03-16 — save (1)

**Done:** Full Phase 1 MVP: repo scaffold, CORA-XML parser, tagset mapper, gold passthrough adapter, evaluation engine, report generator, CLI, 23 tests. YAML mapping validated against full ReM corpus (0 unmapped tags). Promptotyping docs distilled. All docs verified against web sources.
**Decisions:** Suffix system A/S/D/N confirmed by Katharina. DGA→DET, DGS→PRO, DPOSD→POS, PTKANT→INJ, KO*→null (exclude Phase 1), PAVW→ADV (not IPA). ReM citation added. Benchmark license CC BY-NC-SA 4.0 (intentional, ReM itself is CC BY-SA 4.0).
**Dead ends:** Initial YAML draft based on HiTS publication had 32 unmapped tags — real ReM uses suffix system not fully documented in Dipper et al. 2013.

## 2026-03-16 — save (2)

**Done:** Context compression (IMPLEMENTATION-PLAN 277→30, TAGSET-MAPPING 169→107, CLAUDE.md 81→50). New docs: ARCHITECTURE.md, REQUIREMENTS.md, RESEARCH.md. All docs UPPERCASE. README updated.
**Decisions:** Benchmark fully technology-agnostic (not just LLMs). IMPLEMENTATION-PLAN demoted to historical reference. Three paper framing options identified, deferred.
**Dead ends:** None.

## 2026-03-16 — handoff

**Summary:** Built complete Phase 1 MVP from scratch in one session. CORA-XML parser, HiTS→MHDBDB mapper (73 tags, 2.58M tokens, 0 unmapped), evaluation engine, CLI, 23 tests. Full Promptotyping doc suite (11 docs) distilled, compressed, verified against web sources. Research question sharpened: "Which model tags MHG POS best?" — head-to-head comparison enabled by ground truth, models interchangeable. Repo public at https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark.

**Phase:** Implementation (Phase 1 done, Phase 2 ready). 11 docs, all current:
- Knowledge: MHDBDB-TAGSET, HITS-TAGSET, CORA-XML-FORMAT, OVERLAP-TABLE
- Architecture: ARCHITECTURE.md (pipeline, data model, adapter interface)
- Requirements: REQUIREMENTS.md (4 epics, success criteria)
- Research: RESEARCH.md (related work, gap, paper framing)
- Mapping: TAGSET-MAPPING.md + hits_to_mhdbdb.yaml v0.2.0
- Process: JOURNAL.md, IMPLEMENTATION-PLAN.md (historical)

**Open issues:**
- Gold passthrough not yet run on full corpus (should produce 100%)
- KO* (22k tokens) excluded — Phase 2 needs Verbstellung-Heuristik for context-sensitive resolution
- Inter-annotator consistency in ReM not checked (different `annotation_by` values)
- LLM input format undecided: `form_diplomatic` vs. `form_modernized`
- RESEARCH.md citations from web search, not verified against original papers
- GHisBERT (Beck & Köllner 2023) usability for MHG POS not confirmed
- Team roles corrected (Katharina=MHDBDB lead/Salzburg, Michael=professor/TU Darmstadt) — verify with team

**Next steps:**
1. Run `mhd-bench evaluate` with passthrough on full corpus — must be 100%
2. Small subset test on overlap texts (2026-03-17 geplant)
3. Build first real adapter
4. Decide diplomatic vs. modernized forms for LLM input
5. Verify RESEARCH.md citations before paper writing
6. Add GitHub contributors: `michaelscho` (Michael) and `wachauer` (Katharina) to repo

**Git:** 6 commits on main, last `170ef57`, pushed to origin.

## 2026-03-17 — handoff

**Summary:** Phase 2 infrastructure built. Gold passthrough validated (100% accuracy, 2,122,630 tokens, 16 tags). Added majority-class baseline (18.4% — NOM is most frequent tag), Gemini API adapter with MHG-specific prompt template (derived from MHDBDB pos-disambiguator skill), result caching (JSONL), subset selector (genre-stratified), CLI `compare` command, and `--subset` flag. Decided: diplomatic forms as default LLM input (modernized would introduce unvalidated normalization). Planned CLI-subscription adapters (claude -p, gemini CLI) for flat-rate users.

**Phase:** Implementation (Phase 2 in progress). New files this session:
- Adapters: `majority_class.py`, `gemini.py`, `prompt_template.py`, `cache.py`
- Data: `subset.py` (genre-stratified subset selector)
- CLI: updated with `compare` command, `--subset`, `--verbose` flags
- Plan: `docs/CLI-ADAPTER-PLAN.md` (CLI-subscription adapter design)
- Docs from Phase 1 unchanged, still current

**Open issues:**
- GEMINI_API_KEY not set in Christian's environment — Gemini adapter not yet test-run
- CLI-subscription adapters (claude-cli, gemini-cli) designed but not yet implemented — see `docs/CLI-ADAPTER-PLAN.md`
- Gemini CLI exact flags unknown (unlike Claude Code's well-documented `-p` mode)
- Tests not yet written for new adapters (majority, gemini, cache, subset)
- ARCHITECTURE.md not yet updated with new adapter types and CLI changes
- KO* (22k tokens) still excluded — context-sensitive resolution deferred
- Inter-annotator consistency in ReM still unchecked
- RESEARCH.md citations still unverified against original papers
- GitHub contributors (michaelscho, wachauer) still not invited

**Next steps:**
1. Set `GEMINI_API_KEY` and test-run Gemini adapter on subset (`--adapter gemini --subset 10`)
2. Implement CLI-subscription adapters per `docs/CLI-ADAPTER-PLAN.md` — start with `claude-cli`
3. Write tests for new adapters (`test_cli_adapters.py`, `test_majority.py`)
4. Update ARCHITECTURE.md with Phase 2 additions
5. First real head-to-head: `mhd-bench compare ... --adapters majority,gemini --subset 10`
6. Install `google-genai`: `pip install "mhd-pos-benchmark[gemini]"`

**Git:** 7 commits on main, last `8a9cccf`, pushed to origin.

## 2026-03-17 — save

**Done:** Claude CLI adapter implemented and smoke-tested (correct tags on 3 MHG tokens via `claude -p --model opus`). Full CODE-REVIEW.md analysis performed and all 30 issues fixed: 4 high-severity bugs (hardcoded model, KeyError bypass, UTF-8 encoding, cache staleness), 10 medium issues (form mismatch, corrupt cache, missing warnings, error handling), 6 low-severity cleanups, documentation corrections (19→16 evaluable tags, model names, README Quick Start). Shared `parse_tag_response()` extracted to `prompt_template.py`. `--api-key` flag added (masked interactive prompt, never stored). Cache upgraded with config hash + length validation. ARCHITECTURE.md and REQUIREMENTS.md updated.
**Decisions:** Default models: Claude Opus 4.6 (`--model opus`), Gemini 3.1 Pro (`gemini-3.1-pro`). API keys via env var or `--api-key` flag with masked input — no web interface needed. System prompt example updated to numbered format matching actual prompts.
**Dead ends:** Windows cp1252 encoding broke MHG Unicode in subprocess stdin — fixed with `encoding="utf-8"`. Initial 120s timeout too short for 200-token chunks — bumped to 300s.

## 2026-03-17 — handoff

**Summary:** Built Claude CLI adapter (`claude -p --model opus`), shared prompt/parsing infrastructure, and `--api-key` flag with masked interactive input. Performed full code review (CODE-REVIEW.md) and fixed all 30 issues across 4 severity levels. Updated ARCHITECTURE.md and REQUIREMENTS.md. 39 tests pass, pipeline smoke-tested end-to-end with real Claude CLI call on MHG tokens.

**Phase:** Implementation (Phase 2 in progress). All docs current:
- Knowledge: MHDBDB-TAGSET, HITS-TAGSET, CORA-XML-FORMAT, OVERLAP-TABLE
- Architecture: ARCHITECTURE.md (updated with all Phase 2 modules)
- Requirements: REQUIREMENTS.md (E2.1 done, E2.2 ready, E2.4-E2.6 done)
- Research: RESEARCH.md (unchanged, still current)
- Mapping: TAGSET-MAPPING.md + hits_to_mhdbdb.yaml v0.2.0
- Process: JOURNAL.md, CODE-REVIEW.md (new), CLI-ADAPTER-PLAN.md
- Tests: 39 tests across 4 test files

**Open issues:**
- No actual benchmark numbers yet — no model evaluated beyond 3-token smoke test
- Gemini 3.1 Pro model ID (`gemini-3.1-pro`) not verified against Google SDK — may need `models/gemini-3.1-pro` or similar
- GEMINI_API_KEY still not set in Christian's environment
- Chunk boundary accuracy loss not quantified — `overlap` parameter exists but unused
- No encoder/classical adapter (E2.3) — paper needs at least 3 model categories
- KO* (22k tokens) still excluded — context-sensitive resolution deferred
- Inter-annotator consistency in ReM still unchecked
- RESEARCH.md citations still unverified against original papers
- GitHub contributors (michaelscho, wachauer) still not invited
- `results/claude-cli/` has stale cache from smoke test — delete before real runs

**Next steps:**
1. Run first real evaluation: `mhd-bench evaluate ... --adapter claude-cli --subset 10` (expect ~30 min)
2. Delete stale cache: `rm -rf results/claude-cli/`
3. Set GEMINI_API_KEY, test Gemini adapter on subset
4. First head-to-head: `mhd-bench compare ... --adapters majority,claude-cli --subset 10`
5. Investigate encoder model options for E2.3 (GHisBERT? custom fine-tune?)
6. Push to origin: `git push`

**Git:** 8 commits on main, last `480180b`, 1 ahead of origin.

## 2026-03-18 — Session: code review, adapter consolidation, smoke tests

**Done:**
- Full code review (2 iterations from colleague) — fixed 16 issues total, added 62 tests (39→101)
- Adapter consolidation: removed `cli_base.py`, `claude_cli.py`, `gemini.py` → replaced with 2 generic adapters (`generic_api.py`, `generic_cli.py`). Net -324 LOC.
- GenericCliAdapter: prompt via stdin (fixes Windows argument-length limit), `-p`/`--prompt` flag detection, `shutil.which()` path resolution
- GenericApiAdapter: openai SDK, provider presets (openai, gemini, mistral, groq), local endpoint support (ollama/vLLM)
- Smoke test: Claude Opus 4.6 vs Gemini 2.5 Pro vs Gemini 3.1 Pro Preview on M084L (13 tokens). Gemini 3.1 Pro: 100%, Opus + Gemini 2.5: 92.3% (beide `wan` SCNJ→CCNJ)
- MODEL-ADAPTER-GUIDE.md (E5.3): 3 copy-paste examples (dictionary, BERT, CRF)
- README rewritten with real CLI examples and actual output
- E5 (Universal Model Access): all 6 stories Done
- Docs reorganized: `docs/guides/` for user-facing, `docs/` for promptotyping

**Decisions:**
- `--adapter api` + `--adapter cli` replace all model-specific adapters — fully generic
- Gemini CLI model name: `gemini-3.1-pro-preview` (not `gemini-3.1-pro`)
- Prompt via stdin for generic CLI (not as argument) — agentic CLIs interpret long arguments as session setup
- Task-first prompt structure for CLI adapter: user task first, system prompt as REFERENCE after

**Open issues:**
- `compare` command can't compare two different LLMs in one call (global `--cli-cmd`/`--model`) — documented limitation, user does separate evaluate runs
- RESEARCH.md citations still unverified against original papers
- No encoder/classical model evaluated yet (E2.3)
- Prompt-Bias: system prompt contains MHG hints (`wan` → SCNJ) — could confound model comparison
- Reproduzierbarkeit: CLI-Adapter haben keine Temperature-Kontrolle — Paper muss Non-Determinismus diskutieren
- GitHub contributors (michaelscho, wachauer) still not invited

## 2026-03-19 — TODO: UX für Linguist_innen ohne Programmierkenntnisse

**Kernfrage:** Wie können wir es Linguist_innen ohne Programmierkenntnisse ermöglichen, den Benchmark zu nutzen? Aktuell erfordert der Benchmark: Python 3.13 installieren, pip install, CLI-Kommandos, API-Keys setzen. Das ist für Computerlinguist_innen machbar, aber nicht für Mediävist_innen oder Literaturwissenschaftler_innen.

**Mögliche Richtungen (noch nicht entschieden):**
- Web-Interface? (Streamlit, Gradio) — niedrigste Einstiegshürde, aber Hosting nötig
- Docker-Container mit vorkonfiguriertem Setup? — reproduzierbar, aber Docker-Installation nötig
- Google Colab Notebook? — zero-install, aber API-Key-Handling in Colab heikel
- Vereinfachte CLI mit interaktivem Wizard? (`mhd-bench quickstart` → führt durch Setup)
- Vorkonfigurierte Presets? (`mhd-bench evaluate --preset gemini-quick` → setzt alles automatisch)

**Ziel:** Ein/e Forscher/in mit ReM-Zugang und einem LLM-Account (z.B. Gemini, ChatGPT) soll den Benchmark nutzen können, ohne Python-Interna zu verstehen.

## 2026-03-19 — Colleague review iteration 2 + cleanup

**Fixes from iteration 2:**
- Double `from __future__ import annotations` in cache.py — removed
- `compute_metrics` counted empty AlignmentResults in `documents_evaluated` — now filters: `sum(1 for r in results if r.pairs)`
- Retry backoff capped: `min(2 ** attempt, 60)` in both generic_api.py and generic_cli.py (prevents 17-min wait at max_retries=10)
- Subset mismatch communicated to user: CLI prints yellow note when `--subset N` returns fewer than N documents
- `gold_passthrough.py`: added `# type: ignore[misc]` for mypy (mappable_tokens guarantees non-None)
- `majority_class.py`: added docstring note about cheating baseline for paper reviewers

**Also done:**
- GitHub contributors invited: `michaelscho` (Michael) + `wachauer` (Katharina) — both write access
- `.claude/` added to .gitignore (user-local settings)
- CLAUDE.md updated: GitHub usernames, .claude gitignore note, 101 tests

## 2026-03-19 — handoff

**Summary:** Third review iteration from colleague — 6 issues fixed (duplicate import, documents_evaluated count, backoff cap, subset UX, type safety, baseline disclaimer). GitHub contributors invited. CLAUDE.md updated to current state. .claude/ gitignored.

**Phase:** Implementation (Phase 2 in progress). 101 tests, all passing. 13 docs, all current.

**Open issues:**
- E2.3: No open-source/encoder model evaluated yet — paper needs min. 3 model categories
- `compare` command can't compare two different LLMs in one call — documented limitation, user does separate evaluate runs
- RESEARCH.md citations from web search, not verified against original papers
- Prompt-Bias: system prompt contains MHG-specific hints that could confound model comparison
- CLI-Adapter Temperature nicht kontrollierbar → Non-Determinismus im Paper diskutieren
- UX for non-programmers: see TODO 2026-03-19 above (web UI? Colab? wizard?)

**Next steps:**
1. UX exploration for linguists without programming skills (2026-03-19 TODO)
2. E2.3: evaluate one open-source model (e.g. Llama 3 via ollama — infrastructure ready)
3. Larger benchmark run: `--subset 10`+ with Claude + Gemini for statistical significance
4. Verify RESEARCH.md citations against original papers
5. Push to origin

**Git:** main branch, ahead of origin — push pending.

## 2026-03-19 — UX improvements + compare --models + handoff

**Done this session (continued):**
- `compare --models`: CachedAdapter loads predictions from previous evaluate runs. Users can now compare any two models without re-running them. Fixes the core `compare` limitation.
- `mhd-bench doctor`: diagnostic command with auto-detection of Python, corpus, CLI tools, API keys, cache. Generates max 3 copy-paste command suggestions (1 CLI, 1 API, 1 compare).
- Corpus auto-detection: `corpus_dir` optional in all commands. Searches `./corpus/`, `./ReM-v2.1_coraxml/.../cora-xml/`, etc. No more typing the nested path.
- Better error messages: `--adapter gemini` → "Did you mean --adapter api --provider gemini?". Model names as adapter names get "Did you mean" hints. All errors point to `mhd-bench doctor`.
- README simplified: Quick Start uses `doctor`, commands drop corpus path.

**Decisions:**
- No interactive wizard (`quickstart`). `doctor` with command suggestions achieves the same UX without composability/testing/maintenance overhead. Christian's feedback: "quickstart is overengineered — doctor with --suggest does the same thing."
- `suggest_commands()` priority: max 1 CLI (flat-rate, cheapest) + max 1 API (fastest) + 1 compare (if cached). Avoids noise when many tools are available.
- Presets deferred — `doctor` suggestions serve the same purpose without new infrastructure.

## 2026-03-19 18:45 — handoff

**Summary:** Fixed `compare` command limitation (new `--models` flag for cached results), built `mhd-bench doctor` with smart suggestions, added corpus auto-detection to all commands, improved error messages with "Did you mean" hints. 130 tests, all pushed.

**Phase:** Implementation (Phase 2 in progress). 130 tests, 14 docs, all current.

**Open issues:**
- E2.3: No open-source/encoder model evaluated yet — paper needs min. 3 model categories
- RESEARCH.md citations from web search, not verified against original papers
- Prompt-Bias: system prompt contains MHG-specific hints that could confound model comparison
- CLI-Adapter Temperature nicht kontrollierbar → Non-Determinismus im Paper diskutieren
- GETTING-STARTED.md not yet updated with `doctor` recommendation (README done)
- ARCHITECTURE.md not yet updated with doctor.py, cached.py modules

**Next steps:**
1. Update GETTING-STARTED.md to recommend `mhd-bench doctor` as first step
2. Update ARCHITECTURE.md with new modules (doctor.py, cached.py) and 130 test count
3. E2.3: evaluate Llama 3 via ollama (infrastructure ready: `--adapter api --api-base http://localhost:11434/v1`)
4. Larger benchmark run: `--subset 10`+ for statistically meaningful results
5. Verify RESEARCH.md citations against original papers

**Git:** `cd8d497` on main, pushed to origin.

## 2026-03-19 — CLI presets + smoke test results

**Done:**
- CLI presets system: each CLI tool (claude, gemini, codex, copilot) has a preset that knows system prompt delivery (flag vs embed), prompt delivery (stdin vs argument), response format (raw vs json_key), extra flags
- GenericCliAdapter rewritten to use presets — `--preset claude --model opus` replaces `--cli-cmd "claude -p --model opus"`
- cli-profiles.yaml for user-defined CLI profiles (same schema, overrides built-ins)
- --cli-cmd stays as escape hatch for unknown CLIs
- Smoke tested: Claude preset 6/6 on M044 (system prompt via --system-prompt flag, JSON output, stdin delivery)
- Gemini preset correctly configured (argument delivery, --yolo, raw output) but blocked by Google capacity during test — not a code issue
- Large comparison run (subset 10): Gemini completed 8/10 docs (7531 tokens), Claude timed out due to rate limiting when run in parallel. Lesson: run models sequentially, not in parallel

**Decisions:**
- CLI presets over per-CLI adapter files. One GenericCliAdapter with preset config instead of separate ClaudeCliAdapter, GeminiCliAdapter, etc.
- stdin delivery for Claude (supports it natively), argument delivery for Gemini (requires -p VALUE)
- YAML profiles use same schema as built-in presets — no learning curve for users extending

**Known issues from comparison run:**
- Gemini 2.5 Pro occasionally returns wrong tag count (199 instead of 200) on large chunks — retries usually fix it
- Claude CLI subprocess very slow when run in parallel with other Claude processes (rate limiting)
- Both models struggle with M345 and M408 (12k+ tokens each, 60+ chunks) — needs investigation whether smaller chunk_size helps

## 2026-03-19 — First benchmark result + handoff

**Summary:** First real benchmark result: Gemini 3.1 Pro Preview scores 90.08% accuracy on 8 docs / 7,531 tokens (zero-shot, no MHG training). Claude Opus comparison blocked by rate limiting when run from Claude Code — must be run in separate terminal. CLI presets shipped, docs updated, MODEL-ADAPTER-GUIDE rewritten for non-programmers.

**Phase:** Implementation (iteration). 130 tests, all passing. Docs current.

**First result — Gemini 3.1 Pro Preview (8 docs, 7,531 tokens):**
- Accuracy: 90.08%, Macro-F1: 86.04%
- Strong: NOM (0.952), NAM (0.965), POS (0.964), VEM (0.958), CCNJ (0.957)
- Weak: VEX (0.450 — recall only 29%, copula/auxiliary confusion), ADJ (0.790), INJ (0.667, n=5)
- Cached in results/gemini-3.1-pro-preview/ (8 docs, reusable)

**Critical discovery:** `claude -p` (CLI subprocess) cannot run from within Claude Code — they share the same account/rate limit. Benchmark runs with Claude must happen in a **separate terminal**. This is a fundamental constraint, not a bug.

**Open issues:**
- Claude Opus comparison still missing — run in separate terminal (commands below)
- E2.3: no open-source/encoder model evaluated yet
- VEX F1=0.450 is a known limitation (VA*→VEX overcount in HiTS mapping, affects all models equally)
- Gemini capacity issues with 2.5 Pro intermittent — Flash works reliably
- RESEARCH.md citations not verified against original papers

**Next steps (for next session or separate terminal):**
1. Run Claude comparison in separate terminal:
   ```
   python -m mhd_pos_benchmark.cli evaluate --adapter cli --preset claude --model opus --subset 3 --continue-on-error
   python -m mhd_pos_benchmark.cli compare --models claude-opus-4.6,gemini-3.1-pro-preview --subset 3
   ```
2. E2.3: evaluate Llama 3 via ollama (`--adapter api --api-base http://localhost:11434/v1`)
3. Investigate smaller chunk_size (100 instead of 200) for reliability on large docs
4. Verify RESEARCH.md citations

**Git:** `548392c` on main, pushed to origin.

## 2026-08-18 — Functional test + adaptation to the current model and harness reality

Five months after the last session (last entry 2026-03-19). Everything was tested against the tools as
they exist today, then adapted.

### What still worked

130 tests green, corpus parsing (406 documents), tagset validation, passthrough
evaluation (accuracy 1.0000), `doctor`, and the Claude CLI adapter end to end
(4,7 s for a 10-token probe, plausible tags).

### What had broken

| Finding | Evidence |
|---|---|
| Gemini CLI dead for consumer accounts | `IneligibleTierError: no longer supported for Gemini Code Assist for individuals`, retired 2026-06-18, successor is Antigravity CLI (`agy`) |
| Tagger read the benchmark's own docs | `claude -p` started in the repo answered "ReM v2.1, HiTS 73 tags, MHDBDB 19/16" when asked what the project uses, despite `--system-prompt` |
| 25.782 input tokens of harness overhead per chunk | ~1,6 million tokens per document at `chunk_size=200`, versus 1.814 per chunk when isolated |
| `doctor` suggested a command that crashes | `compare --models a,b` on caches with no shared documents aborts with a traceback |
| Copilot reported as installed | `shutil.which` found the VS Code extension's `copilot.ps1`, which blocks on an interactive install prompt |
| Every model ID outdated | `opus`, `claude-opus-4.6`, `gemini-2.5-pro`, `gpt-4o`, `devstral`, `llama-3.3-70b-versatile` |

### Measurements behind the isolation fix

Probe question the model can only answer from project files, neutral working
directory, Claude Code 2.1.234:

| Invocation | Input tokens | Answer |
|---|---|---|
| as shipped before | 25.782 | describes the project |
| `--tools ""` alone | 31.589 | NO-CONTEXT |
| `--strict-mcp-config` alone | 24.732 | NO-CONTEXT |
| both together | 1.814 | NO-CONTEXT |

MCP server definitions and skills dominate the prompt; the two flags only work
in combination. `--bare` would be the cleanest switch but never reads OAuth
credentials ("Not logged in"), so it is unusable on a subscription login.

Verified after the change, through the shipped preset: 2.602 input tokens,
answer `NO-CONTEXT`, empty working directory.

### Changes

- Presets carry `--tools "" --strict-mcp-config --disable-slash-commands` and a
  new `isolate_cwd` flag; the adapter runs the subprocess in an empty temp dir
- Model IDs pinned and dated: `claude-opus-5`, `gemini-3.1-pro-preview`,
  `gpt-5.6`, `gpt-5.2-codex`, `mistral-large-latest`, `openai/gpt-oss-120b`
- New `antigravity` preset (`agy -p`), unverified, carries a caveat
- Presets that could not be exercised locally carry a `caveat` field that
  `evaluate` prints before the run: antigravity, codex, copilot, and gemini
  (for the tier retirement)
- `doctor` detects editor shims, and only suggests `compare` for caches that
  actually share documents
- Model substitution happens after argument splitting, so names with spaces
  ("Gemini 3.1 Pro (High)") survive
- 144 tests, all passing

### Corrections to earlier entries

The 2026-03-19 entry (First benchmark result) claims `claude -p` cannot run from inside Claude Code
because of a shared rate limit. That no longer holds: every CLI test this
session ran from inside Claude Code without hitting a limit.

### Open issues

- Subset selection and cache have drifted apart: `--subset 8` picks M106, M351,
  M408, while the Gemini cache holds M255, M114, M121S. There is no way to name
  documents explicitly, so cached results become unreachable once selection
  shifts. A `--documents M033,M174,...` flag would fix this and make published
  runs reproducible. Not implemented, needs a decision.
- `chunk_size=200` dates from an era of smaller context windows. With current
  models a larger chunk would cut the per-call overhead further.
- antigravity, codex and copilot presets are unverified.
- Claude comparison against Gemini 3.1 still missing.

## 2026-08-18 — Pinned document selection + chunk size measured

Follow-up to the same session: both open issues from the entry above were taken
on.

### Explicit document selection

`--documents M033,M174,...` selects exactly the named texts, for `evaluate` and
`compare`. Unknown IDs abort the run with a list of what was missing and
near-miss suggestions; skipping them silently would change what a published
number covers.

Three supporting mechanisms, because naming documents only helps if people
notice they should:

- every `--subset` run now prints the `--documents` line that repeats it exactly
- saved JSON results carry `document_ids`
- `compare` warns when models were scored on different documents and prints the
  `--documents` line for the shared set (`coverage_mismatch`)

The March Gemini cache is reachable again: `compare --models
gemini-3.1-pro-preview --documents M033,M174,M040,M255,M226,M021,M114,M121S`
reproduces 90,08 % over all 8 documents and 7.531 tokens, the exact figure from
the 2026-03-19 entry. Through `--subset 8` only 5 of those documents were still
reachable.

### Chunk size: measured, default kept

M021 (1.364 tokens), Claude Opus 5, retries disabled:

| chunk | calls | seconds | accuracy |
|---|---|---|---|
| 200 | 7 | 385,8 | 0,8981 |
| 500 | 3 | 365,1 | 0,8930 |
| 1364 (whole document) | 1 | 363,3 | 0,9135 |

M174 (423 tokens) showed the same direction: 0,9078 at chunk 200 versus 0,9125
in a single call.

Token usage per call, same model: chunk 200 costs 4.582 in / 3.505 out, chunk
500 costs 6.306 in / 10.649 out.

What this changes:

1. **Chunk size is a confounder, not a performance knob.** 1,5 accuracy points
   between the extremes. Models are only comparable at the same chunk size.
   The cache config hash already separates runs; `compare` now warns when
   cached results carry different hashes, which it previously accepted silently
   (`CachedAdapter` loads without hash filtering by design).
2. **Bigger chunks are not cheaper.** They save harness overhead on input but
   provoke much more reasoning on output, and output is the expensive half.
   Over the 8-document set at Opus 5 rates: $4,64 at chunk 200 against $5,36 at
   chunk 500. The premise behind the open issue was wrong.
3. **Wall-clock is flat**, so there is no speed argument either.

The default stays at 200, which also keeps the existing Gemini cache valid.
`--chunk-size` is now exposed on `evaluate` and `compare` for anyone who wants
to trade cost for the accuracy that longer context buys.

Side effect: per-call time scales with chunk size, so the CLI adapter's timeout
now does too (`max(300, chunk_size * 0.8)`). At chunk 1364 a call took 363 s,
which the previous fixed 300 s would have killed on every attempt.

### State

170 tests, all passing. ruff clean.

### Open issues

- antigravity, codex and copilot presets remain unverified (tools not installed).
- Claude has not yet been run over the 8 cached Gemini documents, so the
  head-to-head is still missing. The command is now unambiguous:
  `mhd-bench evaluate --adapter cli --preset claude --model claude-opus-5
  --documents M033,M174,M040,M255,M226,M021,M114,M121S`
- Whether the accuracy gain from whole-document chunks holds across models is
  untested. If it does, it is a finding for the paper rather than a setting.

## 2026-08-18 — Subscription access for GPT and Gemini

Question that started this: can GPT and Gemini be benchmarked through existing
subscriptions rather than API keys? For the project that matters beyond cost,
because colleagues without an API budget should be able to reproduce a run.

Answer: yes for both, through different tools than before.

### What was installed and what it needs

| Tool | Version | Auth | State |
|---|---|---|---|
| Codex CLI | 0.147.0 | ChatGPT plan login | flags verified, login expired |
| Copilot CLI | 1.0.80 | GitHub Copilot subscription | works end to end |
| Antigravity CLI (`agy`) | 1.1.14 | Google account | installed, login pending |

`~/.codex/auth.json` already held a ChatGPT login (`auth_mode: chatgpt`, no API
key) from 7 April, and `codex login status` reported "Logged in using ChatGPT".
The refresh token turned out to be spent (`refresh_token_reused`), so a fresh
`codex login` is needed. `agy` needs an interactive sign-in as well. Both are
browser flows, so they cannot be done from inside a session.

### Three findings from making the presets actually run

**Codex refuses an untrusted directory.** `isolate_cwd` runs every call in an
empty temp dir, which codex rejects with "Not inside a trusted directory".
`--skip-git-repo-check` fixes it. The isolation and the tool's own safety check
collide, and nothing about that is obvious from either side.

**npm wrappers on Windows truncate long prompts.** Through `copilot.CMD` the
Copilot CLI received only the first line of the tagging prompt and answered with
an echo of it; exit code 0, no error, unusable output. The identical call
through `node npm-loader.js` returned correct tags. cmd.exe mangles a long
multi-line argument passed through a batch wrapper. The adapter now unwraps
`.CMD`/`.BAT` launchers to a direct node call, but only where the prompt goes in
as an argument. This is the kind of failure that would have been read as "the
model can't do it".

**Copilot's `auto` picks the model itself.** It chose Claude Haiku 4.5. A run
labelled "Copilot" would have measured whatever Copilot felt like that day.
Available on this subscription: `claude-sonnet-4.5`, `claude-haiku-4.5`. GPT
names were rejected as unavailable, so GPT goes through codex, not copilot.

Smoke test through the preset: copilot with `claude-sonnet-4.5` tagged the
10-token probe correctly in 13,2 s.

### Also

`resolve_real_executable` now lives in `doctor.py` and is used by both `doctor`
and the CLI adapter, so neither can end up measuring the VS Code Copilot shim
that shadows the real CLI on PATH. `doctor` now reports all five CLIs as
available.

176 tests, all passing.

### Open

- `codex login` and `agy` sign-in, both interactive.
- Once those are done, the head-to-head can cover Claude, GPT and Gemini on the
  8 cached documents at zero marginal cost, all on subscriptions.

## 2026-08-18 — Correction: the model lists were guessed, so they were wrong

Both logins are in place, and that exposed a methodological error in the entry
above. The available models had been established by trying a handful of names
that seemed plausible and recording which ones failed. Two of the resulting
statements were false.

The trigger was Codex's own interface: it offered `gpt-5.6-terra` and
`gpt-5.6-sol`, while the entry above claims only `gpt-5.4` is available. The
earlier probe had tested `gpt-5.6`, `gpt-5.6-codex`, `gpt-5.4-codex` and
`gpt-5.2-codex`, all of which really are rejected, and concluded from four
misses that the family was unavailable. The tested names simply were not the
names the tool uses.

### Where the model lists actually come from

| Tool | Authoritative source |
|---|---|
| Antigravity | `agy models`, live from the account |
| Codex | `~/.codex/models_cache.json`, refreshed by the CLI from the account |
| Copilot | no listing command outside the TUI, so probe name by name |
| Claude | `--model` takes an alias (`opus`, `sonnet`, `fable`) or a full ID |

Codex on this ChatGPT plan (cache stamped 2026-08-18, client 0.147.0), in the
tool's own priority order: `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-5.6-luna`,
`gpt-5.5`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.3-codex-spark`. Sol, Terra and Luna
share a 272k context (872k maximum) and differ in default reasoning level, which
is a setting rather than part of the ID.

Copilot, probed one name at a time (an invalid name fails in about 3 s on the
flag check, a valid one runs the prompt, so a sweep is cheap): available are
`claude-sonnet-4.6`, `claude-sonnet-4.5`, `claude-haiku-4.5`, `gpt-5.4`,
`gpt-5.3-codex`, `gpt-5-mini`, `gemini-3.1-pro-preview`, `gemini-3.5-flash`.
Rejected: every `claude-opus` spelling, `gpt-5.6`, `gpt-5.5`, `gpt-4.1`,
`gemini-3-pro`, `gemini-3.1-pro`. So the claim "Copilot has Claude but no GPT"
was wrong in both directions: GPT-5.4 is there, Opus is not.

Antigravity, from `agy models`: `gemini-3.7-flash-{high,medium,low}`,
`gemini-3.6-flash-{high,medium,low}`, `gemini-3.5-flash-{high,medium,low}`,
`gemini-3.1-pro-{high,low}`, `claude-sonnet-4-6`, `claude-opus-4-6-thinking`,
`gpt-oss-120b-medium`. Pro ships high and low but no medium.

### Consequences

Preset defaults are now `gpt-5.6-sol` for codex and `claude-sonnet-4.6` for
copilot, replacing `gpt-5.4` and the unreproducible `auto`. Both were smoke
tested through the adapter on the 10-token probe and returned the expected tags:
codex in 5,7 s, copilot in 7,5 s.

Two things worth carrying into the paper:

- `gemini-3.1-pro-preview` is reachable through Copilot, which is the same model
  name as the March API run at 90,08 %. That is a free replication of an
  API-priced result, and a direct test of whether the harness moves the number.
- Claude Sonnet 4.6 is reachable through Copilot and through Antigravity. Same
  model, two harnesses: if the scores differ, the benchmark is measuring the
  harness, so the route belongs in the results table beside the model name.

The general lesson is cheap to state and was expensive to learn: a model name
that fails proves nothing about a model that exists. Read the list from the
tool, and re-read it before a publication run.

## 2026-08-18 — handoff

**Summary:** Five months of drift caught up with in one session. The benchmark
was tested against the tools as they exist today, then adapted: harness
isolation for the CLI presets, pinned document selection, chunk size measured as
a confounder, four subscription paths for Claude, GPT and Gemini verified end to
end, and the model IDs for every CLI read from the tools themselves after a
first round of guessed names produced two false findings. 176 tests green, ruff
clean, nothing benchmarked beyond 10-token probes.

**Phase:** Implementation. Infrastructure is ready for the head-to-head; no
comparative numbers were produced today.

### What changed

- **Harness isolation.** Presets carry `--tools "" --strict-mcp-config
  --disable-slash-commands` and run in an empty temp directory. Without both
  flags a `claude -p` call started in this repo read CLAUDE.md and could answer
  questions about the benchmark's own ground truth, at 25.782 instead of 1.814
  input tokens per chunk. Contamination and a factor of 14 in cost, both gone.
- **`--documents M033,M174,...`** for `evaluate` and `compare`, plus the
  supporting machinery: `--subset` prints the equivalent pinned line, saved JSON
  carries `document_ids`, `compare` warns when models were scored on different
  texts, and `doctor` only suggests comparisons over documents the caches share.
- **`--chunk-size`** exposed, and measured on M021: 0,8981 at chunk 200 against
  0,9135 in a single 1364-token call. Chunk size is a confounder, not a knob,
  and bigger chunks are not cheaper either (more reasoning output).
- **Four subscription routes verified**, no API key needed: `claude` with
  `claude-opus-5`, `codex` with `gpt-5.6-sol`, `antigravity` with
  `gemini-3.1-pro-high`, `copilot` with `claude-sonnet-4.6`. All four returned
  identical correct tags on the 10-token probe.
- **Model IDs read from the tools**, not guessed. Full per-tool lists and their
  sources are in ARCHITECTURE.md and in the correction entry above.
- **Two silent-failure fixes:** npm `.CMD` wrappers on Windows truncate a long
  multi-line prompt argument, so the adapter unwraps them to a direct node call;
  and the VS Code Copilot shim that shadows the real CLI on PATH is now skipped
  by `resolve_real_executable`.

### Open issues

- **No head-to-head yet.** The March Gemini result (90,08 % over 8 documents) is
  still the only real number. Claude covers 1 of those 8 documents. The run is
  prepared and costs nothing beyond quota:
  `mhd-bench evaluate corpus/ --adapter cli --preset <p> --model <m>
  --documents M033,M174,M040,M255,M226,M021,M114,M121S`
- **Route as a variable.** Claude Sonnet 4.6 is reachable via Copilot and via
  Antigravity, Gemini 3.1 Pro Preview via Copilot and via the Gemini API. Worth
  one deliberate comparison before publishing, because a difference there is the
  harness, not the model.
- **Chunk size across models** is untested. If the whole-document gain holds for
  every model, it is a finding for the paper rather than a setting.
- Gemini CLI stays consumer-dead since 2026-06-18 (`IneligibleTierError`).
- Older items unchanged: KO* still excluded, inter-annotator consistency in ReM
  unchecked, RESEARCH.md citations unverified, edition matching deferred to
  Michael's HiWi.

### Next steps

1. Run the four subscription models on the 8 pinned documents, same
   `--chunk-size`, and record the route beside each model name.
2. Compare, and check whether the Gemini API number replicates through Copilot.
3. Only then touch the paper table.

**Git:** committed and pushed to main on 2026-08-18.

---

## 2026-12-18: The December head-to-head, recomputed and audited

**Summary:** Twelve complete runs over the eight pinned documents existed in the
gitignored `results/` folder, and their evaluation existed only in a paper
draft. This entry puts both into the repository: the predictions are frozen
under `runs/paper-2026-12/`, and the accuracy, significance and VEX numbers
below are recomputed from them by code that is tested here. The other numbers
name the script or file they come from. Four method gaps were closed (clustered significance
tests, the VEX question, run metadata, CLI isolation), and two of them turned
up findings that limit what the twelve runs show. 301 tests green, ruff clean.

**Phase:** Evaluation. No new model run was made today.

### The runs (made 2026-12-17, one of them 2026-03-19)

Eight documents, 7,531 evaluable tokens, 756 ReM sentences. Accuracy with the
Wilson interval over tokens and a bootstrap interval that resamples whole
sentences within each document (10,000 resamples, seed 20261218).

| Run | Chunk | Route | Correct | Acc % | Wilson 95 % | Sentence bootstrap 95 % |
|---|---:|---|---:|---:|---|---|
| `gemini-4-carbon-low-c2000` | 2000 | antigravity | 6963 | 92.46 | 91.84 to 93.03 | 91.85 to 93.07 |
| `gemini-4-neon-medium-c2000` | 2000 | antigravity | 6942 | 92.18 | 91.55 to 92.76 | 91.51 to 92.83 |
| `gemini-4-neon-medium` | 200 | antigravity | 6935 | 92.09 | 91.45 to 92.67 | 91.44 to 92.73 |
| `gemini-4-carbon-low` | 200 | antigravity | 6929 | 92.01 | 91.37 to 92.60 | 91.36 to 92.65 |
| `gpt-6.3-astra-c2000` | 2000 | codex | 6919 | 91.87 | 91.23 to 92.47 | 91.21 to 92.52 |
| `gemini-4-neon-low` | 200 | antigravity | 6909 | 91.74 | 91.10 to 92.34 | 91.08 to 92.40 |
| `gpt-6.3-astra` | 200 | codex | 6875 | 91.29 | 90.63 to 91.91 | 90.61 to 91.97 |
| `claude-fable-5-2` | 200 | claude | 6865 | 91.16 | 90.49 to 91.78 | 90.48 to 91.85 |
| `gpt-6.2-sol` | 200 | codex | 6827 | 90.65 | 89.97 to 91.29 | 89.96 to 91.34 |
| `gemini-4-hydrogen-low` | 200 | antigravity | 6824 | 90.61 | 89.93 to 91.25 | 89.92 to 91.31 |
| `gemini-3.1-pro-preview` | 200 | not recorded | 6784 | 90.08 | 89.39 to 90.74 | 89.32 to 90.83 |
| `claude-opus-5-5-high` | 200 | antigravity | 6777 | 89.99 | 89.29 to 90.65 | 89.26 to 90.71 |

The twelve accuracies equal Table 2 of the paper draft
(`mhdbdb-tei-only/publications/PAPER-MHD-POS-BENCHMARK-2026.md`), which was
computed in a separate session with code that is not in this repository. The
route column is taken from that draft: nothing here logged it. Chunk 200 and
chunk 2000 are different experiments and belong in separate tables. They share
one table above only to list the runs.

Not logged in this repository: runtimes, retries, timeouts and CLI versions of
these runs, the reasoning effort of the three GPT runs (the Codex user config,
last changed on 2026-12-16, sets `medium`, and the preset set nothing), and the
route and temperature of the March Gemini run. The paper draft gives runtimes
and timeouts. Like the routes they come from the session that made the runs
and cannot be checked here. Every configuration was
run once, so there is no measure of run-to-run variation.

### Significance: what holds

`mhd-bench compare --stats` tests each pair at three levels. Tokens: exact
McNemar. Sentences: a paired cluster bootstrap that resamples sentences within
documents. Documents: the per-document differences with an exact sign-flip
test, which with eight documents cannot go below p = 0.0078 and therefore
describes consistency instead of carrying a correction. Holm-Bonferroni is
applied within families fixed by the design: all pairs at chunk 200 (36), all
pairs at chunk 2000 (3), and the same model at chunk 2000 against chunk 200
(3). The other 24 of 66 possible pairs cross configurations and are not tested.

| Family | Pairs | McNemar p < 0.05, uncorrected | Holm, tokens | Holm, tokens and sentences |
|---|---:|---:|---:|---:|
| Chunk 200 | 36 | 31 | 23 | 22 |
| Chunk 2000 | 3 | 1 | 1 | 1 |
| Chunk 2000 vs 200, same model | 3 | 2 | 2 | 2 |

Read the chunk-200 family as three tiers with soft edges. The three Gemini 4
runs `neon-medium`, `carbon-low` and `neon-low` cannot be told apart from each
other. `gpt-6.3-astra` and `claude-fable-5-2` cannot be told apart from each
other (+0.13 points, p = 0.54) and both sit below `neon-medium` and
`carbon-low`. `gpt-6.2-sol`, `gemini-4-hydrogen-low`, `gemini-3.1-pro-preview`
and `claude-opus-5-5-high` form the lower group, within which no difference
survives the correction. Nine of the 31 uncorrected "significant" pairs do not
hold. The uncorrected p-values agree with Table 3 of the draft where both exist
(`neon-medium` vs `carbon-low` 0.695, `carbon-low` vs `neon-low` 0.147,
`neon-medium` vs `neon-low` 0.0157).

Chunk size: the whole-document gain holds for `gpt-6.3-astra` (+0.58 points)
and `gemini-4-carbon-low` (+0.45) and not for `gemini-4-neon-medium` (+0.09,
p = 0.57). At chunk 2000 only `carbon-low` over `astra` holds.

The document level qualifies several token-level results. `gpt-6.2-sol` beats
`claude-opus-5-5-high` on 7 of 8 documents and still has a sign-flip p of 1.00,
because the one remaining document outweighs the other seven. With eight texts
of 94 to 1,619 tokens, one text can carry or cancel a difference.

Repeating all of it without the auxiliary tokens (`--gold va-excluded`, 7,221
tokens) changes one verdict: 22 instead of 23 pairs survive Holm at token level
in the chunk-200 family, and 22 hold at both levels, as before.

### The VEX question, measured instead of bounded

ReM tags every form of *haben*, *sîn/wësen* and *wërden* as `VA*`, whatever it
does in the sentence. The mapping sends all of them to VEX. The MHDBDB
guideline, which is in the prompt, wants VEX only with a past participle and
VRB for copula and full verb. The draft handled this with an upper bound that
credits every such disagreement to the model (95.31 % for the best run).

`mhd-bench vex-audit` replaces the bound with a classification. The parser now
reads ReM's sentence and clause boundaries (`<punc>`, after Klein and Dipper
2016, section 6), so the question "is there a past participle in this
sentence" can be asked. The eight documents have 310 `VA*` tokens and 97 past
participles.

| Reading of the 310 `VA*` tokens | VRB | VEX | Open |
|---|---:|---:|---:|
| Rule A: each participle claims the nearest `VA*` of its sentence, same clause preferred | 216 | 90 | 4 |
| Rule B: any participle in the sentence | 189 | 118 | 3 |

"Open" are constructions the guideline has to decide, such as a participle
used as predicative adjective or *wërden* with an infinitive. They count
neither way. The two rules disagree on 28 tokens, which is the list to check
by hand first.

Every run tags 215 to 219 of the 310 as VRB. Under rule A, 206 to 211 of those
fall on copula and full-verb uses and 2 to 8 on real auxiliaries. So the VEX
"errors" are almost entirely the guideline conflict, and the models separate
the two uses about as rule A does.

| Run | Raw (7,531) | `VA*` excluded (7,221) | Rule A (7,527) | Rule B (7,528) | Upper bound (7,531) |
|---|---:|---:|---:|---:|---:|
| `gemini-4-carbon-low-c2000` | 92.46 | 95.11 | 95.20 | 94.85 | 95.31 |
| `gemini-4-neon-medium` | 92.09 | 94.72 | 94.83 | 94.47 | 94.94 |
| `gpt-6.3-astra` | 91.29 | 93.95 | 93.99 | 93.64 | 94.18 |
| `claude-fable-5-2` | 91.16 | 93.84 | 93.90 | 93.54 | 94.06 |
| `claude-opus-5-5-high` | 89.99 | 92.60 | 92.68 | 92.32 | 92.86 |

All twelve rows are in `docs/analysis/2026-12-18/vex-audit.json`. The honest
single number is the one without the `VA*` tokens, because it assumes nothing.
Rules A and B are a heuristic, not gold: do not rank or test on them. A blind
annotation sheet for the 310 tokens can be written with `--sheet`, and hand
labels come back in through `--manual-labels`.

### Isolation: only one of the three routes is isolated

`scripts/probe_isolation.py` asks each CLI, through its preset, three things:
does an instruction file in the working directory reach the model, does the
user's own instruction file reach it, and can the model write a file. Each CLI
also runs a control without isolation flags, and all nine control probes hit.
For `codex` the preset had no such flags, so control and preset were the same
command.

| Preset as shipped on 2026-12-17, CLI version of 2026-12-18 | Project file | User instructions | Can write files |
|---|---|---|---|
| `claude` (Claude Code 2.1.352) | no | no | no |
| `codex` (codex-cli 0.178.0) | yes | yes | yes |
| `antigravity` (agy 1.6.0) | yes | yes | yes |

Ten of the twelve runs went through `codex` or `antigravity`, according to the
draft. With the CLI versions of 2026-12-18, calls through these presets carry
the user's global instruction file and have tools. The CLI versions of
2026-12-17 were not logged, so for the runs themselves this is an inference
from the next day's probe, not a measurement. The working directory was empty,
so no project file was read, but that rested on the empty directory and on no
flag. This does not show that any score moved. It shows that those ten runs
cannot be taken as the clean zero-shot calls the `claude` run is, and the gap
between `claude-fable-5-2` (isolated) and the others mixes model, wrapper and
whatever the user instructions did.

What could be fixed: `codex` now runs with `--ignore-user-config
--ignore-rules`, after which the write probe fails. It still loads `AGENTS.md`.
`agy` has no flag for any of it: `--mode plan --sandbox` changed nothing and
`--settings` rejects a `context` key. Token overhead is known for `claude` only
(702 to 741 input tokens against 58,452 and more in the control), since the
other two print no usage in this mode. Result file:
`docs/isolation-probe-2026-12-18.json`. `agy` updated itself on the morning of
the probe, so its version on the day of the runs is unknown.

### Truncated word forms

The parser takes the first `<tok_dipl>` of a token as its diplomatic form. A
word broken across a line has several, so the models were sent `heili` for
`heiligo`. `scripts/truncated_forms.py` counts 235 such tokens among the 7,531
(3.12 %). On them the runs score 64.26 to 81.70 %, on the other 7,296 tokens
90.80 to 92.80 %. The spread between runs is far wider on the truncated forms
(17 points) than on the rest (2 points), so part of the measured difference
between models is how well each guesses a word from its first syllables.

The parser is not changed here. The twelve runs were made with these inputs,
and a fix is a new input condition that needs new runs. Until then every
accuracy above is a lower estimate, and the draft's phrase "diplomatic surface
form" is not accurate for 3 % of the tokens.

### Reproduce

`bash scripts/reproduce_paper_2026_12.sh <cora-xml-dir>` recomputes the three
result files in `docs/analysis/2026-12-18/` from the frozen runs without
calling a model. The truncated-form numbers come from
`scripts/truncated_forms.py`, the isolation table from
`scripts/probe_isolation.py`, which calls the three CLIs. New runs write a
`run_metadata.json` next to their predictions (CLI version, route, command
template, times, retry and timeout counters). A CLI run now refuses a cache
that was made with another command or call setup (flags, empty working
directory, prompt delivery), so a hardened preset cannot hand out the
predictions of the old one: give each experiment its own `--cache-dir`.

### Open

- **Hand labels for the 310 `VA*` tokens** (Katharina). Until then the VEX
  split is a heuristic and the number to quote is the one without `VA*`.
- **Re-run under clean conditions**: full diplomatic forms, isolated routes
  where they exist, metadata logged, and repeats to measure run-to-run
  variation. Routes that cannot be isolated should be reached through an API
  instead.
- **Three single-document caches are byte-identical** (`gemini-4-carbon-high`,
  `gemini-4-carbon-medium`, `gemini-4-neon-high`, M033 only). They are not part
  of the twelve runs. Identical output from three configurations needs an
  explanation before any of them is cited.
- **The eight documents are not a designed sample.** They are what the March
  run completed out of a `--subset 10` draw. The two longest texts dropped out,
  and no document is longer than 1,775 tokens.
- **Macro-F1 averages over the union of gold and predicted labels**, so a
  tagger that invents a seventeenth tag changes the denominator. Not touched
  today.
- Older items unchanged: KO* still excluded, inter-annotator consistency in ReM
  unchecked, RESEARCH.md citations unverified, edition matching deferred.

---

## 2026-12-18: Wave 2, the re-run with whole word forms

**Summary:** The parser now sends the whole word where a word is broken across
a line, and all runs were made again on the eight pinned documents: eight
configurations at chunk size 200, five on the full text, three repetitions of
two of them, the same model by two routes, and one local model. Every run has a
`run_metadata.json`. The runs are frozen under `runs/v2-2026-12/`, and every
number below is recomputed from them by `scripts/reproduce_v2_2026_12.sh`.
The December runs under `runs/paper-2026-12/` are unchanged. The short version:
all scores rise, the five best configurations can no longer be told apart, and
a paired test between two runs of one model already reaches p = 0.0046.
397 tests green, ruff clean.

**Phase:** Evaluation, with new model runs.

### What changed in the code

- **Parser, input form version 2.** `form_diplomatic` joins all `<tok_dipl>`
  parts of a token and drops the line break mark `⸗` at a seam. Reasoning in
  [CORA-XML-FORMAT.md](CORA-XML-FORMAT.md). `scripts/truncated_forms.py`
  reports 0 of 7,531 truncated forms, against 235 under version 1. The config
  hash includes the form version and the user prompt template, so no December
  prediction can be replayed as a new run.
- **`evaluate --repeats N`** writes complete runs to `<cache-dir>/rep-1..N/` and
  prints the variance. `mhd-bench repeats` recomputes it from stored runs.
- **`--reasoning-effort`** pins the level for `codex` (`-c
  model_reasoning_effort=`) and `claude` (`--effort`). It is part of the cache
  identity and stored under `decoding` in `run_metadata.json`. `antigravity`
  carries the level in the model ID.
- **`--split-on-mismatch`** (API adapter): a chunk that still returns the wrong
  number of tags after the retries is halved and sent again, down to single
  words. No tag is invented. Needed for the local model.
- **`mhd-bench consensus`** and **`mhd-bench delta`** compare two cached runs
  without a model call. `delta` splits the tokens into those truncated under
  form version 1 and the rest.
- A model name with a colon (`qwen2.5:14b`) gets a portable cache directory.

### The runs (all made 2026-12-18)

Eight documents, 7,531 evaluable tokens, 756 ReM sentences. Wilson interval over
tokens. "No VA" leaves out the 310 auxiliary tokens (7,221 tokens). Time is the
wall time of the model calls from `run_metadata.json`, without parsing. No run
had a timeout. Source: `stats-c200-raw.json`, `stats-c200-va-excluded.json` and
the two `c2000` files in `docs/analysis/v2-2026-12/`.

Chunk size 200 (42 calls per run):

| Run | Route | Accuracy | Wilson 95 % | No VA | Macro-F1 | Time |
|---|---|---:|---|---:|---:|---:|
| `claude-fable-5-2` | claude | 92.55 % (6,970) | 91.94 to 93.12 | 95.22 % | 0.8848 | 19.1 min |
| `gemini-4-carbon-low` | antigravity | 92.54 % (6,969) | 91.92 to 93.11 | 95.21 % | 0.8847 | 13.8 min |
| `gemini-4-neon-medium` | antigravity | 92.47 % (6,964) | 91.85 to 93.05 | 95.13 % | 0.8918 | 51.2 min |
| `gemini-4-neon-low` | antigravity | 92.46 % (6,963) | 91.84 to 93.03 | 95.11 % | 0.8833 | 19.8 min |
| `gpt-6.3-astra` | codex, medium | 92.34 % (6,954) | 91.72 to 92.92 | 94.99 % | 0.8820 | 17.0 min |
| `gpt-6.2-sol` | codex, medium | 91.90 % (6,921) | 91.26 to 92.50 | 94.53 % | 0.8781 | 35.9 min |
| `claude-opus-5-5` | claude, high | 91.89 % (6,920) | 91.25 to 92.48 | 94.52 % | 0.8769 | 14.3 min |
| `claude-opus-5-5-high` | antigravity | 91.34 % (6,879) | 90.69 to 91.96 | 93.96 % | 0.8725 | 20.0 min |

Full text (`--chunk-size 2000`, 8 calls per run). For the two repeated models
the row is the first of three repetitions:

| Run | Route | Accuracy | Wilson 95 % | No VA | Macro-F1 | Time |
|---|---|---:|---|---:|---:|---:|
| `gemini-4-neon-medium` | antigravity | 92.91 % (6,997) | 92.31 to 93.47 | 95.60 % | 0.8924 | 19.7 min |
| `claude-fable-5-2` | claude | 92.84 % (6,992) | 92.24 to 93.40 | 95.53 % | 0.8874 | 15.2 min |
| `gemini-4-carbon-low` | antigravity | 92.60 % (6,974) | 91.99 to 93.17 | 95.28 % | 0.8901 | 3.8 min |
| `gpt-6.3-astra` | codex, medium | 92.50 % (6,966) | 91.88 to 93.07 | 95.18 % | 0.8863 | 9.2 min |
| `claude-opus-5-5` | claude, high | 92.29 % (6,950) | 91.66 to 92.87 | 94.93 % | 0.8837 | 11.3 min |

Notes on the tables:

- The first attempt of `gemini-4-neon-medium` at chunk 200 failed after 5 calls
  with `RESOURCE_EXHAUSTED` (weekly quota of the subscription). It is kept as a
  failed run in the metadata. The completed run started after the reset and
  took M033 from the cache of the failed attempt, so it made 41 calls, and its
  time covers seven of the eight documents.
- `claude-opus-5-5-high` on the full text through `antigravity` failed on the
  quota for third-party models and is not part of the frozen runs.
- `gemini-4-hydrogen-low` was not run again.
- The times mix model time and waiting at the provider. `gemini-4-carbon-low`
  needed 3.8, 10.8 and 3.8 minutes for the same eight calls.
- `claude-fable-5-2` ran without a pinned level (model default), `claude-opus-5-5`
  with `--effort high` to match the Antigravity ID. A smoke run on M033 gave the
  same score with and without the flag, so that the flag changes the reasoning
  is accepted by the CLI but not measured.

### Run-to-run variance

Three complete full-text runs each (`repeats-*.json`):

| Model | Run 1 | Run 2 | Run 3 | Mean | Range | Same tag in all three |
|---|---:|---:|---:|---:|---:|---|
| `claude-fable-5-2` | 92.84 % | 92.95 % | 92.78 % | 92.86 % | 0.17 pp | 7,430 of 7,531 (98.66 %) |
| `gemini-4-carbon-low` | 92.60 % | 92.83 % | 93.02 % | 92.82 % | 0.41 pp | 7,358 of 7,531 (97.70 %) |

Two runs of the same model differ on 61 to 72 tokens for `claude-fable-5-2` and
on 100 to 138 tokens for `gemini-4-carbon-low`. The paired test that compares
two models, applied to two runs of one model (`delta-repeats-*.json`, exact
McNemar, uncorrected):

| Pair | `claude-fable-5-2` | `gemini-4-carbon-low` |
|---|---|---|
| run 1 against 2 | +0.11 pp, p 0.32 | +0.23 pp, p 0.097 |
| run 1 against 3 | -0.07 pp, p 0.60 | +0.41 pp, p 0.0046 |
| run 2 against 3 | -0.17 pp, p 0.11 | +0.19 pp, p 0.17 |

**So a raw p of 0.005 and a difference of 0.4 points occur between two runs of
the same model.** The paired tests treat the two outputs as fixed. They say
that these two outputs differ, not that the two models do. With one run per
configuration, a difference between models below about half a point cannot be
separated from run-to-run variation. Three runs of two models are a small
basis for that threshold.

### Significance: what holds

`compare --stats` groups runs by config hash. The `claude` preset passes the
system prompt by flag and the other presets embed it, so the two Claude Code
runs form a group of their own. All pairs between the groups were named as
contrasts, and `scripts/holm_all_pairs.py` then corrects over all pairs of a
chunk size as one family. That is stricter than the three families of the
command, and it is the result quoted here (`holm-all-pairs-*.txt`).

- **Chunk 200, 28 pairs: 9 hold** at token and sentence level. Five of them are
  the five best runs each against `claude-opus-5-5-high` (1.00 to 1.21 pp). The
  other four: `claude-fable-5-2` over `claude-opus-5-5` (0.66 pp) and over
  `gpt-6.2-sol` (0.65 pp), `gemini-4-neon-low` and `gemini-4-carbon-low` over
  `claude-opus-5-5` (0.57 and 0.65 pp).
- **None of the 10 pairs among the five best runs holds** (`claude-fable-5-2`,
  `gemini-4-carbon-low`, `gemini-4-neon-medium`, `gemini-4-neon-low`,
  `gpt-6.3-astra`). Their differences are 0.01 to 0.21 pp, the smallest raw p
  is 0.24.
- **Full text, 10 pairs: 3 hold.** `gemini-4-neon-medium` over `claude-opus-5-5`
  (0.62 pp), `claude-fable-5-2` over `claude-opus-5-5` (0.56 pp), and
  `gemini-4-neon-medium` over `gpt-6.3-astra` (0.41 pp, raw p 0.0039). The
  third has the size of the difference between two runs of `gemini-4-carbon-low`.
- Without the auxiliary tokens the same 9 and the same 3 pairs hold.

Read with the variance section: the ranking among the five best is not
established, and neither is the December order with Gemini 4 ahead of GPT and
Claude.

### Before and after the parser fix

Same model and chunk size, December run against new run (`delta-parser-*.json`).
The 235 tokens are those sent truncated under form version 1.

| Model, chunk | All 7,531 | On the 235 | On the other 7,296 |
|---|---|---|---|
| `claude-fable-5-2`, 200 | 91.16 to 92.55 (+1.39) | 70.64 to 91.06 | 91.82 to 92.60 (+0.78) |
| `claude-opus-5-5-high`, 200 | 89.99 to 91.34 (+1.35) | 64.68 to 91.49 | 90.80 to 91.34 (+0.53) |
| `gpt-6.2-sol`, 200 | 90.65 to 91.90 (+1.25) | 68.94 to 90.21 | 91.35 to 91.95 (+0.60) |
| `gpt-6.3-astra`, 200 | 91.29 to 92.34 (+1.05) | 67.23 to 91.49 | 92.06 to 92.37 (+0.30) |
| `gemini-4-neon-low`, 200 | 91.74 to 92.46 (+0.72) | 73.19 to 91.49 | 92.34 to 92.49 (+0.15) |
| `gemini-4-carbon-low`, 200 | 92.01 to 92.54 (+0.53) | 79.15 to 92.34 | 92.42 to 92.54 (+0.12) |
| `gemini-4-neon-medium`, 200 | 92.09 to 92.47 (+0.39) | 77.87 to 92.34 | 92.54 to 92.48 (-0.07) |
| `gpt-6.3-astra`, full text | 91.87 to 92.50 (+0.62) | 78.72 to 94.47 | 92.30 to 92.43 (+0.14) |
| `gemini-4-neon-medium`, full text | 92.18 to 92.91 (+0.73) | 81.28 to 93.19 | 92.53 to 92.90 (+0.37) |
| `gemini-4-carbon-low`, full text | 92.46 to 92.60 (+0.15) | 81.70 to 94.04 | 92.80 to 92.56 (-0.25) |

- On the 235 tokens every run now scores 90 to 94 %, like on the rest. In
  December the runs spread over 14.5 points there at chunk 200 (64.68 to
  79.15 %), now over 2.1.
- The spread of the seven chunk-200 runs over all tokens shrinks from 2.10 to
  1.21 points. The truncated forms had hit the models unequally, and part of
  the December ranking was that.
- The rest column is not zero and not all of it is the parser: it also holds
  the run-to-run variation, and for the Claude Code and `codex` rows a change of
  setup (`codex` now runs with `--ignore-user-config --ignore-rules` and a
  pinned level, the Claude Code version may differ). The fix cannot be isolated
  from those.

### Chunk 200 against the full text

Same model, new runs (`delta-chunk.json`, McNemar uncorrected):

| Model | Chunk 200 | Full text | Diff | p |
|---|---:|---:|---:|---:|
| `gemini-4-neon-medium` | 92.47 % | 92.91 % | +0.44 pp | 0.0012 |
| `claude-opus-5-5` | 91.89 % | 92.29 % | +0.40 pp | 0.013 |
| `claude-fable-5-2` | 92.55 % | 92.84 % | +0.29 pp | 0.018 |
| `gpt-6.3-astra` | 92.34 % | 92.50 % | +0.16 pp | 0.33 |
| `gemini-4-carbon-low` | 92.54 % | 92.60 % | +0.07 pp | 0.75 |

All five gain, by 0.27 points on average. In December the gain of
`gpt-6.3-astra` was 0.58 points (44 tokens), and 27 of those 44 tokens came
from the 235 truncated ones (67.23 to 78.72 % there, 92.06 to 92.30 % on the
other 7,296). With whole word
forms it is 0.16. The direction is the same for all five models. Only the gain
of `gemini-4-neon-medium` (0.44 pp) is larger than the run-to-run range of
`gemini-4-carbon-low` (0.41 pp), and by little.

### The same model by two routes

`claude-opus-5-5` at chunk 200, once through Antigravity (`claude-opus-5-5-high`)
and once through Claude Code with `--effort high` (`delta-route-opus.json`):
91.34 % against 91.89 %, +0.54 pp for Claude Code, 214 tokens tagged differently
(118 won, 77 lost, 19 wrong to another wrong tag), raw p 0.0041. As one of the
28 pairs it does not hold after Holm (0.061 at token level). The routes differ
in more than one thing: Claude Code is isolated and Antigravity loads the user's
global instruction file, and whether `--effort high` equals the `-high` of the
Antigravity ID is not known. The difference of 0.54 pp is larger than the
largest one measured between two runs of one model (0.41 pp), but that range
comes from three runs each of two other models, and there is one run per route
here. A route effect is neither shown nor excluded.

### VEX

The auxiliary conflict is untouched by the parser fix (`vex-audit-c200.json`,
`vex-audit-c2000.json`). Every run tags 212 to 216 of the 310 `VA*` tokens as
VRB. That is 33 to 40 % of the errors of a run (216 of 534 for
`gemini-4-neon-medium` on the full text). Under the two heuristic rules the
best run reaches 95.68 % (rule A) and 95.32 % (rule B), against 95.60 % without
the `VA*` tokens. The hand labels are still open.

### Agreement of two model families

Full text, `consensus-carbon-astra.json`: `gemini-4-carbon-low` and
`gpt-6.3-astra` give the same tag on 7,344 of 7,531 tokens (97.52 %). In
consensus 6,893 are right (93.86 % of 7,344) and 451 wrong, 213 of those VEX to
VRB. They differ on 187 tokens (2.48 %): only Gemini right 81, only GPT right
73, both wrong 33. In December the same pair agreed on 7,352 tokens and
differed on 179 (99, 55, 25).

`gemini-4-neon-medium` and `claude-fable-5-2` (`consensus-neon-fable.json`)
agree on 7,393 tokens (98.17 %), 6,940 right, and differ on 138: 57, 52, 29.
For comparison, two runs of `gemini-4-carbon-low` agree on 98.17 to 98.67 % of
the tokens, two runs of `claude-fable-5-2` on 99.04 to 99.19 %. Two families
agree with each other about as much as `gemini-4-carbon-low` agrees with itself.

### A local model

`qwen2.5:14b` through Ollama 0.40.4 on a laptop GPU with 8 GB: 62.65 % (4,718 of
7,531), Macro-F1 0.5654, 99.7 minutes, 520 calls. Not comparable with the rows
above without these three notes: chunk size 20 instead of 200, because the
model loses count on longer lists with its context of 4,096 tokens. 34 times
a span still returned the wrong number of tags after three attempts and was
halved by `--split-on-mismatch`. The 381 chunks were so tagged as 415 spans.
The metadata counts 449 spans sent (`chunks_total`: the 415 and the 34 that
failed, which are also `failed_chunks`). Temperature 0 through the
API, no harness.

A first attempt without `--split-on-mismatch` aborted in the second document
(`Expected 20 tags, got 19`). It is in the metadata as a failed run, and its
M033 line is still the first line of the frozen `predictions.jsonl`, under
another config hash. The cache reads the last line of a document, so the score
is that of the complete run. The two M033 lines differ in 3 of 94 tags.

### Corrections to earlier entries

- **`codex` does report token usage**, with `codex exec --json`. The entry above
  says the other two CLIs print no usage. Measured today: 13,558 to 14,327
  input tokens for a one-sentence question, which is the harness overhead of
  that route.
- **The three byte-identical single-document caches are explained.** On M033
  (94 tokens) 18 of the frozen runs give the same 94 tags: the December runs of
  Gemini 4 Carbon and Neon, and today's Carbon, Neon and `claude-fable-5-2`
  runs. The other 14 run files differ from them. The short text leaves
  little room to differ. It is no sign that a reasoning level did not arrive.
- **The December GPT runs used reasoning level `medium`** from the user config,
  unrecorded. Today's runs pin `medium` by flag.

### Isolation

Unchanged from the probe of this morning: of the three routes only `claude` is
isolated. `codex` and `antigravity` load the user's global instruction file. So
4 of the 13 runs in the two tables are isolated (the Claude Code runs), and
9 are not. The probe was not repeated after the runs.

### Reproduce

```bash
bash scripts/reproduce_v2_2026_12.sh <path-to-ReM-cora-xml>
```

Writes `docs/analysis/v2-2026-12/`: `stats-c{200,2000}-{raw,va-excluded}.json`,
`holm-all-pairs-*.txt`, `vex-audit-c*.json`, `delta-*.json`, `consensus-*.json`,
`repeats-*.json`, `local-qwen.json`, and `review-sets.json` for the entry
below. No model is called.

### Open

- **One run per configuration** outside the two repeated models. The variance
  result says that this is too little to rank the five best.
- **Variance at chunk 200** is not measured, only on the full text.
- **Hand labels for the 310 `VA*` tokens** (Katharina), unchanged.
- **`antigravity` and `codex` cannot be isolated** by flag. An API route would
  be the clean comparison.
- **`compare --stats` splits runs that differ only in prompt delivery** into
  separate Holm families. `holm_all_pairs.py` works around it. Whether the
  command should offer one family is undecided.
- **The API adapter has no `command_hash`**, and the sign-flip test is
  unweighted. Both raised in the review of wave 1.
- The eight documents are still not a designed sample.

## 2026-12-18: What a dissent list finds

Question from the blog post: does the list of tokens on which two model
families differ find more errors than the list of tokens on which repeated
runs of one model differ? Computed from the frozen full-text runs, no model
call (`scripts/review_sets.py`, output in
`docs/analysis/v2-2026-12/review-sets.json`).

A list is scored against one reference run, the run somebody would correct
with it. Hit rate is the share of the list on which the reference run is
wrong. Catch rate is the share of all errors of the reference run that are on
the list. An error is a tag that differs from the mapped gold tag, not a
hand-checked one.

Reference `gemini-4-carbon-low` run 1 (557 errors in 7,531 tokens, without the
310 `VA*` tokens 341 in 7,221):

| List | Runs | Tokens | Hit rate | Catch rate | No VA: tokens | Hit rate | Catch rate |
|---|---|---|---|---|---|---|---|
| against `gpt-6.3-astra` | 2 | 187 | 106 (56.68 %) | 19.03 % | 182 | 103 (56.59 %) | 30.21 % |
| against its run 2 | 2 | 117 | 79 (67.52 %) | 14.18 % | 114 | 76 (66.67 %) | 22.29 % |
| its runs 1 to 3 | 3 | 173 | 114 (65.90 %) | 20.47 % | 169 | 111 (65.68 %) | 32.55 % |

Reference `claude-fable-5-2` run 1 (539 errors in 7,531 tokens, without `VA*`
323 in 7,221):

| List | Runs | Tokens | Hit rate | Catch rate | No VA: tokens | Hit rate | Catch rate |
|---|---|---|---|---|---|---|---|
| against `gemini-4-neon-medium` | 2 | 138 | 86 (62.32 %) | 15.96 % | 137 | 85 (62.04 %) | 26.32 % |
| against its run 2 | 2 | 61 | 40 (65.57 %) | 7.42 % | 60 | 39 (65.00 %) | 12.07 % |
| its runs 1 to 3 | 3 | 101 | 55 (54.46 %) | 10.20 % | 100 | 54 (54.00 %) | 16.72 % |

Scored against the other member of the pair, the two-family lists give 114 of
187 for `gpt-6.3-astra` (catch rate 20.18 % of 565 errors) and 81 of 138 for
`gemini-4-neon-medium` (15.17 % of 534).

Reading:

- **Per token checked the lists are about equally good.** On all six lists the
  reference run is wrong on 54 to 68 % of the tokens. A list of the same size
  drawn at random would hit 7.2 to 7.4 %, the error rate of the run. The
  two-family lists are not the better ones here (56.68 and 62.32 %).
- **For one additional run, the second family finds more errors than a second
  run of the same model:** 106 against 79 for `gemini-4-carbon-low`, 86 against
  40 for `claude-fable-5-2`. The list is longer, because two families differ
  more often than two runs of one model.
- **A third run of the same model closes the gap for `gemini-4-carbon-low`**
  (114 errors on 173 tokens) and not for `claude-fable-5-2` (55 on 101), whose
  runs differ less.
- **Most errors are on no list.** The best list catches 20.47 % of the errors
  of its reference run, without the `VA*` tokens 32.55 %. The rest are errors
  that all runs of the list share. The auxiliary tokens are almost never
  disputed (5, 3 and 4 of the 310 on the three `gemini-4-carbon-low` lists, 1
  on each `claude-fable-5-2` list).

Limits: one pair of runs per family list and three runs per model, on eight
documents. The differences between hit rates are not tested. Whether a
disputed token is a philological error or a debatable gold tag needs a human
reading, which these counts do not replace.

404 tests green (7 new for `evaluation/review_sets.py`).

## 2026-12-19: Token usage in the run metadata, and a probe of `--effort high`

**Token usage.** `claude -p --output-format json` reports a `usage` object with
every answer, including `output_tokens_details.thinking_tokens`. The CLI
adapter now sums it over all calls of a run into `run_metadata.json` under
`usage`: `input_tokens`, `cache_creation_input_tokens`,
`cache_read_input_tokens`, `output_tokens`, `thinking_tokens` and
`calls_reporting`. A call whose answer is rejected and retried counts too,
because its tokens were spent. A `usage` object that lacks one of the five
fields is never read as zero: the answer is kept, the call is left out of the
sums and counted under `calls_unreadable`. The built-in presets that print raw
text (`codex`, `antigravity`, `gemini`, `copilot`) and the API adapter write
`usage: null`.
The runs frozen before today have no `usage` field.

**Probe.** The wave 2 entry says that the effect of `--effort high` on the
reasoning of `claude-opus-5-5` is not measured. Measured now on M033 (94
tokens, one call per setting, Claude Code 2.1.353), frozen under
`runs/effort-probe-2026-12-19/`:

| Setting | Thinking tokens | Output tokens | Wall time |
|---|---|---|---|
| no `--reasoning-effort` | 870 | 1,354 | 10.8 s |
| `--reasoning-effort high` | 1,034 | 1,518 | 12.2 s |

Both runs give the same 94 tags, which are also the 94 tags of the frozen
`c200/claude-opus-5-5` run on M033. Output minus thinking is 484 tokens in both.

Reading: the flag arrives (the command hash differs, the level is recorded)
and the model thinks in both settings. With `high` it used 164 thinking tokens
more (19 % of 870). That is one call against one call. How much the thinking
of two calls with the same setting differs was not measured, so the 164 tokens
do not show that `high` is above the default of this model. Three calls per
setting would settle it.

407 tests green (3 new in `tests/test_run_metadata.py`).

**Follow-up, same day: three calls per setting.** Two more calls each, same
document, same CLI version, frozen in the same folder:

| Setting | Thinking tokens, calls 1 to 3 | Mean | Range | Right of 94 |
|---|---|---|---|---|
| no `--reasoning-effort` | 870, 941, 888 | 899.7 | 71 | 86, 86, 83 |
| `--reasoning-effort high` | 1,034, 962, 922 | 972.7 | 112 | 86, 86, 83 |

The ranges overlap (941 without a level, 922 with `high`). The means differ by
73 tokens, 8 % of 899.7. That is about the range without a level (71) and less
than the range with `high` (112).
The six calls give two tag sequences, 3 of 94 tags apart, and each occurs
under both settings: four calls give the one with 86 right, the third call of
each setting the one with 83 right.

Reading: on this document `--effort high` is not distinguishable from running
`claude-opus-5-5` without a level, neither in thinking tokens nor in tags. That
fits a default at or near `high`, and it fits a flag with little effect on a
task of this size. The probe cannot tell the two apart. For the route
comparison of wave 2 it means: the flag is no evidence that the Claude Code
run thought more than a run without it would have, and whether it matches the
`-high` of the Antigravity ID stays open. A lower level was not tried.

**A JSON answer in another form.** A `json_key` profile whose output was a
JSON list, a bare string, or an object without text under the key ended the
run with an `AttributeError` or `TypeError` (with `--continue-on-error` it
dropped the document without a retry). It is now a rejected answer and
retried. The built-in `claude` preset was not affected, Claude Code prints an
object.

411 tests green (4 new cases in `tests/test_run_metadata.py`).

## 2026-12-19: The test set ships with the repository, and a web page

**Summary:** Whoever clones the repository can now recompute every published
number, score a tagger of their own and read the texts with gold and predicted
tags, without downloading ReM. No model was run for this.

**Phase:** Reuse.

**The test set.** `benchmark/v1` holds the eight pinned documents: 8,741 tokens,
7,531 scored, under CC BY-SA 4.0 like ReM itself. Checked with
`scripts/check_gold_extract.py` against the corpus: all fields the benchmark
reads are equal for 8,741 of 8,741 tokens, and 32 of 32 frozen runs (12 from
December, 20 from wave 2) give the same number of right tokens and the same
confusion matrix. `scripts/reproduce_v2_2026_12.sh benchmark/v1`, run in a clean
worktree without the corpus, wrote 23 of 23 files equal to
`docs/analysis/v2-2026-12`. That holds on the machine that made them: on Linux
the last digits of the p-values differ. What the set contains and what it cannot show is in
[DATA-STATEMENT.md](DATA-STATEMENT.md).

**Scoring from outside.** `mhd-bench score` takes `benchmark/v1/input.tsv` with a
column `tag`, whatever tool filled it. It checks every row and refuses a file
with missing, doubled or shifted rows.

**The web page.** `site/` is a static page with four views: results, errors, the
texts word by word, and an explanation of the numbers. `mhd-bench site-data`
builds its data from `runs/` in under a minute. The page compares a predicted
tag with the gold tag, adds up and takes shares, and runs no statistics.
`scripts/check_site_data.py` compares the data with the published analysis, and
`scripts/check_site.py` opens every view in a browser and compares the tables of
the results, the review table and the word counts of the reading view with the
data. A build from `benchmark/v1` and one from the full corpus on the same
machine are byte-identical.

**Two decisions on the page.** Runs are shown in five separate tables, because
accuracy depends on the chunk size and on the input form. And there is no rank
number: the column beside the score says whether a run can be told apart from the
best one after the correction over all pairs of its table.

**CI.** `.github/workflows/check.yml` runs the tests and both checks on every push
to `main`. It does not deploy the page.

**Open.** `claude-fable-5-2` at chunk size 200 has no reasoning level in its
metadata, so the page says "not recorded" there, while the README of the runs
says "model default".

## 2026-12-19: The benchmark answers one question for researchers

**Phase:** Reuse.

Until today the repository showed our results and expected its users to know the
options of `evaluate`. A researcher asks something else: which of the models I
have tags my texts best? The commands `try`, `tag` and `decide` now answer that,
and the web page starts with them. Our own results moved to "Example results".

**`try`** finds the programs on the computer (`agy models`, the model list of
Codex), picks one model for each, sends the eight texts of `benchmark/v1` in
pieces of 2,000 words and prints a recommendation. The rule, measured against
the model with the best score:

| Result | Condition |
|---|---|
| clearly behind | the difference holds at token and sentence level after Holm and is at least 1 point |
| practically equal | the upper end of the 95 % interval of the difference is under 1 point |
| not settled | everything else |

Speed never decides. A model that gets smaller pieces (Ollama, 20 words) counts
as clearly behind only from 5 points on, otherwise the result says that it
cannot be compared. The same holds for the others if such a model is the best. Pieces of 200 words and more count as one setup, because the
step from 200 to 2,000 words was worth 0.07 to 0.44 points for five models (see
"Chunk 200 against the full text").

**`tag`** gives every word of a plain text file a tag and writes Excel and TSV.
Words broken at the end of a line are joined for the model, spelling and
punctuation stay. With two models it also writes a list of the words where they
differ. **`decide`** reads the choices back and says which model was right more
often. Own tags come from a text file with one tag per line.

**`try --gold`** does the same on the researcher's own gold standard, a table with
the columns `word` and `tag` or named texts in a folder of ReM. It adds the 95 %
range of each accuracy and the five most common wrong tags. Under 1,000 counted
words it recommends a model only if all others are clearly behind, under 20
sentences it recommends nothing. If a text has fewer than 10 sentences, the
sentences of all texts are resampled as one pool: inside a text with one sentence
the interval would have no width.

**Saved answers** are used again only if the prompts, the tags and the words are
the same. If the prompts or the test texts have changed, `try` stops before any
request and asks for `--fresh`. With `--gold` a changed word or tag list is a new
text or a new folder, so the models are asked again without a stop.

**First real run.** `uv run mhd-bench try --yes` in a fresh clone, no model
named, frozen under `runs/try-2026-12-19`:

| Model | Right | Without *haben*, *sîn*, *werden* | Time | Behind the best, upper end |
|---|---:|---:|---:|---:|
| `antigravity:gemini-4-carbon-low` | 92.8 % | 95.5 % | 4 min | |
| `codex:gpt-6.3-astra` | 92.5 % | 95.2 % | 9 min | 0.31, 0.70 |
| `claude:opus` (`claude-opus-5-5`) | 92.2 % | 94.9 % | 11 min | 0.56, 0.93 |

The recommendation is to use any of the three. The five full-text runs of wave 2
give the same answer for their five models, with 0.98 as the largest upper end.

`try --gold` was run with real models on a table (272 counted words, the answer:
too few words to recommend a model) and twice on two texts in a ReM folder (1,075
words, two models). The first run said practically equal (93.4 and 93.3 %), the
second not settled (93.6 and 93.2 %). So close to the limit of 1,000 words the
verdict can change from run to run.

**What the runs changed.** `tag` first wrote its tables into the clone of this
repository, where a transcription could have been published by accident. They now
go next to the text. One lost count had taken a model out of the comparison. The
list of other models had 33 lines. All three were found by using the commands.

**Corrected.** Several places called the tags of ReM hand-made. Software proposed
them and people checked them.

**Open.** One account on one computer. The messages that `try` gives when a
program is not signed in or a model name is wrong were tested with imitated
errors, not with every real program.

## 2026-12-21: The pair check compares pairs, not their number

`scripts/holm_all_pairs.py` refused a file with a pair tested twice or with the
wrong number of pairs. With the runs A, B and C it accepted AB, AC and BX, or AB,
AC and AA, although BC was missing in both. It now compares the pairs with all
pairs of the listed runs and names the ones that are wrong or missing. A file that
lists a run name twice is refused.

The four published files (`docs/analysis/v2-2026-12/stats-*.json`) hold every pair
once: 28 of 28 twice, 10 of 10 twice. No published number changes.

## 2026-12-21: Any coding harness, and the web page after three reviews

**`--harness NAME=COMMAND`** connects a program that `try` and `tag` do not know.
The command is split without a shell, `{model}` is required, and the prompt goes in
through standard input or in place of `{prompt}`. The program starts in an empty
folder. Usual mistakes are refused before the first request: a relative path to the
program, the relative name of an existing file with an extension, `~/`, `NAME=value` in
front of the program, and a command that Windows would cut. The list is not complete,
`harness.py` says what is not recognised.

No word of the command is stored, only the name given to the harness and a fingerprint.
Two earlier versions tried to recognise keys and passwords in it and to hide them.
Reviews found cases that got through both times: a password with spaces, a token that
starts with a hyphen, a key in the same word as `{model}`. A third version stored the
first word as the program, and in PowerShell a key can stand there. Such a list is never
complete, so now nothing has to be recognised. The price is that a run cannot be
repeated from its files alone if nobody noted the command.

Tested with an imitated harness, and once with Claude Code connected this way. Not
tested with OpenCode or Cursor.

**Web page.** Three reviews were compared before anything was changed. The page now
has the DHCraft look (`site/dhcraft` is an unchanged copy of the shared files). The
start page opens with a sentence from the *Kaiserchronik* on which three models give
three different tags. The text for the agent starts folded. The results say by which
route a model was reached, F1 is in percent like everything else, and the start page
and the results explain why their numbers differ: they come from different runs.

**Corrected.** Page, guide and `tag` said that a list of doubtful words held about one
in six of all errors. That is true of the two pairs in `review-sets.json`. Over all
pairs of models from different companies the median is 18 to 19 %, so they now say one
in five.

`check_site.py` now also checks the links, the keyboard and the typed-in example. It
found a button "Show 0 more of 0 sentences" that should have been hidden.

## 2026-12-22: `try` and `tag` read `claude:opus` as a fixed version

`try` and `tag` passed the short names `opus` and `sonnet` on to Claude Code and named
the folder of the saved answers after them. Since Claude Code 2.1.354 `opus` is
Opus 5.6. An interrupted run would have gone on with the new version, and a finished
run would have been shown again as the result of `opus` (#2). This was found by
reading the code, no published number is affected: the run of 2026-12-19 reports
only `claude-opus-5-5`.

Both commands now read the short names as `claude-opus-5-5`, `claude-sonnet-5-5`,
`claude-haiku-5-5` and `claude-fable-5-2` (`CLAUDE_VERSIONS` in
`modelspec.py`), the same choice as for the presets in #1. The output shows the full
name. `best`, `default` and `opusplan` are refused: the model behind them depends on the
version of Claude Code, the account or the mode. For another version, write its full name.

Answers that were saved under a short name stay on disk, but `try` and `tag` no longer
use them: they start again under the full name. `--stored-runs` still takes the names
of the folders, so the run of 2026-12-19 can be shown as before.
