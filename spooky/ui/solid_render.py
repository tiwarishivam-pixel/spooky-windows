"""Orthographic software renderer. Visible pixels and picked parts share one depth test."""

from dataclasses import dataclass
import math

import numpy as np

from spooky.ai.lesson_model import COLORS, LessonModel, Vector


@dataclass
class Frame:
    rgba: np.ndarray
    part_ids: np.ndarray
    anchor: tuple[float, float] | None = None

    def pick(self, fraction_x: float, fraction_y: float) -> int:
        if not (0 <= fraction_x < 1 and 0 <= fraction_y < 1):
            return -1
        height, width = self.part_ids.shape
        return int(self.part_ids[int(fraction_y * height), int(fraction_x * width)])


def rotation(angles: Vector) -> np.ndarray:
    pitch, yaw, roll = map(math.radians, angles)
    sin_pitch, sin_yaw, sin_roll = map(math.sin, (pitch, yaw, roll))
    cos_pitch, cos_yaw, cos_roll = map(math.cos, (pitch, yaw, roll))
    pitch_matrix = [[1, 0, 0], [0, cos_pitch, -sin_pitch], [0, sin_pitch, cos_pitch]]
    yaw_matrix = [[cos_yaw, 0, sin_yaw], [0, 1, 0], [-sin_yaw, 0, cos_yaw]]
    roll_matrix = [[cos_roll, -sin_roll, 0], [sin_roll, cos_roll, 0], [0, 0, 1]]
    return np.asarray(pitch_matrix, dtype=np.float32) @ yaw_matrix @ np.asarray(roll_matrix, dtype=np.float32)


def _surface(kind, origins, direction):
    """Intersect view rays with a unit solid in its own coordinates.

    The camera looks down negative Z. Keep the largest Z in the intersection
    interval. A miss has negative infinite depth and never wins the depth test.
    """
    def slab(axis):
        if abs(direction[axis]) < 1e-8:
            return -np.inf, np.where(np.abs(origins[axis]) <= 1, np.inf, -np.inf)
        middle = -origins[axis] / direction[axis]
        radius = abs(1.0 / direction[axis])
        return middle - radius, middle + radius

    if kind == "box":
        intervals = [slab(axis) for axis in range(3)]
        back = np.maximum(np.maximum(intervals[0][0], intervals[1][0]), intervals[2][0])
        front = np.minimum(np.minimum(intervals[0][1], intervals[1][1]), intervals[2][1])
        depth = np.where(front >= back, front, -np.inf)
    else:
        axes = (0, 2) if kind == "cylinder" else (0, 1, 2)
        quadratic = sum(direction[axis] ** 2 for axis in axes)
        linear = sum(origins[axis] * direction[axis] for axis in axes)
        constant = sum(origins[axis] ** 2 for axis in axes) - 1
        if quadratic < 1e-14:
            back, front = -np.inf, np.where(constant <= 0, np.inf, -np.inf)
        else:
            discriminant = linear ** 2 - quadratic * constant
            delta = np.sqrt(np.maximum(discriminant, 0))
            back = (-linear - delta) / quadratic
            front = np.where(discriminant >= 0, (-linear + delta) / quadratic, -np.inf)
        if kind == "cylinder":
            bottom, top = slab(1)
            back, front = np.maximum(back, bottom), np.minimum(front, top)
        depth = np.where(front >= back, front, -np.inf)
    return depth


def _lighting(kind, origins, direction, depth, visible, transform):
    local = np.array([origins[axis][visible] + direction[axis] * depth[visible] for axis in range(3)])
    if kind == "box":
        faces = np.argmax(np.abs(local), axis=0)
        local = np.sign(local) * (np.arange(3)[:, None] == faces)
    elif kind == "cylinder":
        caps = np.abs(local[1]) >= .99996
        local[0, caps] = local[2, caps] = 0
        local[1, ~caps] = 0
    # Inverse transpose preserves normals under non-uniform scaling.
    normal = transform.T @ local
    normal /= np.maximum(np.sqrt(np.sum(normal ** 2, axis=0)), 1e-8)
    normal_x, normal_y, normal_z = normal
    diffuse = np.maximum(0, -.42 * normal_x + .64 * normal_y + .64 * normal_z)
    specular = np.maximum(0, -.23 * normal_x + .35 * normal_y + .906 * normal_z) ** 32
    rim = (1 - np.clip(normal_z, 0, 1)) ** 3
    return (.46 + .6 * diffuse)[:, None], (70 * specular + 28 * rim)[:, None]


def render(model: LessonModel, width: int, height: int, yaw: float, pitch: float, zoom: float,
           selected: str = "", isolate: bool = False, spread: float = 1.0) -> Frame:
    """Rasterize only each part's projected bounding rectangle, at a capped resolution."""
    width, height = max(1, min(width, 960)), max(1, min(height, 960))
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    ids = np.full((height, width), -1, dtype=np.int16)
    depth_buffer = np.full((height, width), -np.inf, dtype=np.float32)
    camera = rotation((pitch, yaw, 0))
    centers = np.array([part.center for part in model.parts], dtype=np.float32)
    halves = np.array([part.size for part in model.parts], dtype=np.float32) / 2
    rotations = [rotation(part.rotation) for part in model.parts]
    bounds = np.array([np.abs(matrix) @ half for matrix, half in zip(rotations, halves)])
    included = [index for index, part in enumerate(model.parts)
                if not isolate or not selected or part.name == selected]
    if not included:
        return Frame(rgba, ids)
    middle = ((centers + bounds)[included].max(axis=0) + (centers - bounds)[included].min(axis=0)) / 2
    centers = (centers - middle) * spread
    radius = np.max(np.linalg.norm(centers[included], axis=1) + np.linalg.norm(halves[included], axis=1))
    scale = min(width, height) * .46 * zoom / max(float(radius), .01)
    for index in included:
        part = model.parts[index]
        center_x, center_y, center_z = camera @ centers[index]
        axes = camera @ rotations[index]
        extent = np.abs(axes) @ halves[index]
        left = max(0, math.floor(width / 2 + scale * (center_x - extent[0])))
        right = min(width, math.ceil(width / 2 + scale * (center_x + extent[0])))
        top = max(0, math.floor(height / 2 - scale * (center_y + extent[1])))
        bottom = min(height, math.ceil(height / 2 - scale * (center_y - extent[1])))
        if right <= left or bottom <= top:
            continue
        horizontal = (np.arange(left, right, dtype=np.float32) + .5 - width / 2) / scale - center_x
        vertical = (height / 2 - np.arange(top, bottom, dtype=np.float32)[:, None] - .5) / scale - center_y
        transform = axes.T / halves[index, :, None]
        origins = [row[0] * horizontal + row[1] * vertical for row in transform]
        direction = transform[:, 2]
        depth = _surface(part.kind, origins, direction)
        area = np.s_[top:bottom, left:right]
        visible = depth + center_z > depth_buffer[area]
        if not visible.any():
            continue
        light, shine = _lighting(part.kind, origins, direction, depth, visible, transform)
        color = np.array(list(bytes.fromhex(COLORS[part.color][1:])), dtype=np.float32)
        if selected and part.name != selected:
            color = .39 * color + np.array([39, 50, 70])
        elif selected:
            shine += 22
        rgba[area][visible, :3] = np.clip(color * light + shine, 0, 255)
        rgba[area][visible, 3] = 255
        depth_buffer[area][visible] = depth[visible] + center_z
        ids[area][visible] = index
    anchor = None
    if selected:
        # Attach the callout to actual front-facing pixels, including after a
        # rotation or isolation. A hidden part has no honest screen location.
        mask = np.isin(ids, [index for index in included if model.parts[index].name == selected])
        rows, columns = np.nonzero(mask)
        if rows.size:
            nearest = np.argmin((rows - rows.mean()) ** 2 + (columns - columns.mean()) ** 2)
            anchor = ((float(columns[nearest]) + .5) / width, (float(rows[nearest]) + .5) / height)
            inset = np.pad(mask, 1)
            interior = inset[:-2, 1:-1] & inset[2:, 1:-1] & inset[1:-1, :-2] & inset[1:-1, 2:]
            rgba[mask & ~interior] = (167, 222, 255, 255)
    return Frame(rgba, ids, anchor)
