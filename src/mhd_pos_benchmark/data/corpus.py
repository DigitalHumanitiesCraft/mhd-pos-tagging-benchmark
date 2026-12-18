"""Data model for the MHD POS benchmark."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Version of what Token.form_for_tagging sends to a tagger. It goes into the
# cache config hash, so a cache made under another version is never replayed.
# Version 1 sent the first <tok_dipl> only (a word broken across a line went out
# as "heili" for "heiligo"). Version 2 sends the word with all its <tok_dipl>
# parts joined. Whoever changes form_for_tagging or the parser's form handling
# must raise this.
INPUT_FORM_VERSION = "2"


@dataclass
class Token:
    """A single annotatable unit (one tok_anno element from CORA-XML)."""

    id: str
    form_diplomatic: str
    form_modernized: str
    pos_hits: str
    pos_mhdbdb: str | None = None
    lemma: str | None = None
    is_multimod: bool = False
    # Lemma-level POS (<pos_gen>): what the word is as a lexeme, where <pos> says
    # how it is used here. A participle used as an adjective has pos ADJD and
    # pos_gen VVPP.
    pos_gen: str | None = None
    # ReM sentence-type annotation (<punc>) on the last token of a unit, or None.
    punc: str | None = None
    # Running index of the sentence and of the clause this token belongs to,
    # counted over all tokens of the document (see rem_parser.assign_segments).
    sentence: int = 0
    clause: int = 0
    # Raw utf values of every <tok_dipl> of the <token>, in document order. More
    # than one part means the word runs across a line break. form_diplomatic is
    # the joined word (see rem_parser.join_dipl_parts).
    dipl_parts: tuple[str, ...] = ()

    @property
    def form_for_tagging(self) -> str:
        """The form to send to POS taggers.

        For regular tokens: the diplomatic (written) form.
        For multi-mod sub-tokens: the modernized (analyzed) form,
        since the diplomatic form is the unsplit combined form (e.g., 'inder')
        which would be misleading if sent once per sub-token.
        """
        result = self.form_modernized if self.is_multimod else self.form_diplomatic
        if not result:
            logger.debug(
                "Token %s has empty form_for_tagging (diplomatic=%r, modernized=%r, multimod=%s)",
                self.id, self.form_diplomatic, self.form_modernized, self.is_multimod,
            )
        return result

    @property
    def truncated_under_form_v1(self) -> bool:
        """Whether input form version 1 sent this token shorter than it is now.

        Version 1 sent the first <tok_dipl> only. That differs from today's form
        for a word with several parts, unless it is multimod (those send the
        modernized form, whatever the version).
        """
        return (
            not self.is_multimod
            and len(self.dipl_parts) > 1
            and self.form_for_tagging != self.dipl_parts[0]
        )

    @property
    def is_mappable(self) -> bool:
        """Whether this token has a valid MHDBDB mapping (not excluded)."""
        return self.pos_mhdbdb is not None


@dataclass
class Document:
    """A parsed CORA-XML document with its tokens and metadata."""

    id: str
    title: str | None = None
    genre: str | None = None
    tokens: list[Token] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def mappable_tokens(self) -> list[Token]:
        """Tokens that have a valid MHDBDB tag (included in evaluation)."""
        return [t for t in self.tokens if t.is_mappable]

    @property
    def excluded_tokens(self) -> list[Token]:
        """Tokens excluded from evaluation (FM, punctuation, etc.)."""
        return [t for t in self.tokens if not t.is_mappable]
