import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

application = QApplication.instance() or QApplication([])

from spooky.actions.computer_driver import ComputerActionError, parse_key_combination, screenshot_to_screen_point  # noqa: E402
from spooky.actions.quick_actions import QuickAction, find_start_menu_shortcut, parse_quick_action  # noqa: E402
from spooky.ai.reply_actions import read_reply_actions, read_yes_or_no, remove_action_tags  # noqa: E402
from spooky.ai.speech_segmenter import SpeechSegmenter  # noqa: E402
from spooky.core.action_center import ActionCenter  # noqa: E402
from spooky.core.background_agents import BackgroundAgentJob, run_background_agent, safe_file_name, unused_file_path  # noqa: E402
from spooky.core.computer_use_session import (  # noqa: E402
    MAXIMUM_STEPS,
    NOT_EXECUTED_TEXT,
    build_tool_results,
    run_computer_use_task,
)
from spooky.core.task_recovery import TaskRecoveryStore  # noqa: E402
from spooky.screen.screen_capture import ScreenCapture  # noqa: E402
from spooky.ui.action_card import ActionCardStack  # noqa: E402


def quick_record(action, target):
    return json.dumps({"action": action, "target": target})


# --- Reading what the reply asks for


def test_tags_are_read_and_never_spoken():
    reply = 'opening that now. [POINT:none] <do>{"action": "open_url", "target": "https://youtube.com"}</do>'
    assert remove_action_tags(reply) == "opening that now. [POINT:none]"
    assert read_reply_actions(reply).quick_action_records == ('{"action": "open_url", "target": "https://youtube.com"}',)


def test_drive_and_agent_tags():
    reply = '<drive>fill in the form</drive><agent>{"title": "Laptops", "task": "compare laptops"}</agent>'
    actions = read_reply_actions(reply)
    assert actions.drive_task == "fill in the form"
    assert actions.agent_request.title == "Laptops"
    assert read_reply_actions("just words").is_empty


def test_a_broken_agent_record_is_ignored():
    assert read_reply_actions("<agent>not json</agent>").agent_request is None


def test_a_piece_is_never_cut_inside_these_tags():
    segmenter = SpeechSegmenter()
    reply = 'this sentence is long enough to be spoken by itself. <do>{"target": "a. b. c. d. e."}</do> more'
    assert segmenter.take_ready_segments(reply) == ["this sentence is long enough to be spoken by itself."]


@pytest.mark.parametrize("words, answer", [("yes", True), ("Yes, please.", True), ("okay", True), ("no", False), ("not now", False), ("what's the weather like today", None), ("no I want to know about the other thing", None)])
def test_yes_or_no(words, answer):
    assert read_yes_or_no(words) is answer


# --- Quick actions stay narrow


@pytest.mark.parametrize(
    "action, target",
    [
        ("open_url", "file:///C:/Windows/System32/cmd.exe"),
        ("open_url", "ms-msdt:/id PCWDiagnostic"),
        ("open_url", "javascript:alert(1)"),
        ("open_url", "not a url"),
        ("open_app", "C:\\Windows\\System32\\cmd.exe"),
        ("open_app", "..\\..\\evil"),
        ("open_settings", "bluetooth & calc.exe"),
        ("media", "format_disk"),
        ("run_command", "del /s *"),
    ],
)
def test_anything_outside_the_allowed_actions_is_refused(action, target):
    assert parse_quick_action(quick_record(action, target)) is None


def test_broken_records_are_refused():
    assert parse_quick_action("not json") is None
    assert parse_quick_action('{"action": "open_url"}') is None


def test_allowed_actions_are_read():
    assert parse_quick_action(quick_record("open_url", "https://youtube.com")) == QuickAction("open_url", "https://youtube.com")
    assert parse_quick_action(quick_record("open_app", "Spotify")).kind == "open_app"
    assert parse_quick_action(quick_record("open_settings", "network-wifi")).kind == "open_settings"


def test_the_card_shows_the_real_host():
    # Looks like one site, goes to another.
    action = QuickAction("open_url", "https://paypal.com.evil.example/login")
    assert "paypal.com.evil.example" in action.describe()
    action = QuickAction("open_url", "https://paypal.com@evil.example/")
    assert "evil.example" in action.describe()


def test_media_and_volume_never_ask_but_opening_things_does():
    assert not QuickAction("volume", "up").needs_permission
    assert not QuickAction("media", "next").needs_permission
    assert QuickAction("open_url", "https://a.example").needs_permission
    assert QuickAction("open_app", "spotify").needs_permission


def test_app_lookup_prefers_an_exact_name_and_skips_uninstallers(tmp_path):
    (tmp_path / "Spotify").mkdir()
    for name in ("Spotify/Uninstall Spotify.lnk", "Spotify/Spotify.lnk", "Spotify Tools.lnk"):
        (tmp_path / name).touch()
    assert find_start_menu_shortcut("spotify", [tmp_path]).name == "Spotify.lnk"
    (tmp_path / "Spotify" / "Spotify.lnk").unlink()
    assert find_start_menu_shortcut("spotify", [tmp_path]).name == "Spotify Tools.lnk"
    assert find_start_menu_shortcut("not installed", [tmp_path]) is None


# --- The driver's plain parts


def make_capture(geometry=QRect(0, 0, 1920, 1080), ratio=1.5):
    return ScreenCapture(
        jpeg_image_bytes=b"\xff\xd8", label="", is_cursor_screen=True, screen_geometry=geometry,
        screenshot_width_in_pixels=1280, screenshot_height_in_pixels=720, full_resolution_image=None, device_pixel_ratio=ratio,
    )


def test_screenshot_pixels_map_to_physical_screen_pixels():
    # 1280 wide over a 1920 logical screen at 150%: 640 is logical 960, physical 1440.
    assert screenshot_to_screen_point([640, 360], make_capture()) == (1440, 810)


def test_a_second_monitor_keeps_its_origin():
    assert screenshot_to_screen_point([0, 0], make_capture(QRect(1920, 0, 1920, 1080), 1.0)) == (1920, 0)


def test_coordinates_off_the_screenshot_are_refused():
    for coordinate in ([1280, 0], [0, 720], [-1, 5]):
        with pytest.raises(ComputerActionError):
            screenshot_to_screen_point(coordinate, make_capture())


def test_key_combinations():
    assert parse_key_combination("ctrl+s") == [0x11, 0x53]
    assert parse_key_combination("Return") == [0x0D]
    assert parse_key_combination("ctrl+shift+Page_Down") == [0x11, 0x10, 0x22]
    with pytest.raises(ComputerActionError):
        parse_key_combination("hyper+q")


# --- The computer-use loop


class ModelBlock(SimpleNamespace):
    def model_dump(self, exclude_none=False):
        return vars(self)


def tool_use(block_id, name, tool_input=None):
    return ModelBlock(type="tool_use", id=block_id, name=name, input=tool_input or {})


def text_block(text):
    return ModelBlock(type="text", text=text)


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []
        self.reported_statuses = []
        self.has_started = False
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **arguments):
        self.has_started = True
        self.requests.append(arguments)
        return next(self.responses)

    def report_status(self, status):
        if self.has_started:
            self.reported_statuses.append(status)


def response_with(*blocks, stop_reason="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


def test_every_action_is_answered_and_nothing_runs_after_a_failure():
    ran = []

    def run_action(name, tool_input):
        ran.append(name)
        if name == "left_click":
            raise ComputerActionError("outside the screenshot")
        return "OK"

    results = build_tool_results([tool_use("1", "mouse_move"), tool_use("2", "left_click"), tool_use("3", "type")], run_action, lambda: False)
    assert ran == ["mouse_move", "left_click"]
    assert [result.get("is_error", False) for result in results] == [False, True, True]
    assert results[2]["content"] == NOT_EXECUTED_TEXT
    assert all(result["toolset_name"] == "computer" for result in results)


def test_taking_over_stops_before_the_next_action():
    ran = []
    stopped = []

    def run_action(name, tool_input):
        ran.append(name)
        stopped.append(True)
        return "OK"

    client = FakeClient([response_with(tool_use("1", "left_click"), tool_use("2", "type", {"text": "x"}))])
    result = run_computer_use_task(client, "a task", run_action, lambda: bool(stopped))
    assert ran == ["left_click"]
    assert result.was_stopped_by_user
    assert client.reported_statuses == ["cancelled"]


def test_it_stops_before_anything_if_already_stopped():
    client = FakeClient([])
    assert run_computer_use_task(client, "a task", lambda name, tool_input: "OK", lambda: True).was_stopped_by_user
    assert client.requests == []
    assert client.reported_statuses == []


def test_it_finishes_with_what_claude_says():
    client = FakeClient([response_with(tool_use("1", "left_click")), response_with(text_block("all done."), stop_reason="end_turn")])
    result = run_computer_use_task(client, "a task", lambda name, tool_input: "OK", lambda: False)
    assert result.spoken_summary == "all done."
    assert client.requests[0]["tools"][0]["type"] == "computer_toolset_20260801"
    assert client.reported_statuses == ["completed"]


def test_it_can_never_run_past_its_limit():
    responses = [response_with(tool_use(str(number), "left_click")) for number in range(MAXIMUM_STEPS + 5)]
    client = FakeClient(responses)
    result = run_computer_use_task(client, "a task", lambda name, tool_input: "OK", lambda: False)
    assert len(client.requests) == MAXIMUM_STEPS
    assert "stopped" in result.spoken_summary
    assert result.was_paused
    assert client.reported_statuses == ["paused"]


def test_computer_task_checkpoint_is_encrypted_and_resumes_with_fresh_screen_context(tmp_path):
    store = TaskRecoveryStore(
        tmp_path / "recovery",
        protect=lambda value: bytes(byte ^ 0x5A for byte in value),
        unprotect=lambda value: bytes(byte ^ 0x5A for byte in value),
    )
    capture = make_capture()
    responses = [response_with(tool_use("0", "screenshot"))]
    responses.extend(response_with(tool_use(str(number), "left_click")) for number in range(1, MAXIMUM_STEPS))
    client = FakeClient(responses)
    progress = []
    paused = run_computer_use_task(
        client, "rename the report", lambda name, tool_input: capture, lambda: False,
        recovery_store=store, on_step_completed=lambda step, total: progress.append((step, total)),
    )

    assert paused.was_paused and paused.checkpoint_id
    assert progress == [(step, MAXIMUM_STEPS) for step in range(1, MAXIMUM_STEPS + 1)]
    checkpoint_file = tmp_path / "recovery" / f"{paused.checkpoint_id}.task"
    assert b"rename the report" not in checkpoint_file.read_bytes()
    saved = store.load(paused.checkpoint_id)
    assert saved is not None and saved.steps_used == MAXIMUM_STEPS
    resumed_client = FakeClient([response_with(text_block("done"), stop_reason="end_turn")])
    done = run_computer_use_task(
        resumed_client, saved.task, lambda name, tool_input: capture, lambda: False,
        recovery_store=store, resume_checkpoint=saved,
    )

    assert done.spoken_summary == "done"
    assert store.load(saved.checkpoint_id) is None
    resumed_messages = resumed_client.requests[0]["messages"]
    assert any(
        isinstance(message.get("content"), str) and message["content"].startswith("This task is resuming")
        for message in resumed_messages
    )
    assert any(
        isinstance(block, dict) and "Earlier screenshot omitted" in str(block.get("content", ""))
        for message in resumed_messages
        for block in (message.get("content", []) if isinstance(message.get("content"), list) else [])
    )


def test_it_stops_after_too_many_screenshots():
    responses = [response_with(tool_use(str(number), "screenshot")) for number in range(MAXIMUM_STEPS)]
    client = FakeClient(responses)
    capture = make_capture()
    result = run_computer_use_task(client, "a task", lambda name, tool_input: capture, lambda: False)
    assert len(client.requests) == MAXIMUM_STEPS
    assert "stopped" in result.spoken_summary
    assert client.reported_statuses == ["paused"]


def test_a_refusal_ends_it():
    client = FakeClient([response_with(stop_reason="refusal")])
    assert "can't" in run_computer_use_task(client, "a task", lambda name, tool_input: "OK", lambda: False).spoken_summary
    assert client.reported_statuses == ["completed"]


# --- Background jobs


def test_file_names_are_made_safe_and_stay_in_the_folder(tmp_path):
    assert safe_file_name("..\\..\\Windows\\evil: name?.exe") == "Windowsevil name.exe"
    assert safe_file_name("???") == "Spooky result"
    path = unused_file_path(tmp_path, "../../outside")
    assert path.parent == tmp_path
    path.touch()
    assert unused_file_path(tmp_path, "../../outside").name.endswith("(2).md")


def run_job(monkeypatch, tmp_path, responses, stop=False):
    monkeypatch.setattr("spooky.core.background_agents.CANCEL_WINDOW_SECONDS", 0.0)
    job = BackgroundAgentJob(title="Laptops", task="compare")
    if stop:
        job.stop_event.set()
    finished = []
    client = FakeClient(responses)
    run_background_agent(client, job, tmp_path, finished.append)
    assert finished == [job]
    return job, client


def test_a_job_saves_its_result(monkeypatch, tmp_path):
    job, client = run_job(monkeypatch, tmp_path, [response_with(text_block("the answer"), stop_reason="end_turn")])
    assert "the answer" in job.result_file_path.read_text("utf-8")
    # Web tools only.
    assert {tool["name"] for tool in client.requests[0]["tools"]} == {"web_search", "web_fetch"}
    assert client.reported_statuses == ["completed"]


def test_a_paused_job_carries_on(monkeypatch, tmp_path):
    job, client = run_job(monkeypatch, tmp_path, [response_with(stop_reason="pause_turn"), response_with(text_block("done"), stop_reason="end_turn")])
    assert len(client.requests) == 2 and job.result_file_path is not None


def test_background_job_checkpoints_and_resumes_after_its_continuation_limit(monkeypatch, tmp_path):
    monkeypatch.setattr("spooky.core.background_agents.CANCEL_WINDOW_SECONDS", 0.0)
    monkeypatch.setattr("spooky.core.background_agents.MAXIMUM_CONTINUATIONS", 2)
    store = TaskRecoveryStore(tmp_path / "recovery", protect=lambda value: value, unprotect=lambda value: value)
    first = BackgroundAgentJob(title="Laptops", task="compare three laptops")
    first_client = FakeClient([response_with(stop_reason="pause_turn"), response_with(stop_reason="pause_turn")])
    progress = []
    run_background_agent(first_client, first, tmp_path, lambda job: None, store, on_progress=lambda step, total: progress.append((step, total)))

    assert first.was_paused and first.recovery_checkpoint_id
    assert progress == [(1, 2), (2, 2)]
    checkpoint = store.load(first.recovery_checkpoint_id)
    assert checkpoint is not None and checkpoint.steps_used == 2
    resumed = BackgroundAgentJob(title=checkpoint.title, task=checkpoint.task)
    resumed_client = FakeClient([response_with(text_block("the comparison"), stop_reason="end_turn")])
    run_background_agent(resumed_client, resumed, tmp_path, lambda job: None, store, checkpoint)

    assert resumed.result_file_path is not None
    assert "the comparison" in resumed.result_file_path.read_text("utf-8")
    assert store.load(checkpoint.checkpoint_id) is None
    assert first_client.reported_statuses == ["paused"]
    assert resumed_client.reported_statuses == ["completed"]


def test_stopping_inside_the_cancel_window_spends_nothing(monkeypatch, tmp_path):
    job, client = run_job(monkeypatch, tmp_path, [], stop=True)
    assert client.requests == [] and job.result_file_path is None
    assert client.reported_statuses == []


@pytest.mark.parametrize("failure, expected", [
    (ConnectionError, "Couldn’t connect to Anthropic. Check your connection."),
    (RuntimeError, "Could not complete the job."),
])
def test_a_failed_job_reports_it(monkeypatch, tmp_path, caplog, failure, expected):
    def raise_error(**arguments):
        raise failure("private request data")

    monkeypatch.setattr("spooky.core.background_agents.CANCEL_WINDOW_SECONDS", 0.0)
    job = BackgroundAgentJob(title="x", task="y")
    finished = []
    run_background_agent(SimpleNamespace(messages=SimpleNamespace(create=raise_error)), job, tmp_path, finished.append)
    assert job.error_message == expected and finished == [job]
    assert "private request data" not in caplog.text


# --- The permission logic, with the real cards


class FakePreferences:
    def __init__(self):
        self.always_allowed_actions = []


def make_center(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr("spooky.core.action_center.ActionCenter._run_quick_action_safely", lambda self, quick_action: ran.append(quick_action.target))
    started = threading.Event()
    monkeypatch.setattr("spooky.core.action_center.threading.Thread", lambda target, args=(), **kwargs: SimpleNamespace(start=lambda: (target(*args), started.set())))
    said = []
    center = ActionCenter(
        create_task_client=lambda: None, main_thread_invoker=None, user_preferences=FakePreferences(),
        card_stack=ActionCardStack(None, lambda: 0), capture_screen=lambda: None, say_line=said.append, results_folder=Path(tmp_path),
    )
    return center, ran, said


def do_tag(target="https://example.com"):
    return read_reply_actions(f"<do>{quick_record('open_url', target)}</do>")


def test_nothing_happens_until_the_user_says_yes(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(do_tag())
    assert ran == []
    assert center.handle_user_words("yes") is True
    assert ran == ["https://example.com"]


def test_saying_no_does_nothing(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(do_tag())
    assert center.handle_user_words("no thanks") is True
    assert ran == []


def test_other_words_are_a_question_and_the_card_stays(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(do_tag())
    assert center.handle_user_words("what's the weather like in pune") is False
    assert ran == [] and center.answer_permission is not None


def test_words_with_no_card_up_are_just_a_question(monkeypatch, tmp_path):
    center, _, _ = make_center(monkeypatch, tmp_path)
    assert center.handle_user_words("yes") is False


def test_a_new_request_turns_the_old_one_into_a_no(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(do_tag("https://first.example"))
    center.handle_reply_actions(do_tag("https://second.example"))
    center.handle_user_words("yes")
    assert ran == ["https://second.example"]


def test_always_allow_is_remembered_for_that_kind_only(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.user_preferences.always_allowed_actions = ["open_url"]
    center.handle_reply_actions(do_tag())
    assert ran == ["https://example.com"]
    center.handle_reply_actions(read_reply_actions(f"<do>{quick_record('open_app', 'spotify')}</do>"))
    assert ran == ["https://example.com"]


def test_driving_always_asks_and_offers_no_always_allow(monkeypatch, tmp_path):
    center, _, _ = make_center(monkeypatch, tmp_path)
    center.user_preferences.always_allowed_actions = ["open_url", "open_app", "drive"]
    started = []
    monkeypatch.setattr(center, "_start_driving", started.append)
    center.handle_reply_actions(read_reply_actions("<drive>fill in the form</drive>"))
    assert started == []
    assert "fill in the form" in center.permission_card.title_label.text()
    assert "Esc" in center.permission_card.body_label.text()
    button_texts = [center.permission_card.button_row.itemAt(index).widget().text() for index in range(center.permission_card.button_row.count()) if center.permission_card.button_row.itemAt(index).widget()]
    assert "Always allow" not in button_texts
    center.handle_user_words("yes")
    assert started == ["fill in the form"]


def test_a_quiet_card_turns_into_a_no(monkeypatch, tmp_path):
    center, ran, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(do_tag())
    center.permission_timer.timeout.emit()
    assert ran == [] and center.answer_permission is None


def test_card_text_is_never_read_as_markup(monkeypatch, tmp_path):
    center, _, _ = make_center(monkeypatch, tmp_path)
    center.handle_reply_actions(read_reply_actions("<drive><b>click here</b></drive>"))
    from PySide6.QtCore import Qt

    assert center.permission_card.title_label.textFormat() == Qt.TextFormat.PlainText
    center.handle_user_words("no")




def test_sheet_results_are_local_and_formula_safe(monkeypatch, tmp_path):
    import csv
    import json

    from spooky.core.background_agents import recent_results, spreadsheet_csv

    data = {"rows": [["Name", "City"], ["A, B", "दिल्ली"], ["  =1+2", "@test"]]}
    response = response_with(text_block(json.dumps(data)), stop_reason="end_turn")
    job, _ = run_job(monkeypatch, tmp_path, [response])
    assert job.result_file_path.suffix == ".csv"
    with job.result_file_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows == [["Name", "City"], ["A, B", "दिल्ली"], ["'=1+2", "'@test"]]
    assert spreadsheet_csv('{"rows":[["header"],["x","y"]]}') is None
    (tmp_path / "ignore.exe").touch()
    assert recent_results(tmp_path) == [job.result_file_path]
    another, _ = run_job(monkeypatch, tmp_path, [response])
    assert another.result_file_path.name == "Laptops (2).csv"
