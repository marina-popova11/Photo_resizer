"""Создаёт assets/photo_resizer.ico и preview-картинку для сборки exe."""

from __future__ import annotations

from pathlib import Path

from photo_resizer.icon import create_app_icon, save_icon

def main() -> None:
    root = Path(__file__).resolve().parent
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)

    icon_path = save_icon(assets / "photo_resizer.ico")
    preview = create_app_icon(256)
    preview_path = assets / "photo_resizer.png"
    try:
        preview.save(preview_path, format="PNG")
    finally:
        preview.close()

    print(f"Иконка: {icon_path}")
    print(f"Превью: {preview_path}")

if __name__ == "__main__":
    main()
