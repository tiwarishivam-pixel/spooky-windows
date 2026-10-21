"""
Finds the real control (button, icon, tab, link) under a screen point with
Windows UI Automation, the accessibility API that screen readers use.

The edges come from the app itself, so they are pixel-exact, where Claude's
estimate from a shrunk screenshot can be off by a few dozen pixels. Apps that
don't expose their controls (some games, canvases, Electron apps before their
accessibility tree wakes up) only return big panes, and the caller then falls
back to a zoomed-in second look.

All coordinates here are Windows physical pixels: Qt makes the process
per-monitor DPI aware, so UI Automation reports real device pixels.
"""

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The control under the point plus a few of its parents is enough: a label or
# an icon inside a button, the button inside a toolbar.
MAXIMUM_ANCESTORS_TO_CHECK = 4


@dataclass(frozen=True)
class ControlUnderPoint:
    name: str
    # Localized type such as "button", "tab item", "hyperlink".
    control_type: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[float, float]:
        return ((self.left + self.right) / 2.0, (self.top + self.bottom) / 2.0)

    def contains(self, physical_x: float, physical_y: float) -> bool:
        return self.left <= physical_x < self.right and self.top <= physical_y < self.bottom


def find_controls_at_physical_point(physical_x: int, physical_y: int) -> list[ControlUnderPoint]:
    """
    Returns the control at the point followed by its parents, innermost first.
    Returns an empty list if UI Automation is unavailable or nothing answers.
    Safe to call from any thread: it sets up COM for the calling thread itself.
    """
    try:
        import comtypes
    except ImportError:
        return []

    comtypes.CoInitialize()
    try:
        return _walk_controls_from_point(physical_x, physical_y)
    except Exception as error:
        logger.info("UI Automation lookup failed at (%d, %d): %s", physical_x, physical_y, error)
        return []
    finally:
        # Every COM object lived inside _walk_controls_from_point and was released
        # when it returned, which must happen before COM is shut down on this thread.
        comtypes.CoUninitialize()


def _walk_controls_from_point(physical_x: int, physical_y: int) -> list[ControlUnderPoint]:
    from ctypes import wintypes

    import comtypes.client

    # Generates the Python wrapper for UIAutomationCore.dll on first use and imports it afterwards.
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation

    automation = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
    tree_walker = automation.ControlViewWalker
    current_element = automation.ElementFromPoint(wintypes.POINT(physical_x, physical_y))

    controls: list[ControlUnderPoint] = []
    previous_element = None
    while current_element is not None and len(controls) < MAXIMUM_ANCESTORS_TO_CHECK:
        # Some apps report an element as its own parent; stop instead of looping.
        if previous_element is not None and automation.CompareElements(previous_element, current_element):
            break
        bounding_rectangle = current_element.CurrentBoundingRectangle
        controls.append(
            ControlUnderPoint(
                name=(current_element.CurrentName or "").strip(),
                control_type=(current_element.CurrentLocalizedControlType or "").strip(),
                left=bounding_rectangle.left,
                top=bounding_rectangle.top,
                right=bounding_rectangle.right,
                bottom=bounding_rectangle.bottom,
            )
        )
        previous_element = current_element
        try:
            current_element = tree_walker.GetParentElement(current_element)
        except Exception:
            break
    return controls
