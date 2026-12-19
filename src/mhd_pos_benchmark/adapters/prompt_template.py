"""Prompt template and response parsing for LLM-based POS tagging of MHG.

Derived from the MHDBDB pos-disambiguator skill but adapted for fresh tagging
(assigning tags from scratch, not disambiguating existing compound tags).

Shared across all LLM adapters (Gemini API, Claude CLI, etc.).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# System prompt: establishes the LLM as a MHG linguistics expert
SYSTEM_PROMPT = """\
You are a specialist in Middle High German (MHG) linguistics. Your task is to \
assign a Part-of-Speech tag to each word in a MHG text.

## Valid Tags (closed set — use ONLY these)

| Tag  | Category                  | Examples                              |
|------|---------------------------|---------------------------------------|
| NOM  | Noun                      | acker, zît, minne                     |
| NAM  | Proper noun               | Uolrîch, Wiene, sant (before names)  |
| ADJ  | Adjective                 | grôz, schoene, guot                   |
| ADV  | Adverb                    | schone, vil, sêre, als (comparative)  |
| DET  | Determiner                | der, diu, daz, ein, diser, jener      |
| POS  | Possessive                | mîn, dîn, unser                       |
| PRO  | Pronoun                   | ich, ez, wir, relative pronouns       |
| PRP  | Preposition               | ûf, zuo, under, durch                 |
| NEG  | Negation                  | niht, nit, ne, en, âne                |
| NUM  | Numeral                   | zwô, drî                              |
| SCNJ | Subordinating conjunction | daz (clause), ob, swenne              |
| CCNJ | Coordinating conjunction  | und, oder, aber, ouch                 |
| VRB  | Full verb                 | liuhten, varn, machen                 |
| VEX  | Auxiliary verb            | haben/sîn/werden + Partizip II        |
| VEM  | Modal verb                | müezen, suln, kunnen                  |
| INJ  | Interjection              | ahî, owê, jâ, nein                   |

## Critical Distinctions

- **DET vs PRO**: DET modifies a noun (der man), PRO replaces a noun (der = he).
- **DET vs SCNJ**: daz + noun → DET; daz introducing verb-final clause → SCNJ.
- **VRB vs VEX**: VEX only with Partizip II (hât gesehen). Copula sîn + ADJ/NOM → VRB.
- **NEG**: niht, nit, nich, ne, en are ALWAYS NEG, never PRO.
- **NAM**: sant before proper names → NAM, not ADJ.
- **ADV**: comparative als/wie → ADV, not conjunction. vür wâr → ADV.
- **POS**: mîn, dîn, sîn, unser → POS (separate class, not DET).

## Output Format

Return ONLY a JSON array of tags, one per word, in the same order as the input. \
No explanations, no markdown, no extra text. Example:

Input:
1. sô
2. sprach
3. der
4. rîter
Output: ["ADV", "VRB", "DET", "NOM"]
"""


# Valid MHDBDB tags — shared across all LLM adapters for response validation
VALID_TAGS = frozenset({
    "NOM", "NAM", "ADJ", "ADV", "DET", "POS", "PRO", "PRP",
    "NEG", "NUM", "SCNJ", "CCNJ", "VRB", "VEX", "VEM", "INJ",
})


def parse_tag_response(
    text: str,
    expected_count: int,
    valid_tags: frozenset[str] = VALID_TAGS,
) -> list[str]:
    """Parse and validate a JSON tag array from an LLM response.

    Handles markdown fences, trailing text after the JSON array, and
    other common LLM output quirks.
    Shared by all LLM adapters (API and CLI). `valid_tags` is the closed set
    of the tagset in use (the MHDBDB tags unless the caller passes its own).
    """
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text[: text.rfind("```")]
    text = text.strip()

    # Extract just the JSON array — LLMs sometimes add text after it
    start = text.find("[")
    if start != -1:
        # Find matching closing bracket
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "[":
                depth += 1
            elif text[i] == "]":
                depth -= 1
                if depth == 0:
                    text = text[start : i + 1]
                    break

    tags = json.loads(text)

    if not isinstance(tags, list):
        raise ValueError(f"Expected JSON array, got {type(tags).__name__}")

    if len(tags) != expected_count:
        raise ValueError(f"Expected {expected_count} tags, got {len(tags)}")

    # A tag that is not text (a nested list, a number) is invalid, not a crash.
    invalid = [
        (i, t) for i, t in enumerate(tags) if not isinstance(t, str) or t not in valid_tags
    ]
    if invalid:
        examples = invalid[:5]
        raise ValueError(f"{len(invalid)} invalid tags: {examples}")

    return tags


DEFAULT_TASK_LINE = "Tag each word with exactly one POS tag."


def build_tagging_prompt(
    forms: list[str], context_window: int = 0, tagset: TagSet | None = None,
) -> str:
    """Build the user prompt with the token list.

    Args:
        forms: Word forms to tag (diplomatic for regular tokens, modernized for clitics).
        context_window: Not used yet — reserved for future windowed processing.
        tagset: A custom tagset. None keeps the wording of the MHDBDB runs.

    Returns:
        The user message string.
    """
    # Number each word so the LLM can track position
    numbered = "\n".join(f"{i+1}. {form}" for i, form in enumerate(forms))
    task = DEFAULT_TASK_LINE if tagset is None else tagset.task_line
    return f"{task}\n\n{numbered}"


# The user prompt with placeholders for the forms. Goes into the cache config
# hash, so a change to the wording or the numbering starts a new cache.
USER_PROMPT_TEMPLATE = build_tagging_prompt(["{form}", "{form}"])


def build_chunked_prompts(
    forms: list[str],
    chunk_size: int = 200,
    overlap: int = 0,
    tagset: TagSet | None = None,
) -> list[tuple[int, int, str]]:
    """Split a long token list into chunks for LLM processing.

    Returns list of (start_idx, end_idx, prompt_text) tuples.
    Overlap is reserved for future context-window experiments.
    """
    chunks = []
    for start in range(0, len(forms), chunk_size):
        end = min(start + chunk_size, len(forms))
        chunk_forms = forms[start:end]
        prompt = build_tagging_prompt(chunk_forms, tagset=tagset)
        chunks.append((start, end, prompt))
    return chunks


# ── Tagsets ──────────────────────────────────────────────────────


class TagSetError(ValueError):
    """A tagset file or tag list that cannot be used. The message says what to fix."""


@dataclass(frozen=True)
class TagSet:
    """The closed set of tags a model may answer with, and the instruction around it.

    `tags` holds the tags in the order of the file. `system_prompt` is what the
    model is told, `task_line` opens every user prompt. For the MHDBDB default
    both are the texts of the published runs, byte for byte.
    """

    name: str
    tags: tuple[str, ...]
    system_prompt: str
    task_line: str

    @property
    def valid_tags(self) -> frozenset[str]:
        return frozenset(self.tags)

    @property
    def is_default(self) -> bool:
        return self.name == DEFAULT_TAGSET_NAME

    @property
    def user_prompt_template(self) -> str:
        """The user prompt with placeholders. Goes into the cache config hash."""
        return build_tagging_prompt(["{form}", "{form}"], tagset=self)


DEFAULT_TAGSET_NAME = "mhdbdb"
DEFAULT_TAGSET = TagSet(
    name=DEFAULT_TAGSET_NAME,
    tags=tuple(sorted(VALID_TAGS)),
    system_prompt=SYSTEM_PROMPT,
    task_line=DEFAULT_TASK_LINE,
)

# What a tag may not contain: the answer is a JSON array, so brackets, quotes and
# backslashes would break it, and white space would not survive the round trip.
_FORBIDDEN_IN_TAG = re.compile(r'[\[\]"\\\s]')


def make_tagset(entries: Sequence[tuple[str, str]], name: str = "custom") -> TagSet:
    """Build a tagset from (tag, explanation) pairs.

    Raises TagSetError for fewer than two tags, an empty tag or explanation, a
    tag with a bracket, quote, backslash or white space, and a duplicate tag.
    The instruction names historical German, but none of the linguistic rules
    of the default tagset. Whatever the researcher writes as explanation is all the
    model learns about the tags.
    """
    if name == DEFAULT_TAGSET_NAME:
        raise TagSetError(f"'{DEFAULT_TAGSET_NAME}' is the name of the built-in tagset.")
    if len(entries) < 2:
        raise TagSetError("A tagset needs at least two tags.")
    seen: set[str] = set()
    for tag, explanation in entries:
        if not tag:
            raise TagSetError("A tag is empty.")
        if _FORBIDDEN_IN_TAG.search(tag):
            raise TagSetError(
                f"The tag {tag!r} contains a bracket, a quote, a backslash or a space. "
                f"Use a short tag such as NOUN or N-PL."
            )
        if tag in seen:
            raise TagSetError(f"The tag {tag!r} is listed twice.")
        seen.add(tag)
        if not explanation.strip():
            raise TagSetError(f"The tag {tag!r} has no explanation.")

    tags = tuple(tag for tag, _ in entries)
    lines = "\n".join(f"- {tag}: {explanation.strip()}" for tag, explanation in entries)
    example_tags = [tags[0], tags[1], tags[0]]
    system_prompt = (
        "The text is historical German, for example Middle High German. "
        "Your task is to assign exactly one tag to each word.\n\n"
        "## Valid Tags (closed set, use ONLY these)\n\n"
        f"{lines}\n\n"
        "## Output Format\n\n"
        "Return ONLY a JSON array of tags, one per word, in the same order as the "
        "input. No explanations, no markdown, no extra text. Example:\n\n"
        "Input:\n1. first\n2. second\n3. third\n"
        f"Output: {json.dumps(example_tags)}\n"
    )
    return TagSet(
        name=name,
        tags=tags,
        system_prompt=system_prompt,
        task_line="Tag each word with exactly one tag from the list.",
    )


def load_tagset_file(path: Path) -> TagSet:
    """Read a tag file: one tag per line, `TAG<Tab>explanation`.

    UTF-8, with or without a BOM. Empty lines are skipped. The file name
    (without extension) names the tagset. Any problem raises TagSetError with
    the line number.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise TagSetError(f"The tag file {path} cannot be read: {e}") from e
    except UnicodeDecodeError as e:
        raise TagSetError(
            f"The tag file {path} is not UTF-8. Save it as UTF-8 text and try again."
        ) from e
    entries: list[tuple[str, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        tag, tab, explanation = line.partition("\t")
        if not tab:
            raise TagSetError(
                f"{path}, line {number}: expected the tag, a tab, then its explanation."
            )
        entries.append((tag.strip(), explanation.strip()))
    try:
        return make_tagset(entries, name=path.stem)
    except TagSetError as e:
        raise TagSetError(f"{path}: {e}") from e
