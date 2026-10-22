from spooky.ai.speech_segmenter import SpeechSegmenter, find_segment_end

REPLY = (
    "this is the standard form of a straight line, nice and tidy. "
    '<draw>{"shape":"math","on":"board","at":[30,60],"latex":"ax + by = c. done"}</draw> '
    "move a x across, then divide by b, and y is on its own. the slope is minus a over b, which is 2.5 here. "
    "with a equals two and b one, it crosses y at four and x at two. "
    "and that is the whole idea. [POINT:none]"
)


def stream_in_pieces(text: str, piece_length: int):
    for end_index in range(piece_length, len(text) + piece_length, piece_length):
        yield text[:end_index]


def test_segments_rebuild_the_whole_reply_exactly():
    segmenter = SpeechSegmenter()
    segments = []
    for accumulated_text in stream_in_pieces(REPLY, 7):
        segments.extend(segmenter.take_ready_segments(accumulated_text))
    segments.append(segmenter.take_final_segment(REPLY))
    assert "".join(segments) == REPLY
    assert len(segments) >= 3


def test_first_segment_is_short_so_speech_starts_fast():
    segmenter = SpeechSegmenter()
    first_segments = segmenter.take_ready_segments(REPLY)
    assert first_segments[0] == "this is the standard form of a straight line, nice and tidy."


def test_never_cuts_inside_a_draw_tag():
    segmenter = SpeechSegmenter()
    for segment in segmenter.take_ready_segments(REPLY):
        assert segment.count("<draw>") == segment.count("</draw>")


def test_a_drawing_stays_with_the_words_after_it():
    segmenter = SpeechSegmenter()
    segments = segmenter.take_ready_segments(REPLY)
    assert segments[1].lstrip().startswith("<draw>")


def test_decimal_points_and_unfinished_sentences_are_not_cut():
    assert find_segment_end("the answer is 2.5 exactly and that is all", 0, 5) is None
    # The full stop has arrived, but not the space after it yet: it might still be "3.5".
    assert find_segment_end("the value is three point 3.", 0, 5) is None
    assert find_segment_end("the value is three. next", 0, 5) == len("the value is three.")


def test_nothing_is_handed_out_twice():
    segmenter = SpeechSegmenter()
    first_round = segmenter.take_ready_segments(REPLY)
    assert segmenter.take_ready_segments(REPLY) == []
    assert first_round
