"""Match complete local commands without losing Hindi vowel marks or negation."""

import re
import unicodedata


def command_words(transcript: str) -> str:
    # ASCII-only tokenization can turn "stop मत करो" into "stop". Keep every
    # language and number, removing only a leading wake phrase and punctuation.
    normalized = unicodedata.normalize("NFC", transcript).casefold().replace("’", "'")
    words = " ".join(re.sub(r"[,।.!?،，]+", " ", normalized).split())
    return re.sub(r"^(?:hey|hi|हे|हेय|हाय) (?:spooky|स्पूकी|स्पूकि|स्पुकी) ", "", words)
