"""
Record the time from the end of a question to its first useful caption and
spoken word, including the time spent on transcription, screenshots and Claude.

All times are time.monotonic(). Different threads fill in different fields
(response thread, playback thread), each only once, so no lock is needed.
"""

from dataclasses import dataclass


@dataclass
class ResponseTiming:
    # When the user let go of the keys or stopped talking; None when nobody spoke (a walkthrough step).
    question_finished_time: float | None
    transcript_ready_time: float | None
    response_start_time: float
    screenshot_ready_time: float | None = None
    first_text_time: float | None = None
    first_audio_time: float | None = None
    first_caption_time: float | None = None

    def note_first_text(self, now: float) -> None:
        if self.first_text_time is None:
            self.first_text_time = now

    def note_first_caption(self, now: float) -> float | None:
        """Time to the first visible text, including replies without a matching Windows voice."""
        if self.first_caption_time is not None:
            return None
        self.first_caption_time = now
        start = self.question_finished_time if self.question_finished_time is not None else self.response_start_time
        return now - start

    def note_first_audio(self, now: float) -> bool:
        """Returns True the first time, so the caller logs once."""
        if self.first_audio_time is not None:
            return False
        self.first_audio_time = now
        return True

    def describe_first_word(self) -> str:
        wait_started_time = self.question_finished_time or self.response_start_time
        stages = []
        if self.question_finished_time is not None and self.transcript_ready_time is not None:
            stages.append(f"transcript {self.transcript_ready_time - self.question_finished_time:.2f} s")
        if self.screenshot_ready_time is not None:
            stages.append(f"screenshot {self.screenshot_ready_time - self.response_start_time:.2f} s")
        if self.first_text_time is not None:
            claude_start_time = self.screenshot_ready_time or self.response_start_time
            stages.append(f"Claude {self.first_text_time - claude_start_time:.2f} s to first text")
            if self.first_audio_time is not None:
                stages.append(f"voice {self.first_audio_time - self.first_text_time:.2f} s")
        total_seconds = (self.first_audio_time or self.response_start_time) - wait_started_time
        waited_after = "the question" if self.question_finished_time is not None else "the request"
        return f"First word {total_seconds:.2f} s after {waited_after} ({', '.join(stages)})"
