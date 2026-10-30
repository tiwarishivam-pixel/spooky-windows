import datetime

from spooky.ai.claude_vision_client import (
    ConversationExchange,
    LabeledImage,
    build_request_messages,
    describe_local_date_and_time,
)

SCREENSHOT = LabeledImage(image_bytes=b"\xff\xd8 current", label="screen 1 (primary focus)")
EARLIER_SCREENSHOT = LabeledImage(image_bytes=b"\xff\xd8 earlier", label="screen 1 (primary focus)")


def test_date_and_time_reads_like_a_person_would_say_it():
    india_time = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "India Standard Time")
    moment = datetime.datetime(2026, 10, 30, 14, 5, tzinfo=india_time)
    assert describe_local_date_and_time(moment) == "Friday, 30 October 2026, 2:05 PM (India Standard Time, UTC+05:30)"


def test_current_question_carries_screens_then_date_then_question():
    messages = build_request_messages([SCREENSHOT], [], "what is this?", "Friday, 30 October 2026, 2:05 PM")
    content_blocks = messages[-1]["content"]
    assert [block["type"] for block in content_blocks] == ["image", "text", "text", "text"]
    assert "Friday, 30 October 2026" in content_blocks[2]["text"]
    assert content_blocks[3]["text"] == "what is this?"


def test_earlier_screen_rides_along_with_the_question_it_belonged_to():
    history = [
        ConversationExchange("first question", "first answer"),
        ConversationExchange("what's on this page?", "a pricing table", screenshot_images=(EARLIER_SCREENSHOT,)),
    ]
    messages = build_request_messages([SCREENSHOT], history, "what was on the page i just left?", "now")
    assert messages[0] == {"role": "user", "content": "first question"}
    earlier_question_blocks = messages[2]["content"]
    assert earlier_question_blocks[0]["type"] == "image"
    assert earlier_question_blocks[1]["text"].startswith("earlier screen")
    assert earlier_question_blocks[2]["text"] == "what's on this page?"
    assert messages[3] == {"role": "assistant", "content": "a pricing table"}
    assert len(messages) == 5
