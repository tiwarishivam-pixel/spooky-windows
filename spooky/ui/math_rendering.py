"""
Typesets maths (a LaTeX subset: fractions, roots, powers, Greek letters,
sums, integrals) into an image Spooky can write onto the screen, using
matplotlib's built-in mathtext, so no LaTeX installation is needed.

Rendering happens on the response thread while drawings are being planned;
QImage (unlike QPixmap) is safe to create there.
"""

import logging
import threading

import matplotlib

matplotlib.use("Agg")  # draw into memory only; never open a matplotlib window
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402
from matplotlib.mathtext import MathTextParser  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

logger = logging.getLogger(__name__)

# Clean sans-serif maths that matches the rest of Spooky's look.
matplotlib.rcParams["mathtext.fontset"] = "stixsans"

# matplotlib keeps global state while rendering; one formula at a time.
math_rendering_lock = threading.Lock()
math_text_measurer = MathTextParser("path")


def render_math_image(latex_text: str, pixel_size: int, color: QColor, device_pixel_ratio: float) -> QImage | None:
    """
    The formula as a transparent image whose logical size is its natural size
    at `pixel_size`, rendered at the screen's real resolution so it stays sharp.
    Returns None if the formula can't be parsed (the caller writes it as text).
    """
    math_text = latex_text.strip()
    if not (math_text.startswith("$") and math_text.endswith("$")):
        math_text = f"${math_text}$"
    font_properties = FontProperties(size=pixel_size)
    with math_rendering_lock:
        try:
            # At 72 dpi one point is one pixel, so these come back in logical pixels.
            width, height, depth, *_ = math_text_measurer.parse(math_text, dpi=72, prop=font_properties)
        except (ValueError, RuntimeError) as error:
            logger.info("Can't typeset %r: %s", latex_text, error)
            return None
        if width <= 0 or height <= 0:
            return None

        figure = Figure(figsize=(width / 72, height / 72), dpi=72 * device_pixel_ratio)
        figure.patch.set_alpha(0)
        figure.text(0, depth / height, math_text, fontproperties=font_properties, color=color.name())
        figure_canvas = FigureCanvasAgg(figure)
        figure_canvas.draw()
        rgba_buffer = figure_canvas.buffer_rgba()
        buffer_width, buffer_height = figure_canvas.get_width_height(physical=True)
        formula_image = QImage(bytes(rgba_buffer), buffer_width, buffer_height, QImage.Format.Format_RGBA8888).copy()
    formula_image.setDevicePixelRatio(device_pixel_ratio)
    return formula_image
