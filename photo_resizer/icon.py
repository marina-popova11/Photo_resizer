"""Иконка приложения рисуется программно через Pillow.

Так иконка одинаково выглядит и в окне программы, и у собранного .exe,
и не требует отдельного файла рядом с приложением.
"""

from __future__ import annotations
from pathlib import Path
from PIL import Image, ImageDraw

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

def _vertical_gradient(
    size: tuple[int, int],
    top: tuple[int, int, int],
    bottom: tuple[int, int, int],
) -> Image.Image:
    width, height = size
    gradient = Image.new("RGB", (1, height))
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(round(a + (b - a) * ratio) for a, b in zip(top, bottom))
        gradient.putpixel((0, y), color)
    return gradient.resize((width, height))

def create_app_icon(size: int = 256) -> Image.Image:
    """Возвращает квадратную иконку ``size × size`` с прозрачными углами."""

    size = max(16, int(size))
    scale = 4
    s = size * scale

    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    background = _vertical_gradient((s, s), (58, 133, 255), (22, 72, 190)).convert("RGBA")
    background_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(background_mask).rounded_rectangle(
        (0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255
    )
    canvas.paste(background, (0, 0), background_mask)
    background.close()

    frame_left, frame_top = int(s * 0.14), int(s * 0.16)
    frame_right, frame_bottom = int(s * 0.86), int(s * 0.84)

    frame_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(frame_mask).rounded_rectangle(
        (frame_left, frame_top, frame_right, frame_bottom),
        radius=int(s * 0.09),
        fill=255,
    )
    white = Image.new("RGBA", (s, s), (255, 255, 255, 255))
    canvas.paste(white, (0, 0), frame_mask)
    white.close()
    frame_mask.close()

    pad = int(s * 0.035)
    inner = (frame_left + pad, frame_top + pad, frame_right - pad, frame_bottom - pad)
    inner_width, inner_height = inner[2] - inner[0], inner[3] - inner[1]

    art = _vertical_gradient((inner_width, inner_height), (148, 219, 255), (225, 247, 255))
    draw = ImageDraw.Draw(art)

    sun_size = int(inner_width * 0.2)
    sun_left = inner_width - sun_size - int(inner_width * 0.09)
    sun_top = int(inner_height * 0.12)
    draw.ellipse(
        (sun_left, sun_top, sun_left + sun_size, sun_top + sun_size),
        fill=(255, 213, 79),
    )

    draw.polygon(
        [(-int(inner_width * 0.05), inner_height), (inner_width * 0.38, inner_height * 0.3), (inner_width * 0.76, inner_height)],
        fill=(32, 138, 94),
    )
    draw.polygon(
        [(inner_width * 0.42, inner_height), (inner_width * 0.73, inner_height * 0.47), (inner_width * 1.05, inner_height)],
        fill=(47, 174, 112),
    )

    art_mask = Image.new("L", (inner_width, inner_height), 0)
    ImageDraw.Draw(art_mask).rounded_rectangle(
        (0, 0, inner_width - 1, inner_height - 1), radius=int(s * 0.05), fill=255
    )
    canvas.paste(art, (inner[0], inner[1]), art_mask)
    art.close()
    art_mask.close()

    return canvas.resize((size, size), Image.Resampling.LANCZOS)

def save_icon(path: str | Path) -> Path:
    """Сохраняет многоразмерный .ico для сборки exe."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    icon = create_app_icon(256)
    try:
        icon.save(destination, format="ICO", sizes=[(s, s) for s in ICON_SIZES])
    finally:
        icon.close()
    return destination