"""Repair pasted narration while retaining paragraph and technical token boundaries."""

from __future__ import annotations

import re
import unicodedata


HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]")
EMOJI = re.compile(
    r"[\U0001f1e6-\U0001f1ff\U0001f300-\U0001f6ff\U0001f900-\U0001faff"
    r"\u231a\u231b\u23e9-\u23f3\u23f8-\u23fa\u2614\u2615\u263a\u26a1\u26bd\u26be"
    r"\u2705\u2728\u274c\u274e\u2753-\u2757\u2764\ufe0e\ufe0f\u20e3]"
)
URL = re.compile(r"(?:https?|ftp)://[^\s<>'\"\u3000-\u303f\uff00-\uffef\u3400-\u9fff]+", re.I)
BLOCK = re.compile(r"^(?:#{1,6}\s|[-*+]\s|>\s?|\d+[.)、]\s?|[（(][一二三四五六七八九十\d]+[）)])")
CJK_PUNCT = str.maketrans(",;:!?", "，；：！？")
ASCII_PUNCT = str.maketrans("，；：！？", ",;:!?")
PROSE_PUNCT = re.compile(r"\s*([，；：！？]|[,;:!?](?=\s|$)|[,;:!?](?=[\u3400-\u9fff])) *")


def clean_script_text(raw: str) -> dict:
    """Return cleaned text and counts for joined breaks and discarded emoji/control code points."""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(char for char in normalized if char in "\n\t" or not unicodedata.category(char).startswith("C"))
    text = EMOJI.sub("", text)
    removed = len(normalized) - len(text)

    merged = 0
    blocks = []
    for paragraph in re.split(r"\n[^\S\n]*\n+", text.strip()):
        lines = paragraph.splitlines()
        if not lines:
            continue
        joined = [lines[0].lstrip()]
        for line in lines[1:]:
            previous = joined[-1]
            left, right = previous.rstrip(), line.lstrip()
            if not left or not right or BLOCK.match(left) or BLOCK.match(right):
                joined.append(right)
            elif left.rstrip("”’」』）)]").endswith(tuple("。！？!?；;.…")) and not (
                re.search(r"[A-Za-z0-9]\.$", left) and re.match(r"[a-z0-9]", right)
            ):
                joined.append(right)
            else:
                # An unspaced hard wrap inside an ASCII token is ambiguous. Explicit
                # trailing/leading whitespace marks a word boundary.
                space = " " if previous != left or line != right else ""
                if HAN.match(left[-1]) and HAN.match(right[0]):
                    space = ""
                joined[-1] = left + space + right
                merged += 1
        blocks.append("\n".join(_normalize_prose(line.strip()) for line in joined))

    cleaned = "\n\n".join(block for block in blocks if block)
    return {"cleaned": cleaned, "stats": {"merged_lines": merged, "removed_chars": removed,
                                          "char_count": len(cleaned)}}


def _normalize_prose(line: str) -> str:
    urls = []

    def protect(match):
        url = match.group().rstrip(".,;!?")
        urls.append(url)
        return f"\x00{len(urls) - 1}\x00" + match.group()[len(url):]

    line = URL.sub(protect, line)
    line = re.sub(r"[^\S\n]+", " ", line)
    sentences = re.split(r"(?<=[。！？])(?=\s*[A-Z])", line)

    def normalize(sentence):
        chinese = bool(HAN.search(sentence))

        def punctuation(match):
            mark = match[1].translate(CJK_PUNCT if chinese else ASCII_PUNCT)
            next_char = sentence[match.end():match.end() + 1]
            return mark if chinese or not next_char or next_char in ".,:;!?)]}" else mark + " "

        # Do not touch punctuation inside compact ASCII syntax, such as 1,234,
        # host:port, ternaries, versions or URL parameters.
        sentence = PROSE_PUNCT.sub(punctuation, sentence)
        return re.sub(r" *([。、]) *", r"\1", sentence)

    line = "".join(normalize(sentence) for sentence in sentences)
    return re.sub(r"\x00(\d+)\x00", lambda match: urls[int(match[1])], line)
