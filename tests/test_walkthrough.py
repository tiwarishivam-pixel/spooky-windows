import json

import pytest
from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import spooky.core.walkthrough_controller as controller_module
from spooky.ai.speech_segmenter import SpeechSegmenter
from spooky.ai.teaching_intent import TeachingIntent, teaching_intent
from spooky.ai.walkthrough_ledger import (
    MAXIMUM_DETAILED_COMPLETED_STEPS,
    StepReport,
    WalkthroughLedger,
    WalkthroughStep,
    extract_step_report,
    is_explicit_walkthrough_request,
    is_resume_request,
    is_stop_request,
)
from spooky.core.walkthrough_controller import (
    WalkthroughController,
    WalkthroughPhase,
    WalkthroughTarget,
    is_click_on_target,
)
from spooky.screen.screen_capture import ScreenCapture
from spooky.screen.ui_automation_lookup import ControlUnderPoint


def step_record(**fields) -> str:
    return f"<step>{json.dumps(fields)}</step>"


def test_explicit_walkthrough_phrases_are_distinct_from_inferred_intent():
    assert is_explicit_walkthrough_request("Walk me through changing this setting")
    assert is_explicit_walkthrough_request("Show me step-by-step how to do this")
    assert is_explicit_walkthrough_request("Let's do this one step at a time")
    assert not is_explicit_walkthrough_request("How do I change this setting?")
    assert not is_explicit_walkthrough_request("Can you explain the setting?")


@pytest.mark.parametrize("question", [
    "Show request in Instagram", "Show me message requests on Instagram",
    "How do I change this setting?", "Teach me how to use Excel",
    "Where can I find the export button?", "Instagram par requests dikhao",
    "इंस्टाग्राम में रिक्वेस्ट कहाँ है?", "Ek ek step batao",
])
def test_guidance_does_not_require_magic_words(question):
    assert teaching_intent(question) == TeachingIntent.GUIDANCE


@pytest.mark.parametrize("question", [
    "Teach me binary search step by step", "Solve 2x + 3 = 11", "Explain this code",
    "How do I solve this equation?", "ye graph samjhao", "ये समझाओ",
])
def test_learning_is_separate_from_guidance(question):
    assert teaching_intent(question) == TeachingIntent.LESSON


@pytest.mark.parametrize("question", [
    "Don't guide me through settings", "Just tell me where is the button",
    "Instagram requests mat dikhao", "गाइड मत करना", "Explain without drawings",
])
def test_guidance_opt_out(question):
    assert teaching_intent(question) == TeachingIntent.ANSWER_ONLY


@pytest.mark.parametrize("question", [
    "What is the capital of Peru?", "Write a reply explaining this", "Open settings",
    "Find me the best laptops and write it up", "Can you research how to install Python?",
])
def test_ordinary_answers_and_actions_are_preserved(question):
    assert teaching_intent(question) == TeachingIntent.GENERAL


# MARK: Step records


def test_step_record_is_removed_and_read():
    reply = (
        "let's turn on dark mode. first open settings. [POINT:40,20:settings] "
        + step_record(goal="turn on dark mode", plan=["open settings", "appearance", "dark mode"], instruction="open settings", target="settings", kind="click", expect="the settings page")
    )
    spoken_text, report = extract_step_report(reply)
    assert spoken_text == "let's turn on dark mode. first open settings. [POINT:40,20:settings]"
    assert report.goal == "turn on dark mode" and report.plan == ("open settings", "appearance", "dark mode")
    assert report.step == WalkthroughStep(instruction="open settings", target_label="settings", kind="click", expect="the settings page")
    assert not report.is_done


def test_done_record_and_unreadable_records():
    assert extract_step_report("all set! [POINT:none] " + step_record(done=True))[1].is_done
    spoken_text, report = extract_step_report("hi <step>{not json</step> there")
    assert spoken_text == "hi there" and report is None
    # A reply cut off inside the record never reads the JSON out.
    assert extract_step_report('click it. <step>{"instruction": "cli')[0] == "click it."
    assert extract_step_report("no record here")[1] is None


def test_unknown_kind_falls_back_to_click():
    _, report = extract_step_report(step_record(instruction="press save", kind="tap"))
    assert report.step.kind == "click"


def test_speech_pieces_never_end_inside_a_step_record():
    segmenter = SpeechSegmenter()
    reply = 'good, that worked. now open the appearance tab on the left. [POINT:10,10:appearance] <step>{"instruction": "open appearance. then wait. ok?", "target": "appearance"}</step>'
    pieces = segmenter.take_ready_segments(reply[:-20])
    assert all("<step>" not in piece or "</step>" in piece for piece in pieces)
    assert "instruction" not in "".join(pieces)


# MARK: Ledger


def test_ledger_keeps_a_short_log_on_long_tasks():
    ledger = WalkthroughLedger(goal="a long task")
    for step_number in range(60):
        ledger.record_completed_step(f"step {step_number}")
    assert ledger.completed_step_count == 60
    assert len(ledger.completed_steps) == MAXIMUM_DETAILED_COMPLETED_STEPS
    prompt_text = ledger.to_prompt_text()
    assert "steps done so far: 60" in prompt_text and "step 59" in prompt_text and "step 0\n" not in prompt_text


def test_ledger_applies_reports_and_survives_a_restart(tmp_path):
    ledger = WalkthroughLedger(goal="turn on dark mode")
    ledger.apply_step_report(StepReport(goal="", plan=("a", "b"), step=WalkthroughStep("open settings", "settings"), is_done=False))
    ledger.record_failed_attempt("open settings: clicked help instead")
    ledger_file_path = tmp_path / "walkthrough.json"
    ledger.save(ledger_file_path)
    restored_ledger = WalkthroughLedger.load(ledger_file_path)
    assert restored_ledger == ledger
    assert "tried and didn't work" in restored_ledger.to_prompt_text()
    ledger.apply_step_report(StepReport(goal="", plan=(), step=None, is_done=True))
    assert ledger.is_finished and ledger.current_step is None and ledger.plan == ["a", "b"]


def test_stop_and_continue_phrases():
    assert is_stop_request("Stop.") and is_stop_request("hey spooky, never mind")
    assert not is_stop_request("stop sharing my screen, how do I do that")
    assert is_resume_request("Continue") and is_resume_request("hey spooky, keep going")
    assert not is_resume_request("continue writing this email for me")


# MARK: Click check


@pytest.fixture(scope="module")
def fake_screen_capture():
    QApplication.instance() or QApplication([])
    return ScreenCapture(
        jpeg_image_bytes=b"",
        label="",
        is_cursor_screen=True,
        screen_geometry=QRect(0, 0, 1280, 720),
        screenshot_width_in_pixels=1280,
        screenshot_height_in_pixels=720,
        full_resolution_image=QImage(1920, 1080, QImage.Format.Format_RGB32),
        device_pixel_ratio=1.5,
    )


def test_click_inside_the_controls_edges_counts(fake_screen_capture):
    save_button = ControlUnderPoint(name="Save", control_type="button", left=300, top=150, right=390, bottom=190)
    target = WalkthroughTarget(label="save button", position=QPointF(230, 113), control=save_button, screen_capture=fake_screen_capture)
    assert is_click_on_target(310, 160, target, [])
    assert is_click_on_target(394, 160, target, [])  # a few pixels off the edge still means it
    assert not is_click_on_target(420, 160, target, [])


def test_without_edges_a_named_control_or_a_close_click_counts(fake_screen_capture):
    target = WalkthroughTarget(label="dark mode", position=QPointF(400, 300), control=None, screen_capture=fake_screen_capture)
    dark_mode_switch = ControlUnderPoint(name="Dark mode", control_type="button", left=0, top=0, right=10, bottom=10)
    assert is_click_on_target(900, 900, target, [dark_mode_switch])
    assert is_click_on_target(400 * 1.5 + 20, 300 * 1.5, target, [])
    assert not is_click_on_target(400 * 1.5 + 200, 300 * 1.5, target, [])


# MARK: Controller


class ImmediateInvoker:
    def run_later(self, function_to_run):
        function_to_run()


class Recorder:
    def __init__(self):
        self.step_requests, self.markers, self.nudges, self.spoken_lines = [], [], [], []
        self.stop_count = 0


@pytest.fixture
def walkthrough(monkeypatch, tmp_path, fake_screen_capture):
    monkeypatch.setattr(controller_module.ClickWatcher, "start", lambda self: None)
    monkeypatch.setattr(controller_module.ClickWatcher, "stop", lambda self: None)
    monkeypatch.setattr(controller_module, "wait_for_screen_to_settle", lambda area, stop_event: True)

    class ImmediateThread:
        def __init__(self, target, name=None, daemon=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(controller_module.threading, "Thread", ImmediateThread)
    recorder = Recorder()
    controller = WalkthroughController(
        main_thread_invoker=ImmediateInvoker(),
        ledger_file_path=tmp_path / "walkthrough.json",
        request_step=recorder.step_requests.append,
        show_target_marker=lambda box, geometry: recorder.markers.append(box),
        clear_target_marker=lambda: recorder.markers.append(None),
        nudge_towards=lambda position, text: recorder.nudges.append(text),
        stop_speaking=lambda: setattr(recorder, "stop_count", recorder.stop_count + 1),
        say_short_line=recorder.spoken_lines.append,
    )
    first_step = WalkthroughStep(instruction="open settings", target_label="settings", kind="click", expect="settings page")
    controller.start(StepReport(goal="turn on dark mode", plan=("settings", "appearance", "dark mode"), step=first_step, is_done=False), "how do i turn on dark mode", "saved-task")
    settings_button = ControlUnderPoint(name="Settings", control_type="button", left=60, top=30, right=180, bottom=75)
    controller.set_target(WalkthroughTarget("settings", QPointF(80, 35), settings_button, fake_screen_capture))
    return controller, recorder


def test_clicking_the_target_moves_to_the_next_step(walkthrough, monkeypatch):
    controller, recorder = walkthrough
    monkeypatch.setattr(controller_module, "is_point_on_own_window", lambda x, y: False)
    monkeypatch.setattr(controller_module, "find_controls_at_physical_point", lambda x, y: [])
    assert controller.phase == WalkthroughPhase.WAITING_FOR_ACTION and recorder.markers[-1] is not None
    controller._handle_click(100, 50)
    assert controller.ledger.completed_steps == ["open settings"]
    assert recorder.step_requests == ["the user clicked 'settings', as asked."]
    assert controller.phase == WalkthroughPhase.EXPLAINING_STEP and recorder.markers[-1] is None

    next_step = WalkthroughStep(instruction="open appearance", target_label="appearance")
    controller.handle_step_reply(StepReport(goal="", plan=(), step=next_step, is_done=False))
    assert controller.phase == WalkthroughPhase.WAITING_FOR_ACTION and controller.ledger.current_step == next_step
    controller.handle_step_reply(StepReport(goal="", plan=(), step=None, is_done=True))
    assert not controller.is_active and controller.ledger.is_finished
    assert controller.ledger.completed_steps == ["open settings", "open appearance"]


def test_a_click_elsewhere_gets_a_nudge_not_a_new_step(walkthrough, monkeypatch):
    controller, recorder = walkthrough
    monkeypatch.setattr(controller_module, "is_point_on_own_window", lambda x, y: False)
    help_button = ControlUnderPoint(name="Help", control_type="button", left=900, top=30, right=960, bottom=75)
    monkeypatch.setattr(controller_module, "find_controls_at_physical_point", lambda x, y: [help_button])
    controller._handle_click(920, 50)
    controller._handle_click(925, 52)
    assert recorder.nudges == ["this one"]  # once, not on every click
    assert recorder.step_requests == [] and controller.phase == WalkthroughPhase.WAITING_FOR_ACTION
    # If the screen then changes anyway, Spooky looks again and says what was clicked.
    controller.handle_screen_changed()
    assert "'Help'" in recorder.step_requests[-1]


def test_the_same_step_again_is_noted_as_a_failed_attempt(walkthrough):
    controller, recorder = walkthrough
    controller.handle_user_words("i can't find it")
    assert recorder.step_requests == ['the user said: "i can\'t find it"']
    controller.handle_step_reply(
        StepReport(goal="", plan=(), step=WalkthroughStep(instruction="open settings", target_label="gear icon"), is_done=False)
    )
    assert controller.ledger.completed_steps == []
    assert controller.ledger.failed_attempts == ['open settings: the user said: "i can\'t find it"']


def test_stop_ends_it_and_continue_resumes_it(walkthrough):
    controller, recorder = walkthrough
    controller.handle_user_words("stop")
    assert not controller.is_active and recorder.spoken_lines
    assert controller.has_resumable_walkthrough()
    old_task_id = controller.ledger.task_id
    assert controller.resume_saved()
    assert controller.phase == WalkthroughPhase.EXPLAINING_STEP and "continue" in recorder.step_requests[-1]
    assert controller.ledger.task_id == old_task_id


def test_enter_finishes_a_typing_step(walkthrough):
    controller, recorder = walkthrough
    controller.handle_step_reply(
        StepReport(goal="", plan=(), step=WalkthroughStep(instruction="type your name", kind="type"), is_done=False)
    )
    controller._handle_enter_key()
    assert "type your name" in controller.ledger.completed_steps
    assert recorder.step_requests[-1] == "the user typed and pressed enter."


def test_scrolling_moves_physical_click_area_and_logical_marker_together(walkthrough):
    controller, recorder = walkthrough
    controller.move_target(40, 100)
    assert controller.target.position == QPointF(120, 135)
    assert controller.target.marker_box() == (80, 120, 160, 150)
    assert not is_click_on_target(100, 50, controller.target, [])
    assert is_click_on_target(160, 200, controller.target, [])


def test_a_click_is_retried_when_the_page_did_not_change(walkthrough):
    controller, recorder = walkthrough
    controller._judge_click(100, 50, [], controller.ledger.current_step, controller.target)
    controller.handle_step_reply(StepReport("other goal", (), WalkthroughStep("open settings"), False))
    assert controller.ledger.goal == "turn on dark mode"
    assert controller.ledger.completed_step_count == 0
    assert controller.ledger.failed_attempts


def test_escape_stops_pending_step_and_ignores_late_reply(walkthrough):
    controller, recorder = walkthrough
    controller.handle_user_words("where?")
    controller.click_watcher.on_escape_key()
    controller.handle_step_reply(StepReport("", (), None, True))
    assert not controller.is_active and controller.has_resumable_walkthrough()
    assert recorder.stop_count == 1 and recorder.markers[-1] is None


def test_sign_in_pauses_capture_without_marking_goal_complete(walkthrough):
    controller, recorder = walkthrough
    controller.handle_step_reply(extract_step_report('<step>{"pause":true}</step>')[1])
    controller.handle_screen_changed()
    assert not controller.is_active and controller.has_resumable_walkthrough()
    assert recorder.step_requests == []


def test_auto_refresh_cannot_generate_unlimited_requests(walkthrough):
    controller, recorder = walkthrough
    for change in range(5):
        controller.handle_screen_changed()
        controller.handle_step_reply(None)
    assert len(recorder.step_requests) == 2
    assert not controller.is_active and controller.has_resumable_walkthrough()


@pytest.mark.parametrize("question", [
    "I can't find my downloads", "Where did my downloads go?", "Which tab do I click?",
    "Mujhe export nahi mil raha", "मुझे फ़ाइल नहीं दिख रही", "How do I draw a chart in Excel?",
])
def test_requests_to_find_something_are_guided(question):
    assert teaching_intent(question) == TeachingIntent.GUIDANCE


def test_analysis_uses_recent_context_only_for_followups():
    from spooky.ai.teaching_intent import analyze_request
    assert analyze_request("another example", TeachingIntent.LESSON).intent == TeachingIntent.LESSON
    assert analyze_request("another example").intent == TeachingIntent.GENERAL
    assert analyze_request("What next?", TeachingIntent.GUIDANCE).intent == TeachingIntent.GUIDANCE
    assert analyze_request("Open Notepad", TeachingIntent.LESSON).intent == TeachingIntent.GENERAL
    assert analyze_request("Explain in text only", TeachingIntent.LESSON).intent == TeachingIntent.ANSWER_ONLY
    assert analyze_request("Visualize how a stack works").wants_diagram
    assert analyze_request("Show me how a stack works").intent == TeachingIntent.LESSON


def test_online_diagrams_need_a_public_topic_from_the_current_question():
    from spooky.ai.teaching_intent import analyze_request
    assert analyze_request("Get a diagram of the water cycle from the internet").public_topic == "the water cycle"
    assert analyze_request("Fetch an online diagram of photosynthesis").public_topic == "photosynthesis"
    for question in ("Draw a water cycle diagram", "Get an online diagram of my account",
                     "Fetch an online diagram of it", "Don't show me an online diagram of photosynthesis",
                     "Fetch an online diagram of a@b.com", "Fetch an online diagram of this screen"):
        assert analyze_request(question, TeachingIntent.LESSON).public_topic is None


def test_enter_and_scroll_steps_check_the_screen(walkthrough):
    controller, recorder = walkthrough
    controller.handle_step_reply(StepReport("", (), WalkthroughStep("Press Enter", kind="enter"), False))
    controller._handle_enter_key()
    assert recorder.step_requests[-1] == "the user pressed enter."
    controller.handle_step_reply(StepReport("", (), WalkthroughStep("Scroll down", kind="scroll"), False))
    before = len(recorder.step_requests)
    controller.move_target(0, -45)
    controller.move_target(0, -45)
    assert len(recorder.step_requests) == before + 1


@pytest.mark.parametrize("question,expected", [
    ("How do I find the area of a circle?", TeachingIntent.LESSON),
    ("Help me find the value of x", TeachingIntent.LESSON),
    ("Find the diameter of a binary tree", TeachingIntent.LESSON),
    ("Find x when 2x + 3 = 11", TeachingIntent.LESSON),
    ("How do I find the export button?", TeachingIntent.GUIDANCE),
    ("Locate drafts in Gmail", TeachingIntent.GUIDANCE),
    ("How can I plot a graph in Excel?", TeachingIntent.GUIDANCE),
    ("How can I print this document?", TeachingIntent.GUIDANCE),
])
def test_distinguish_math_results_from_app_controls(question, expected):
    assert teaching_intent(question) == expected


def test_recover_only_actual_instructions_and_pause_for_private_input():
    from spooky.ai.walkthrough_ledger import recover_guided_step
    assert recover_guided_step("That is the type of account you have.", None) is None
    assert recover_guided_step("Now type budget and press Enter.", None).step.kind == "type"
    assert recover_guided_step("Enter your verification code.", None).pause
    _, report = extract_step_report(step_record(instruction="Type your password", kind="type"))
    assert report.pause and not report.step
    _, report = extract_step_report(step_record(instruction="Click the password settings", kind="click"))
    assert report.step.kind == "click" and not report.pause


@pytest.mark.parametrize("question", [
    "Hey Spooky, where's the export dropdown?",
    "How do I pin this extension to my toolbar?",
    "Pin this add-on in Brave",
    "How can I bevel an edge in Northwind Studio?",
    "Show me how to crop this clip step by step",
    "Show me the archive inside Acme Workbench Pro",
    "Where do I click to switch workspaces?",
    "Ye extension kaise pin karu?",
    "इस ऐप में फ़ाइल कैसे खोलें?",
])
def test_guidance_is_independent_of_product_name(question):
    assert teaching_intent(question) == TeachingIntent.GUIDANCE


def test_pointer_leaving_monitor_rechecks_instead_of_pointing_at_another_app(walkthrough):
    controller, recorder = walkthrough
    controller.move_target(-120, 0)
    controller.move_target(-120, 0)
    assert recorder.markers[-1] is None
    assert len(recorder.step_requests) == 1


def test_unknown_interface_does_not_override_teaching_actions_or_opt_out():
    assert teaching_intent("Explain how a browser extension works") == TeachingIntent.LESSON
    assert teaching_intent("Dont guide me through the toolbar") == TeachingIntent.ANSWER_ONLY
    assert teaching_intent("Write a tutorial on how to pin an extension") == TeachingIntent.GENERAL
