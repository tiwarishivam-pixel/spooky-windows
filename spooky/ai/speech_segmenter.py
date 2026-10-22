"""
Cuts Claude's reply into pieces that can be spoken while the rest is still
being written, so Spooky starts talking within a couple of seconds even when
the full explanation takes ten seconds to write.

A piece ends at the end of a sentence (". ", "! ", "? "), never inside a
<draw> tag and never inside a number like 3.5. The first piece is short so
the voice starts fast; later ones are longer so the speech flows naturally.
A <draw> tag stays with the words after it, because that is what it
illustrates.
"""

FIRST_SEGMENT_MINIMUM_SPOKEN_CHARACTERS = 40
LATER_SEGMENT_MINIMUM_SPOKEN_CHARACTERS = 140
SENTENCE_ENDINGS = ".!?"
DRAW_TAG_OPENING = "<draw>"
DRAW_TAG_CLOSING = "</draw>"


def find_segment_end(text: str, start_index: int, minimum_spoken_characters: int) -> int | None:
    """
    The index just past the first sentence end after `start_index` that comes
    after at least `minimum_spoken_characters` of speakable text (tags don't
    count). None if no such sentence end has arrived yet.
    """
    spoken_character_count = 0
    is_inside_draw_tag = False
    index = start_index
    while index < len(text):
        if text.startswith(DRAW_TAG_OPENING, index):
            is_inside_draw_tag = True
            index += len(DRAW_TAG_OPENING)
            continue
        if text.startswith(DRAW_TAG_CLOSING, index):
            is_inside_draw_tag = False
            index += len(DRAW_TAG_CLOSING)
            continue
        character = text[index]
        if not is_inside_draw_tag:
            spoken_character_count += 1
            # A sentence has only really ended once whitespace follows; "3." might become "3.5".
            if (
                character in SENTENCE_ENDINGS
                and index + 1 < len(text)
                and text[index + 1].isspace()
                and spoken_character_count >= minimum_spoken_characters
            ):
                return index + 1
        index += 1
    return None


class SpeechSegmenter:
    """Fed the growing reply text; hands out each finished piece exactly once."""

    def __init__(self) -> None:
        self.consumed_index = 0
        self.handed_out_segment_count = 0

    def take_ready_segments(self, accumulated_text: str) -> list[str]:
        ready_segments: list[str] = []
        while True:
            minimum_spoken_characters = (
                FIRST_SEGMENT_MINIMUM_SPOKEN_CHARACTERS
                if self.handed_out_segment_count == 0
                else LATER_SEGMENT_MINIMUM_SPOKEN_CHARACTERS
            )
            segment_end = find_segment_end(accumulated_text, self.consumed_index, minimum_spoken_characters)
            if segment_end is None:
                return ready_segments
            ready_segments.append(accumulated_text[self.consumed_index : segment_end])
            self.consumed_index = segment_end
            self.handed_out_segment_count += 1

    def take_final_segment(self, full_text: str) -> str:
        """Whatever is left once the reply is complete (it may hold the closing [POINT] tag)."""
        final_segment = full_text[self.consumed_index :]
        self.consumed_index = len(full_text)
        self.handed_out_segment_count += 1
        return final_segment
