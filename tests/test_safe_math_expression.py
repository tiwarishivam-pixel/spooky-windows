import math

import numpy
import pytest

from spooky.ai.safe_math_expression import UnsafeExpressionError, compile_function_of_x


def test_straight_line_and_powers():
    line = compile_function_of_x("2*x + 1")
    assert list(line(numpy.array([0.0, 1.0, 2.0]))) == [1.0, 3.0, 5.0]
    parabola = compile_function_of_x("y = x^2 - 4")
    assert list(parabola(numpy.array([-2.0, 0.0, 3.0]))) == [0.0, -4.0, 5.0]


def test_functions_and_constants():
    wave = compile_function_of_x("sin(x) + cos(pi*x) * e")
    assert math.isclose(wave(numpy.array([0.0]))[0], 0 + math.e)


def test_constant_function_fills_every_x():
    flat = compile_function_of_x("3")
    assert list(flat(numpy.array([1.0, 2.0, 3.0]))) == [3.0, 3.0, 3.0]


def test_division_by_zero_gives_infinity_not_a_crash():
    hyperbola = compile_function_of_x("1/x")
    assert math.isinf(hyperbola(numpy.array([0.0]))[0])


@pytest.mark.parametrize(
    "dangerous_text",
    [
        "__import__('os').system('calc')",
        "x.__class__",
        "open('secrets.txt')",
        "[x for x in range(9)]",
        "lambda: 1",
        "y",
        "sin(x, 2)",
        "'text'",
    ],
)
def test_anything_but_plain_maths_is_refused(dangerous_text):
    with pytest.raises(UnsafeExpressionError):
        compile_function_of_x(dangerous_text)
