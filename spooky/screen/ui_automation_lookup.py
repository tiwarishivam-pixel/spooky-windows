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

# UI Automation property and control type ids (UIAutomationClient.h).
UIA_BOUNDING_RECTANGLE_PROPERTY_ID = 30001
UIA_CONTROL_TYPE_PROPERTY_ID = 30003
UIA_LOCALIZED_CONTROL_TYPE_PROPERTY_ID = 30004
UIA_NAME_PROPERTY_ID = 30005
UIA_IS_OFFSCREEN_PROPERTY_ID = 30022
TREE_SCOPE_DESCENDANTS = 4
# Things a person would be told to click: buttons, split buttons, check boxes,
# combo boxes, edit fields, links, list items, menu items, radio buttons, tab
# items and tree items. Plain text and panes are left out, there are thousands.
CLICKABLE_CONTROL_TYPE_IDS = (50000, 50031, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50019, 50024)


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


def find_clickable_controls_in_window_at_physical_point(physical_x: int, physical_y: int) -> list[ControlUnderPoint]:
    """
    Every visible clickable control (see CLICKABLE_CONTROL_TYPE_IDS) in the
    top-level window under the point: the whole taskbar, or the whole app
    window. Used to find the control Claude named when its guess landed on a
    neighbour. Returns an empty list if UI Automation is unavailable.
    """
    try:
        import comtypes
    except ImportError:
        return []

    comtypes.CoInitialize()
    try:
        return _collect_clickable_controls_in_window(physical_x, physical_y)
    except Exception as error:
        logger.info("UI Automation search failed around (%d, %d): %s", physical_x, physical_y, error)
        return []
    finally:
        comtypes.CoUninitialize()


def _create_automation():
    import comtypes.client

    # Generates the Python wrapper for UIAutomationCore.dll on first use and imports it afterwards.
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation

    return comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)


def _collect_clickable_controls_in_window(physical_x: int, physical_y: int) -> list[ControlUnderPoint]:
    from ctypes import wintypes

    automation = _create_automation()
    tree_walker = automation.ControlViewWalker
    desktop_root = automation.GetRootElement()

    # Climb to the top-level window: the last element before the desktop itself.
    top_level_window = automation.ElementFromPoint(wintypes.POINT(physical_x, physical_y))
    while top_level_window is not None:
        parent_element = tree_walker.GetParentElement(top_level_window)
        if parent_element is None or automation.CompareElements(parent_element, desktop_root):
            break
        top_level_window = parent_element
    if top_level_window is None:
        return []

    clickable_type_condition = automation.CreatePropertyCondition(
        UIA_CONTROL_TYPE_PROPERTY_ID, CLICKABLE_CONTROL_TYPE_IDS[0]
    )
    for control_type_id in CLICKABLE_CONTROL_TYPE_IDS[1:]:
        clickable_type_condition = automation.CreateOrCondition(
            clickable_type_condition, automation.CreatePropertyCondition(UIA_CONTROL_TYPE_PROPERTY_ID, control_type_id)
        )
    visible_clickable_condition = automation.CreateAndCondition(
        clickable_type_condition, automation.CreatePropertyCondition(UIA_IS_OFFSCREEN_PROPERTY_ID, False)
    )

    # Fetch name, type and edges in the same round trip as the search; asking
    # each element separately costs one cross-process call per property.
    cache_request = automation.CreateCacheRequest()
    for property_id in (UIA_NAME_PROPERTY_ID, UIA_LOCALIZED_CONTROL_TYPE_PROPERTY_ID, UIA_BOUNDING_RECTANGLE_PROPERTY_ID):
        cache_request.AddProperty(property_id)
    found_elements = top_level_window.FindAllBuildCache(
        TREE_SCOPE_DESCENDANTS, visible_clickable_condition, cache_request
    )

    controls: list[ControlUnderPoint] = []
    for element_index in range(found_elements.Length):
        element = found_elements.GetElement(element_index)
        bounding_rectangle = element.CachedBoundingRectangle
        controls.append(
            ControlUnderPoint(
                name=(element.CachedName or "").strip(),
                control_type=(element.CachedLocalizedControlType or "").strip(),
                left=bounding_rectangle.left,
                top=bounding_rectangle.top,
                right=bounding_rectangle.right,
                bottom=bounding_rectangle.bottom,
            )
        )
    return controls


def _walk_controls_from_point(physical_x: int, physical_y: int) -> list[ControlUnderPoint]:
    from ctypes import wintypes

    automation = _create_automation()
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
