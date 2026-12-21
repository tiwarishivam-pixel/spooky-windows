"""Local hints for Claude. The current screen determines the next real step."""

import enum
import re

from spooky.ai.spoken_commands import command_words
from spooky.ai.walkthrough_ledger import is_explicit_walkthrough_request


class TeachingIntent(enum.Enum):
    GENERAL = "general"
    LESSON = "lesson"
    GUIDANCE = "guidance"
    ANSWER_ONLY = "answer_only"


_ANSWER_ONLY = re.compile(
    r"\b(?:just (?:tell|answer|list|explain)|(?:only|just) (?:the )?(?:answer|steps)|"
    r"(?:no|without) (?:a |any )?(?:walkthrough|guidance|drawings?|visuals?|whiteboard)|"
    r"(?:don't|do not|never) (?:show|draw|guide|walk|watch|take me|start)|"
    r"(?:mat|nahi|nahin) (?:dikhao|karo|karna|chahiye)|sirf batao)\b"
    r"|मत (?:दिखा|कर)|सिर्फ बता|नहीं चाहिए"
)
_APP_TASK = re.compile(
    r"\b(?:how (?:do i|can i|to)|help me|teach me to|show me how to|learn to|want to) "
    r"(?:find|open|use|enable|disable|change|install|set up|turn|navigate|access|create|save|"
    r"export|import|upload|download|share|edit|configure|connect|get to|reach|fix)\b"
    r"|\b(?:show|find|where|locate|access|see|check)\b.*\b(?:requests?|settings?|inbox|"
    r"menu|button|tab|folder|panel|option|messages?)\b"
    r"|\b(?:requests?|settings?|inbox|menu|button|tab|folder|panel|option|messages?)\b.*"
    r"(?:\b(?:dikha[o]?|kidhar|kaha[n]?|kaise)\b|दिखा|कहाँ|कैसे)"
    r"|(?:रिक्वेस्ट|सेटिंग|मैसेज).*?(?:दिखा|कहाँ|कैसे)"
)
_LESSON = re.compile(
    r"\b(?:teach|explain|understand|learn|solve|draw|illustrate|visuali[sz]e|whiteboard|"
    r"diagram|work (?:this|it) out|break (?:it|this) down|samjha(?:o|ao)?|sikha(?:o|ao)?)\b"
    r"|समझा|सिखा|हल कर"
)


def teaching_intent(question: str) -> TeachingIntent:
    words = command_words(question)
    if _ANSWER_ONLY.search(words):
        return TeachingIntent.ANSWER_ONLY
    if re.match(r"^(?:(?:can|could|will|would) you )?(?:please )?(?:write|type|draft|reply|research|open|launch)\b", words):
        return TeachingIntent.GENERAL
    # "Teach me how to use Excel" is a task. "Teach me binary search step
    # by step" is a lesson, even though both contain guidance vocabulary.
    if _APP_TASK.search(words) and not re.search(r"\b(?:equation|algorithm|example|proof|formula)\b", words):
        return TeachingIntent.GUIDANCE
    if _LESSON.search(words) or re.search(r"\b(?:equation|algorithm|proof|formula|math problem)\b", words):
        return TeachingIntent.LESSON
    if is_explicit_walkthrough_request(words) or re.search(
        r"\b(?:guide me|help me find|show me where|take me to|where (?:is|are|can i find)|"
        r"show me .+ (?:in|on)|dikhao|kidhar|kahan)\b|दिखाओ|कहाँ", words
    ):
        return TeachingIntent.GUIDANCE
    return TeachingIntent.GENERAL
