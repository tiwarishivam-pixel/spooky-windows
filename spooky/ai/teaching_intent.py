"""Local hints for Claude. The current screen determines the next real step."""

from dataclasses import dataclass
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
    r"\b(?:(?:do not|don't|never) (?:visuali[sz]e|illustrate|sketch|point|teach)|voice only|text only|no (?:board|diagram|pen)|without (?:a |the )?(?:diagram|board)|"
    r"(?:don't|do not|never) (?:use|open) (?:the |a )?(?:board|whiteboard))\b|"
    r"\b(?:just (?:tell|answer|list|explain)|(?:only|just) (?:the )?(?:answer|steps)|"
    r"(?:no|without) (?:a |any )?(?:walkthrough|guidance|drawings?|visuals?|whiteboard)|"
    r"(?:don't|dont|do not|never) (?:show|draw|guide|walk|watch|take me|start)|"
    r"(?:mat|nahi|nahin) (?:dikhao|karo|karna|chahiye)|sirf batao)\b"
    r"|मत (?:दिखा|कर)|सिर्फ बता|नहीं चाहिए"
)
_APP_TASK = re.compile(
    r"\b(?:how (?:do i|can i|to)|help me|teach me to|show me how to|learn to|want to) "
    r"(?:find|open|use|enable|disable|change|install|set up|turn|navigate|access|create|save|"
    r"export|import|upload|download|share|edit|print|configure|connect|get to|reach|fix)\b"
    r"|\b(?:find|locate|show me|take me to) .+ (?:in|on) (?:my |the )?[\w-]+$"
    r"|\b(?:show|find|where|locate|access|see|check)\b.*\b(?:requests?|settings?|inbox|"
    r"menu|button|tab|folder|panel|option|messages?)\b"
    r"|\b(?:requests?|settings?|inbox|menu|button|tab|folder|panel|option|messages?)\b.*"
    r"(?:\b(?:dikha[o]?|kidhar|kaha[n]?|kaise)\b|दिखा|कहाँ|कैसे)"
    r"|(?:रिक्वेस्ट|सेटिंग|मैसेज).*?(?:दिखा|कहाँ|कैसे)"
)
# Recognize the *shape of the task*, independent of the process, tab title
# or any optional teaching notes. This also covers toolbars and transient UI.
_INTERFACE = re.compile(
    r"\b(?:extensions?|add[ -]?ons?|plug[ -]?ins?|pop[ -]?ups?|side[ -]?bar|tool[ -]?bar|"
    r"drop[ -]?down|address bar|ribbon|context menu|dialog|toggle|checkbox|shortcut|"
    r"icon|button|pane|browser|tab|app|website|menu|settings|dashboard)\b"
)
_OPERATE = re.compile(
    r"\b(?:how (?:do i|can i|to|would i)|help me|show me how to|teach me to|want to|"
    r"walk me through|guide me|can you show me how to) "
    r"(?:pin|unpin|add|remove|manage|switch|select|unhide|restore|reset|rename|"
    r"crop|trim|resize|filter|sort|move|merge|split|sync|customi[zs]e|attach|"
    r"reorder|bookmark|mute|unmute|uninstall|reopen|dock|undock|hide|click|tap)\b"
)
_NAVIGATION = re.compile(
    r"\b(?:where's|wheres|where (?:can|do|should|would) i (?:click|press|tap|go|type|look|access)|"
    r"which (?:one|icon|control) (?:do|should|can) i|show me where|take me to|"
    r"where to (?:click|press|tap|type)|navigate me to)\b"
)
_SWITCH_GOAL = re.compile(
    r"^(?:please )?(?:(?:instead|actually|new task|switch tasks|forget that|now instead) "
    r"(?:please )?(?:show|help|guide|take|find|locate|where|how|walk|navigate)\b|"
    r".+ (?:instead|rather than that)$)"
)


def changes_destination(question: str) -> bool:
    """Only an explicit change replaces a live goal. 'Where is that?' stays in it."""
    return bool(_SWITCH_GOAL.search(command_words(question)))


def _interface_task(words: str) -> bool:
    if _NAVIGATION.search(words) or _OPERATE.search(words):
        return True
    if _INTERFACE.search(words) and re.search(
        r"\b(?:pin|unpin|show|locate|find|access|get to|how|where|which|help|use|"
        r"manage|configure|kaise|kidhar|kaha[n]?)\b|कैसे|कहाँ", words
    ):
        return True
    # Allow an unfamiliar verb and multi-word product name in instructions.
    return bool(re.search(
        r"\b(?:how (?:do i|can i|to)|show me how to|teach me how to|help me|"
        r"find|locate|show me|show my|show the) .+ (?:in|on|inside|using|within) .+"
        r"|\b(?:mein|me|par) .+ kaise (?:karu|karen|kare|karun|karo|khole)\b"
        r"|में .+ कैसे (?:कर|खोल)", words
    ))


_LESSON = re.compile(
    r"\b(?:teach|explain|understand|learn|solve|draw|illustrate|visuali[sz]e|whiteboard|"
    r"diagram|work (?:this|it) out|break (?:it|this) down|samjha(?:o|ao)?|sikha(?:o|ao)?)\b"
    r"|समझा|सिखा|हल कर"
)


_MISSING = re.compile(
    r"\b(?:(?:can'?t|cannot|unable to|couldn'?t|struggling to) (?:see|find|locate|reach)|"
    r"(?:is|are) missing|where (?:did|has) .+ go|which (?:button|tab|menu)|what (?:to|should i) "
    r"(?:click|type|press)|(?:nahi|nahin) (?:mil|dikh)|mil nahi raha)\b|नहीं (?:मिल|दिख)"
)
_SPATIAL = re.compile(
    r"\b(?:3[ -]?d|three[ -]d|three[ -]dimensional|rotatable|interactive model|cutaway|exploded view)\b"
    r"|थ्री डी|३डी"
)
_NO_MODEL = re.compile(r"\b(?:no|without|skip|don't use|do not use) (?:a )?(?:3[ -]?d|model)\b|\b2[ -]?d only\b")
_OBJECT = re.compile(
    r"\b(?:jet engine|turbojet|water molecule|molecule of water|h[₂2]o molecule|single[ -]board computer|"
    r"parts of (?:an? |the )?(?:engine|computer|building|heart|motor)|structure of (?:an? |the )?molecule)\b"
)
_VISUAL = re.compile(
    r"\b(?:visuali[sz](?:e|ation)|diagram|illustrate|sketch|draw|plot|flow ?chart|visually|"
    r"picture how|mind map|show me (?:a |the )?(?:graph|chart))\b|चित्र|डायग्राम"
)
_CONCEPT = re.compile(
    r"\b(?:how (?:does|do) .+ work|how .+ works|why does|show me (?:an? )?example|"
    r"what happens (?:when|if)|help me (?:grasp|picture)|make sense of|walk me through the logic|"
    r"demonstrate|trace|dry run|samjha do|equation|algorithm|proof|formula|math problem)\b"
)
# A mathematical result can be a 'find' request even though there is no UI target.
_MATH_TASK = re.compile(
    r"\b(?:find|calculate|derive|compute|work out) (?:the )?"
    r"(?:area|perimeter|volume|radius|diameter|height|slope|mean|median|mode|"
    r"derivative|integral|roots?|value|probability|time complexity) of\b"
    r"|\b(?:find|solve for) [xyz]\b.*="
)
_FOLLOW_UP = re.compile(
    r"(?:and )?(?:why|how so|show me|one more|again|go on|continue|go deeper|what next|"
    r"(?:show me |give me )?(?:another|one more) (?:one|example)|make it simpler|"
    r"i (?:still )?(?:didn't|don't) get it|samajh nahi aaya|फिर से|समझ नहीं आया)"
)


@dataclass(frozen=True)
class TeachingRequest:
    intent: TeachingIntent = TeachingIntent.GENERAL
    wants_diagram: bool = False
    public_topic: str | None = None
    wants_model: bool = False
    interactive_board: bool = False
    avoid_model: bool = False


def teaching_intent(question: str, previous: TeachingIntent = TeachingIntent.GENERAL) -> TeachingIntent:
    words = command_words(question)
    if _ANSWER_ONLY.search(words):
        return TeachingIntent.ANSWER_ONLY
    if re.match(r"^(?:(?:can|could|will|would) you )?(?:please )?(?:write|type|draft|reply|research|open|launch)\b", words):
        return TeachingIntent.GENERAL
    if previous in (TeachingIntent.LESSON, TeachingIntent.GUIDANCE) and _FOLLOW_UP.fullmatch(words):
        return previous
    if _MATH_TASK.search(words):
        return TeachingIntent.LESSON
    if _SPATIAL.search(words) and (
        _NAVIGATION.search(words) or _OPERATE.search(words)
        or re.search(r"\b(?:where (?:is|are)|how (?:do i|to|can i) .+ in)\b", words)
    ) and not re.search(r"\b(?:in 3[ -]?d|in three dimensions)\b", words):
        return TeachingIntent.GUIDANCE
    if (_SPATIAL.search(words) or _OBJECT.search(words)) and not (
        _MISSING.search(words) or _NAVIGATION.search(words)
        or re.search(r"\b(?:find|locate|install|export|import|pin|settings|extension|menu|button|"
                     r"how (?:can i|do i|to) (?:use|create|open|enable|draw|design|build|model|make))\b", words)
    ):
        return TeachingIntent.LESSON
    if re.search(r"\b(?:how (?:do i|can i|to) (?:draw|plot|insert|create)|where (?:is|are)|find the) .+ (?:in|on) \w+", words):
        return TeachingIntent.GUIDANCE
    if _MISSING.search(words) or (
        _interface_task(words) and not _CONCEPT.search(words)
        and not re.search(r"\b(?:solve|proof|calculate|derive|visuali[sz]e|illustrate|example|explain why)\b", words)
    ):
        return TeachingIntent.GUIDANCE
    if _VISUAL.search(words) and not re.search(
        r"\b(?:where|locate|find the|insert|export|save|how to (?:create|use|draw))\b", words
    ):
        return TeachingIntent.LESSON
    if _APP_TASK.search(words) and not _CONCEPT.search(words):
        return TeachingIntent.GUIDANCE
    if _LESSON.search(words) or _CONCEPT.search(words) or "white board" in words or re.search(
        r"\b(?:show me how .+ works|show me .+ (?:visually|with an example)|show me .+ step by step)\b", words
    ):
        return TeachingIntent.LESSON
    if is_explicit_walkthrough_request(words) or re.search(
        r"\b(?:guide me|help me find|show me where|take me to|where (?:is|are|can i find)|"
        r"show me .+ (?:in|on)|dikhao|kidhar|kahan)\b|दिखाओ|कहाँ", words
    ):
        return TeachingIntent.GUIDANCE
    return TeachingIntent.GENERAL


def analyze_request(question: str, previous: TeachingIntent = TeachingIntent.GENERAL) -> TeachingRequest:
    intent = teaching_intent(question, previous)
    if intent != TeachingIntent.LESSON:
        return TeachingRequest(intent)
    words = command_words(question)
    # Only an explicit topic in this utterance can leave for an image search.
    # Never use the screen, app title, conversation or a model-supplied URL.
    match = re.fullmatch(
        r"(?:(?:can|could) you )?(?:please )?(?:show me|fetch|find|get|use|explain .+? using) "
        r"(?:a |an |the )?(?:(online|web) )?diagram (?:of|for) ([a-z][a-z -]{1,59}?)"
        r"( (?:from|on) (?:the )?(?:internet|web|wikimedia commons)| online)?", words
    )
    public_topic = None
    if (match and (match[1] or match[3]) and len(match[2].split()) <= 6
            and not re.search(r"[@/:\\.](?!$)", question.strip())):
        if not re.search(r"\b(?:my|our|this|that|it|me|private|password|key|secret|account|screen)\b", match[2]):
            public_topic = match[2].strip()
    avoid_model = bool(_NO_MODEL.search(words))
    wants_model = bool(_SPATIAL.search(words) or _OBJECT.search(words)) and not avoid_model
    interactive = bool(re.search(r"\b(?:whiteboard|white board|interactive lesson)\b", words))
    return TeachingRequest(intent, bool(_VISUAL.search(words)), public_topic, wants_model, interactive, avoid_model)
