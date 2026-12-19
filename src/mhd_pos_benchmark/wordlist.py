"""Word lists as documents, so the adapters can tag a text that is not in ReM.

The adapters tag `Document` objects and cache the answer per document. A text
the researcher brings is just a list of words, so it is cut into pieces and each
piece becomes one document in which every word is sent to the model.

The document ID carries a hash of the forms that are sent. That is what makes
the cache safe: the adapter looks a piece up by its ID, so a piece whose words
changed, even by one letter and with the same word count, has a new ID and is
tagged again. A piece that did not change keeps its ID and costs no call, also
when earlier pieces grew or shrank. The gold tags of an own test set are not
part of these documents: they are kept by the caller, by the same word order.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

from mhd_pos_benchmark.data.corpus import Document, Token

# The adapters skip a token without a tag, so every token carries a stand-in.
# It is never sent to a model and never scored.
PLACEHOLDER_TAG = "?"

HASH_LENGTH = 12


def forms_hash(forms: Sequence[str]) -> str:
    """Hash of the forms in the order they are sent. Never normalises a character."""
    payload = json.dumps(list(forms), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:HASH_LENGTH]


def _check_word(word: object, where: str) -> str:
    if not isinstance(word, str):
        raise ValueError(f"{where}: expected text, got {type(word).__name__}")
    if not word.strip():
        raise ValueError(f"{where}: the word is empty")
    if len(word.splitlines()) != 1:
        raise ValueError(f"{where}: a word cannot contain a line break: {word!r}")
    return word


def word_documents(name: str, pieces: Sequence[Sequence[str]]) -> list[Document]:
    """One document per piece of words. Every word is sent, in order.

    The ID is `<name>-<hash of the forms>`. A piece that repeats an earlier one
    gets `-2`, `-3`, ... so IDs stay unique while a piece keeps its ID when other
    pieces move. Raises ValueError for an empty name, an empty piece, or a word
    that is empty or has a line break.
    """
    if not name or name != name.strip():
        raise ValueError("The name of the text is empty or has spaces at its ends.")
    documents: list[Document] = []
    seen: dict[str, int] = {}
    for number, piece in enumerate(pieces, 1):
        if not piece:
            raise ValueError(f"piece {number} has no words")
        forms = [_check_word(w, f"piece {number}, word {i}") for i, w in enumerate(piece, 1)]
        digest = forms_hash(forms)
        seen[digest] = seen.get(digest, 0) + 1
        doc_id = f"{name}-{digest}" + (f"-{seen[digest]}" if seen[digest] > 1 else "")
        tokens = [
            Token(
                id=f"w{i}",
                form_diplomatic=form,
                form_modernized=form,
                pos_hits="",
                pos_mhdbdb=PLACEHOLDER_TAG,
            )
            for i, form in enumerate(forms, 1)
        ]
        documents.append(Document(
            id=doc_id,
            title=name,
            tokens=tokens,
            metadata={"forms_sha256_prefix": digest, "piece": str(number)},
        ))
    return documents


def documents_from_words(name: str, words: Sequence[str], chunk_size: int) -> list[Document]:
    """Cut a word list into pieces of at most `chunk_size` words and make documents.

    Callers that cut at sentence ends build their own pieces and call
    `word_documents`. The adapter's chunk size must be at least `chunk_size`,
    otherwise it cuts a document again inside its own call.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size must be at least 1")
    if not words:
        raise ValueError("The word list is empty.")
    pieces = [words[i:i + chunk_size] for i in range(0, len(words), chunk_size)]
    return word_documents(name, pieces)
