"""Declarative, bounded solids for a lesson. No remote assets or generated programs."""

import math
import re
from dataclasses import dataclass

Vector = tuple[float, float, float]
COLORS = {
    "blue": "#4384FA", "teal": "#15B7A5", "gold": "#FFBC48", "coral": "#F46259",
    "purple": "#9C7CF7", "steel": "#879DB9", "white": "#E7F2FF", "navy": "#39517B",
}


@dataclass(frozen=True)
class Solid:
    name: str
    note: str
    kind: str
    center: Vector
    size: Vector
    color: str
    rotation: Vector = (0, 0, 0)


@dataclass(frozen=True)
class LessonModel:
    title: str
    parts: tuple[Solid, ...]

    def index_of(self, name: str) -> int:
        return next((index for index, part in enumerate(self.parts)
                     if part.name.casefold() == name.casefold()), -1)


def _water() -> LessonModel:
    parts = [Solid("Oxygen", "Oxygen attracts the shared electrons more strongly than hydrogen.",
                   "sphere", (0, 0, 0), (1.36, 1.36, 1.36), "coral")]
    # The two O-H axes subtend 104.5 degrees. Radii are illustrative.
    half_angle = math.radians(52.25)
    for side, sign in (("Left", -1), ("Right", 1)):
        hydrogen = (1.6 * sign * math.sin(half_angle), -1.6 * math.cos(half_angle), 0)
        parts.extend([
            Solid(side + " bond", "A shared pair of electrons links oxygen to hydrogen.",
                  "cylinder", tuple(value / 2 for value in hydrogen), (.18, 1.6, .18),
                  "steel", (0, 0, sign * 52.25)),
            Solid(side + " hydrogen", "This hydrogen shares one electron with oxygen and has a partial positive charge.",
                  "sphere", hydrogen, (.84, .84, .84), "white"),
        ])
    return LessonModel("Water molecule", tuple(parts))


def _jet() -> LessonModel:
    # A schematic open axial turbojet, inlet on the left. Repeated blades
    # share a teaching label so a click anywhere on a stage selects the stage.
    parts = [
        Solid("Shaft", "The turbine turns the shaft, which drives the compressor.",
              "cylinder", (0, 0, 0), (.34, 5.6, .34), "steel", (0, 0, 90)),
        Solid("Inlet", "Air enters around this rounded nose and flows toward the compressor.",
              "sphere", (-2.65, 0, 0), (1.1, .84, .84), "blue"),
        Solid("Combustor", "Fuel burns in compressed air. Hot gas expands through the turbine.",
              "cylinder", (.12, 0, 0), (1.54, 1.58, 1.54), "coral", (0, 0, 90)),
        Solid("Nozzle", "The exhaust speeds up as it leaves, producing forward thrust.",
              "cylinder", (2.46, 0, 0), (1.24, 1.15, 1.24), "navy", (0, 0, 90)),
    ]
    for center, radius, name, color, note in (
        (-2.12, 1.35, "Compressor", "blue", "The compressor raises air pressure before combustion."),
        (-1.23, 1.13, "Compressor", "teal", "The compressor raises air pressure before combustion."),
        (1.40, 1.01, "Turbine", "gold", "Hot gas turns the turbine, supplying power to the compressor."),
    ):
        parts.append(Solid(name, note, "cylinder", (center, 0, 0), (.76, .58, .76), color, (0, 0, 90)))
        for degrees in range(0, 360, 36):
            angle = math.radians(degrees)
            parts.append(Solid(name, note, "box",
                               (center, radius * .61 * math.cos(angle), radius * .61 * math.sin(angle)),
                               (.39, radius * .8, .13), color, (degrees, 28, 0)))
    return LessonModel("Turbojet · open view", tuple(parts))


def _board() -> LessonModel:
    return LessonModel("Single-board computer", (
        Solid("Circuit board", "Copper traces connect the components and distribute power.",
              "box", (0, 0, 0), (5, .14, 3.4), "teal"),
        Solid("Processor", "The processor runs instructions and coordinates the other components.",
              "box", (-.45, .23, -.19), (1.25, .32, 1.22), "navy"),
        Solid("RAM", "RAM provides fast temporary storage for running programs.",
              "box", (.76, .2, -.19), (.69, .26, 1.22), "purple"),
        Solid("USB ports", "These ports carry data and power for peripherals.",
              "box", (2.09, .54, .70), (1.05, .94, 1.14), "steel"),
        Solid("Ethernet", "A network cable connects here for wired communication.",
              "box", (2.09, .54, -.78), (1.05, .94, 1.18), "blue"),
        Solid("Power", "An external supply provides power through this connector.",
              "box", (-1.97, .22, 1.42), (.66, .30, .68), "coral"),
        Solid("Display output", "This connector carries the video signal to a monitor.",
              "box", (-.64, .25, 1.42), (.91, .36, .68), "white"),
        *(Solid("GPIO", "These pins connect sensors and other circuits to the computer.",
                "cylinder", (-2 + index * .26, .34, -1.38), (.10, .55, .10), "gold")
          for index in range(13)),
    ))


PRESETS = {"water": _water, "turbojet": _jet, "computer": _board}


def matching_preset(question: str) -> LessonModel | None:
    """Recover a known schematic when a narration omitted its first drawing."""
    matches = [name for name, pattern in (
        ("water", r"\b(?:water molecule|h[₂2]o molecule|molecule of water)\b"),
        ("turbojet", r"\b(?:jet engine|turbojet)\b"),
        ("computer", r"\bsingle[ -]board computer\b"),
    ) if re.search(pattern, question, re.IGNORECASE)]
    return PRESETS[matches[0]]() if len(matches) == 1 else None


def plain_label(value, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or "<" in value or ">" in value:
        return ""
    return " ".join(value.split())


def _vector(value, limit: int, positive: bool = False) -> Vector | None:
    if not isinstance(value, list) or len(value) != 3:
        return None
    if any(type(number) not in (int, float) or not -limit <= number <= limit
           or (positive and number < .015) for number in value):
        return None
    return tuple(float(number) for number in value)


def parse_model(data: dict) -> LessonModel | None:
    preset = data.get("preset")
    if isinstance(preset, str) and preset in PRESETS:
        return PRESETS[preset]()
    title = plain_label(data.get("title"), 64)
    items = data.get("parts")
    if not title or not isinstance(items, list) or not 1 <= len(items) <= 24:
        return None
    parts = []
    for item in items:
        if not isinstance(item, dict):
            return None
        name = plain_label(item.get("name"), 40)
        note = plain_label(item.get("note"), 210)
        kind = item.get("kind")
        center = _vector(item.get("at"), 20)
        size = _vector(item.get("size"), 20, positive=True)
        rotation = _vector(item.get("rotate", [0, 0, 0]), 360)
        color = item.get("color", "blue")
        if (not name or not note or not center or not size or not rotation
                or kind not in ("box", "sphere", "cylinder")
                or not isinstance(color, str) or color not in COLORS):
            return None
        parts.append(Solid(name, note, kind, center, size, color, rotation))
    return LessonModel(title, tuple(parts))
