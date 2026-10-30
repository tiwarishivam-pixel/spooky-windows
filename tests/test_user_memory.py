from spooky.ai.speech_segmenter import SpeechSegmenter
from spooky.ai.user_memory import MAXIMUM_REMEMBERED_FACTS, UserMemory, is_safe_to_remember, split_memory_updates


def make_memory(tmp_path):
    return UserMemory(tmp_path / "memory.md", tmp_path / "recent.json")


def test_tags_come_out_of_the_reply():
    reply = "nice to meet you, sam. [POINT:none] <remember>their name is sam</remember><remember>studies physics</remember>"
    text, facts, things_to_forget = split_memory_updates(reply)
    assert text == "nice to meet you, sam. [POINT:none]"
    assert facts == ["their name is sam", "studies physics"]
    assert things_to_forget == []


def test_a_cut_off_tag_is_not_spoken():
    text, _, _ = split_memory_updates("okay. <remember>their name is")
    assert text == "okay."


def test_forget_tag_is_read():
    text, _, things_to_forget = split_memory_updates("it's gone. <forget>physics</forget>")
    assert text == "it's gone."
    assert things_to_forget == ["physics"]


def test_a_piece_is_never_cut_inside_a_memory_tag():
    segmenter = SpeechSegmenter()
    reply = "this sentence is long enough to be spoken on its own. <remember>likes short. simple. answers.</remember> more"
    pieces = segmenter.take_ready_segments(reply)
    assert pieces == ["this sentence is long enough to be spoken on its own."]
    assert "<remember>" in segmenter.take_final_segment(reply)


def test_hindi_sentences_end_at_the_danda():
    segmenter = SpeechSegmenter()
    reply = "सेटिंग्स का बटन ऊपर दाईं तरफ है और उस पर क्लिक करने से एक सूची खुलती है। फिर बाईं तरफ"
    assert segmenter.take_ready_segments(reply) == ["सेटिंग्स का बटन ऊपर दाईं तरफ है और उस पर क्लिक करने से एक सूची खुलती है।"]


def test_facts_are_kept_in_a_plain_file_without_repeats(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates(["their name is Sam"], [])
    memory.apply_updates(["their  name is sam", "studies physics"], [])
    assert memory.read_facts() == ["their name is Sam", "studies physics"]
    assert "- their name is Sam" in (tmp_path / "memory.md").read_text("utf-8")
    assert memory.describe_for_claude() == "what you remember about the user from earlier: their name is Sam; studies physics"


def test_the_users_own_edits_count(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates(["their name is Sam"], [])
    (tmp_path / "memory.md").write_text("# heading\n- prefers hindi\n", "utf-8")
    assert memory.read_facts() == ["prefers hindi"]


def test_sensitive_things_are_not_kept(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates(["their wifi password is hunter2", "card is 4242 4242 4242 4242", "phone 9876543210", "likes tea"], [])
    assert memory.read_facts() == ["likes tea"]
    assert is_safe_to_remember("has 2 kids and a 3 year old dog")


def test_forgetting_removes_only_what_matches(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates(["studies physics", "likes tea"], [])
    memory.apply_updates([], ["physics"])
    assert memory.read_facts() == ["likes tea"]


def test_forget_everything_clears_both_files(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates(["likes tea"], [])
    memory.save_recent_conversation([("hi", "hello")])
    memory.apply_updates([], ["everything"])
    assert memory.read_facts() == []
    assert memory.load_recent_conversation() == []
    assert memory.describe_for_claude() is None


def test_the_oldest_facts_go_first_when_full(tmp_path):
    memory = make_memory(tmp_path)
    memory.apply_updates([f"fact {chr(97 + index // 26)}{chr(97 + index % 26)}" for index in range(MAXIMUM_REMEMBERED_FACTS + 3)], [])
    facts = memory.read_facts()
    assert len(facts) == MAXIMUM_REMEMBERED_FACTS
    assert "fact aa" not in facts
    assert facts[-1] == f"fact {chr(97 + (MAXIMUM_REMEMBERED_FACTS + 2) // 26)}{chr(97 + (MAXIMUM_REMEMBERED_FACTS + 2) % 26)}"


def test_recent_conversation_comes_back_only_if_recent(tmp_path):
    memory = make_memory(tmp_path)
    memory.save_recent_conversation([("what's this", "a chart")], now=1000.0)
    assert memory.load_recent_conversation(now=2000.0) == [("what's this", "a chart")]
    assert memory.load_recent_conversation(now=1000.0 + 2 * 24 * 3600) == []


def test_no_files_yet_is_fine(tmp_path):
    memory = make_memory(tmp_path)
    assert memory.read_facts() == []
    assert memory.load_recent_conversation() == []
    assert memory.ensure_memory_file_exists().exists()
