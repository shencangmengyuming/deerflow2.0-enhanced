"""
Knowledge base indexing and search module.

Loads Markdown files from knowledge directory, extracts Q&A entries,
and provides BM25-based search functionality.
"""

import hashlib
import math
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .references import public_reference_id


@dataclass
class Entry:
    """Knowledge base entry (Q&A pair)."""

    id: str
    source: str
    title: str
    question: str
    excerpt: str
    body: str
    score: float = 0.0


class KnowledgeIndex:
    """
    Knowledge base index with BM25 search.

    Loads Markdown files, extracts Q&A entries, and provides lexical search.
    """

    # Regex patterns
    QUESTION_HEADING = re.compile(r"^#{2,6}\s+Q\s*[：:]\s*(.+?)\s*$", re.MULTILINE)
    TITLE_HEADING = re.compile(r"^#\s+([^#\r\n].*?)\s*$", re.MULTILINE)
    FRONT_TITLE = re.compile(r'^title:\s*["\']?(.+?)["\']?\s*$', re.MULTILINE)
    MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
    HTML_TAG = re.compile(r"<[^>]+>")
    SPACE_RUN = re.compile(r"\s+")

    # BM25 parameters
    K1 = 1.35
    B = 0.72

    # Default excerpt length
    DEFAULT_EXCERPT_RUNES = 520

    def __init__(self):
        self.documents: list[dict] = []
        self.df: dict[str, int] = {}  # Document frequency
        self.avg_len: float = 0.0
        self._public_entries: dict[str, Entry] = {}

    def resolve_public_entry(self, public_id: str) -> Entry:
        """Read-only canonical lookup, independent of BM25 ranking and limits."""
        entry = self._public_entries.get(public_id)
        if entry is None:
            raise ValueError("Knowledge reference cannot be resolved")
        return replace(entry)

    @classmethod
    def load(cls, knowledge_dir: str, *, strict: bool = False) -> "KnowledgeIndex":
        """
        Load knowledge base from directory.

        Args:
            knowledge_dir: Path to knowledge directory
            strict: Reject missing/unreadable corpus data with a sanitized error.

        Returns:
            Initialized KnowledgeIndex
        """
        index = cls()

        if strict and not os.path.isdir(knowledge_dir):
            raise ValueError("Knowledge configuration failed") from None
        if not os.path.exists(knowledge_dir):
            return index

        # Walk through all .md files
        entries = []

        def walk_error(error):
            if strict:
                raise ValueError("Knowledge configuration failed") from None

        for root, _, files in os.walk(knowledge_dir, onerror=walk_error):
            for file in files:
                if not file.endswith(".md"):
                    continue

                file_path = os.path.join(root, file)
                try:
                    with open(file_path, encoding="utf-8") as f:
                        content = f.read()

                    # Get relative path as source
                    rel_path = os.path.relpath(file_path, knowledge_dir)
                    file_entries = index._parse_markdown(rel_path, content)
                    entries.extend(file_entries)

                except Exception:
                    if strict:
                        raise ValueError("Knowledge configuration failed") from None
                    continue

        # Build index
        index._build_index(entries)
        return index

    def _parse_markdown(self, source: str, markdown: str) -> list[Entry]:
        """
        Parse Markdown file and extract Q&A entries.

        Args:
            source: File path (relative)
            markdown: Markdown content

        Returns:
            List of Entry objects
        """
        matches = list(self.QUESTION_HEADING.finditer(markdown))
        if not matches:
            return []

        title = self._extract_title(source, markdown)
        entries = []
        ordinals = {}

        for idx, match in enumerate(matches):
            question = match.group(1).strip()
            if not question:
                continue

            # Extract body (from question to next question or end)
            body_start = match.end()
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(markdown)
            body = markdown[body_start:body_end].strip()

            # Generate plain text excerpt
            plain = self._plain_text(body)
            excerpt = self._truncate_runes(plain, self.DEFAULT_EXCERPT_RUNES)

            # Generate unique ID
            ordinal_key = question.lower()
            ordinal = ordinals.get(ordinal_key, 0)
            ordinals[ordinal_key] = ordinal + 1

            entry_id = self._entry_id(source, question, ordinal)

            entries.append(
                Entry(
                    id=entry_id,
                    source=source,
                    title=title,
                    question=question,
                    excerpt=excerpt,
                    body=body,
                )
            )

        return entries

    def _extract_title(self, source: str, markdown: str) -> str:
        """Extract title from Markdown file."""
        # Try frontmatter
        match = self.FRONT_TITLE.search(markdown)
        if match:
            return match.group(1).strip()

        # Try H1 heading
        match = self.TITLE_HEADING.search(markdown)
        if match:
            return match.group(1).strip()

        # Fallback to filename
        return Path(source).stem

    def _plain_text(self, markdown: str) -> str:
        """Convert Markdown to plain text."""
        # Normalize line endings
        text = markdown.replace("\r\n", "\n")
        lines = text.split("\n")

        cleaned = []
        in_fence = False

        for line in lines:
            trimmed = line.strip()

            # Handle code fences
            if trimmed.startswith("```") or trimmed.startswith("~~~"):
                in_fence = not in_fence
                continue

            if not in_fence:
                # Remove heading markers, blockquotes, list markers
                trimmed = re.sub(r"^[#>*+\-\t\s]+", "", trimmed)

            # Remove markdown links (keep text)
            trimmed = self.MARKDOWN_LINK.sub(r"\1", trimmed)

            # Remove HTML tags
            trimmed = self.HTML_TAG.sub(" ", trimmed)

            # Remove formatting
            for char in ["**", "__", "`", "~~"]:
                trimmed = trimmed.replace(char, "")

            if trimmed:
                cleaned.append(trimmed)

        result = " ".join(cleaned)
        return self.SPACE_RUN.sub(" ", result).strip()

    def _entry_id(self, source: str, question: str, ordinal: int) -> str:
        """Generate unique entry ID."""
        content = f"{source}:{question}:{ordinal}"
        hash_bytes = hashlib.sha256(content.encode("utf-8")).digest()
        return hash_bytes.hex()[:16]

    def _truncate_runes(self, text: str, limit: int) -> str:
        """Truncate text to specified number of characters."""
        if limit <= 0 or len(text) <= limit:
            return text
        return text[:limit].strip() + "..."

    def _build_index(self, entries: list[Entry]):
        """Build inverted index for BM25 search."""
        self.df = {}
        total_length = 0

        for entry in entries:
            self._public_entries[public_reference_id(entry.id, entry.source)] = replace(entry)
            # Weight question heavily (3x)
            weighted = f"{entry.question} {entry.question} {entry.question} {entry.body}"

            tokens = tokenize(weighted)
            terms = {}
            for token in tokens:
                terms[token] = terms.get(token, 0) + 1

            # Update document frequency
            for token in terms:
                self.df[token] = self.df.get(token, 0) + 1

            total_length += len(tokens)

            self.documents.append({"entry": entry, "terms": terms, "len": len(tokens)})

        # Calculate average document length
        if self.documents:
            self.avg_len = total_length / len(self.documents)
        if self.avg_len == 0:
            self.avg_len = 1.0

    def search(self, query: str, limit: int = 5) -> list[Entry]:
        """
        Search knowledge base using BM25.

        Args:
            query: Search query
            limit: Maximum number of results

        Returns:
            List of Entry objects with scores
        """
        if not self.documents or not query.strip():
            return []

        if limit <= 0:
            limit = 5

        query_tokens = unique(tokenize(query))
        if not query_tokens:
            return []

        # Score all documents
        results = []
        normalized_query = normalize_for_phrase(query)
        has_strong_term = any(len(token) > 1 for token in query_tokens)

        for doc in self.documents:
            # Filter: must match at least one strong term
            if has_strong_term and not self._matches_strong_term(doc, query_tokens):
                continue

            score = self._bm25(doc, query_tokens)
            if score > 0:
                # Phrase bonus
                if normalized_query in normalize_for_phrase(doc["entry"].body):
                    score *= 1.15

                entry = doc["entry"]
                results.append(
                    Entry(
                        id=entry.id,
                        source=entry.source,
                        title=entry.title,
                        question=entry.question,
                        excerpt=entry.excerpt,
                        body="",  # Don't return full body in search results
                        score=score,
                    )
                )

        # Sort by score descending
        results.sort(key=lambda x: (-x.score, x.id))
        return results[:limit]

    def _matches_strong_term(self, doc: dict, query_tokens: list[str]) -> bool:
        """Check if document matches at least one strong query term."""
        for token in query_tokens:
            if len(token) > 1 and doc["terms"].get(token, 0) > 0:
                return True
        return False

    def _bm25(self, doc: dict, query_tokens: list[str]) -> float:
        """Calculate BM25 score."""
        document_count = len(self.documents)
        score = 0.0

        for token in query_tokens:
            frequency = doc["terms"].get(token, 0)
            if frequency == 0:
                continue

            doc_frequency = self.df.get(token, 0)
            idf = math.log(1 + (document_count - doc_frequency + 0.5) / (doc_frequency + 0.5))

            tf = float(frequency)
            normalizer = tf + self.K1 * (1 - self.B + self.B * doc["len"] / self.avg_len)
            score += idf * (tf * (self.K1 + 1) / normalizer)

        return score

    def __len__(self) -> int:
        """Return number of entries in index."""
        return len(self.documents)

    def entries(self) -> list[Entry]:
        """Return all entries."""
        return [
            Entry(
                id=doc["entry"].id,
                source=doc["entry"].source,
                title=doc["entry"].title,
                question=doc["entry"].question,
                excerpt=doc["entry"].excerpt,
                body="",
                score=0.0,
            )
            for doc in self.documents
        ]


# Tokenization functions


def tokenize(text: str) -> list[str]:
    """
    Tokenize text for indexing/search.

    Emits:
    - Lowercase Latin/number terms (length > 1 or single digit)
    - Chinese characters as unigrams and bigrams

    Args:
        text: Text to tokenize

    Returns:
        List of tokens
    """
    text = text.lower()
    result = []
    word = []
    han = []

    def flush_word():
        nonlocal word
        if len(word) > 1 or (len(word) == 1 and word[0].isdigit()):
            result.append("".join(word))
        word = []

    def flush_han():
        nonlocal han
        # Emit unigrams and bigrams
        for idx, char in enumerate(han):
            result.append(char)
            if idx + 1 < len(han):
                result.append(han[idx] + han[idx + 1])
        han = []

    for char in text:
        if is_han(char):
            flush_word()
            han.append(char)
        elif char.isalnum() or char in ("_", "-"):
            flush_han()
            word.append(char)
        else:
            flush_word()
            flush_han()

    flush_word()
    flush_han()

    return result


def is_han(char: str) -> bool:
    """Check if character is Han (Chinese)."""
    code = ord(char)
    return 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0x20000 <= code <= 0x2A6DF


def unique(values: list[str]) -> list[str]:
    """Return unique values preserving order."""
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def normalize_for_phrase(text: str) -> str:
    """Normalize text for phrase matching."""
    return "".join(char.lower() for char in text if char.isalnum())
