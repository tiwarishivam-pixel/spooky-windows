from spooky.ai.drawing_script_parser import MAXIMUM_LABEL_LENGTH, parse_drawing_script
from spooky.ai.point_tag_parser import parse_pointing_tag


def test_reply_without_drawings_is_unchanged():
    parse_result = parse_drawing_script("html is the skeleton of a web page. [POINT:none]")
    assert parse_result.spoken_text == "html is the skeleton of a web page. [POINT:none]"
    assert parse_result.drawing_commands == []


def test_tags_are_removed_and_each_drawing_knows_which_words_it_belongs_to():
    parse_result = parse_drawing_script(
        'here is the triangle. <draw>{"shape":"line","points":[[10,10],[10,50],[60,50],[10,10]]}</draw>'
        ' this corner is the right angle. <draw>{"shape":"rect","box":[10,40,20,50]}</draw> neat.'
    )
    assert parse_result.spoken_text == "here is the triangle. this corner is the right angle. neat."
    triangle, corner = parse_result.drawing_commands
    assert triangle.shape == "line" and corner.shape == "rect"
    assert triangle.points == ((10.0, 10.0), (10.0, 50.0), (60.0, 50.0), (10.0, 10.0))
    assert parse_result.spoken_text[triangle.speech_character_offset :].startswith("this corner")
    assert parse_result.spoken_text[corner.speech_character_offset :].startswith("neat.")


def test_label_at_the_very_start_begins_with_the_speech():
    parse_result = parse_drawing_script('<draw>{"shape":"label","at":[100,40],"text":"hypotenuse"}</draw> look at this.')
    assert parse_result.spoken_text == "look at this."
    label = parse_result.drawing_commands[0]
    assert label.shape == "label" and label.speech_character_offset == 0
    assert label.anchor == (100.0, 40.0) and label.text == "hypotenuse"


def test_older_shape_names_read_as_their_clicky_style_equivalent():
    parse_result = parse_drawing_script(
        '<draw>[{"shape":"text","at":[1,2],"text":"note"},{"shape":"circle","box":[0,0,9,9]},'
        '{"shape":"box","box":[0,0,9,9]}]</draw> ok'
    )
    assert [command.shape for command in parse_result.drawing_commands] == ["label", "ellipse", "rect"]


def test_labels_stay_short_and_need_text_and_a_position():
    parse_result = parse_drawing_script(
        '<draw>[{"shape":"label","at":[1,2],"text":"' + "word " * 20 + '"},'
        '{"shape":"label","at":[1,2]},{"shape":"label","text":"floating"}]</draw> ok'
    )
    (label,) = parse_result.drawing_commands
    assert len(label.text) <= MAXIMUM_LABEL_LENGTH


def test_one_tag_can_hold_several_drawings():
    parse_result = parse_drawing_script(
        'route: <draw>[{"shape":"curve","points":[[0,0],[50,20],[90,90]]},'
        '{"shape":"arrow","points":[[80,80],[90,90]]}]</draw> go this way.'
    )
    curve, arrow = parse_result.drawing_commands
    assert curve.shape == "curve" and arrow.shape == "arrow"
    assert curve.speech_character_offset == arrow.speech_character_offset


def test_malformed_and_unknown_drawings_are_skipped_but_never_spoken():
    parse_result = parse_drawing_script(
        'one <draw>{"shape":"line","points":[[1,1]</draw> two <draw>{"shape":"board"}</draw>'
        ' three <draw>{"shape":"arrow","points":[[1,1]]}</draw> four'
    )
    assert parse_result.spoken_text == "one two three four"
    assert parse_result.drawing_commands == []


def test_unclosed_tag_at_the_end_is_not_spoken():
    parse_result = parse_drawing_script('this square is c squared. <draw>{"shape":"rect","box":[1,2')
    assert parse_result.spoken_text == "this square is c squared."


def test_box_corners_in_any_order_and_screen_number():
    parse_result = parse_drawing_script('<draw>{"shape":"region","box":[50,50,10,10],"screen":2}</draw> hi')
    region = parse_result.drawing_commands[0]
    assert region.shape == "region" and region.screen_number == 2
    # Corners given in any order become left, top, right, bottom.
    assert region.box == (10.0, 10.0, 50.0, 50.0)


def test_point_tag_still_parses_after_drawings_are_removed():
    parse_result = parse_drawing_script(
        'click here <draw>{"shape":"ellipse","box":[10,10,40,40]}</draw> to save. [POINT:25,25:save button]'
    )
    pointing = parse_pointing_tag(parse_result.spoken_text)
    assert pointing.spoken_text == "click here to save."
    assert pointing.coordinate_in_screenshot_pixels == (25.0, 25.0)


def test_clear_needs_nothing_else():
    parse_result = parse_drawing_script('first part. <draw>{"shape":"clear"}</draw> now the second part.')
    assert [command.shape for command in parse_result.drawing_commands] == ["clear"]
