from spooky.core.onboarding_tour import TOUR_FINISHED_LINE, TOUR_STEPS, OnboardingTour


def make_tour():
    events = []
    tour = OnboardingTour(
        get_shortcut_text=lambda: "ctrl + alt",
        show_step=lambda step_number, step_count, text: events.append(("card", step_number, step_count, text)),
        hide_card=lambda: events.append(("hide",)),
        say_line=lambda line: events.append(("say", line)),
    )
    return tour, events


def test_starting_shows_and_says_the_first_step_with_the_real_shortcut():
    tour, events = make_tour()
    tour.start()
    assert tour.is_active
    assert events[0] == ("card", 1, len(TOUR_STEPS), "Hold ctrl + alt and say hello.")
    assert events[1][0] == "say" and "ctrl + alt" in events[1][1]


def test_each_answer_moves_on_and_the_end_says_goodbye():
    tour, events = make_tour()
    tour.start()
    for _ in TOUR_STEPS:
        tour.handle_answer_finished()
    assert not tour.is_active
    assert events[-2:] == [("hide",), ("say", TOUR_FINISHED_LINE)]
    assert [event[1] for event in events if event[0] == "card"] == list(range(1, len(TOUR_STEPS) + 1))


def test_next_moves_on_without_a_question():
    tour, events = make_tour()
    tour.start()
    tour.go_to_next_step()
    assert events[-2][1] == 2


def test_skipping_ends_it_quietly():
    tour, events = make_tour()
    tour.start()
    events.clear()
    tour.skip()
    assert not tour.is_active
    assert events == [("hide",)]


def test_answers_after_the_tour_do_nothing():
    tour, events = make_tour()
    tour.handle_answer_finished()
    tour.go_to_next_step()
    assert events == []
