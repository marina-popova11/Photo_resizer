"""Командная строка Photo Resizer.

Пример:
    python main.py --source "C:\\Фото" --dest "C:\\Фото_small" --side width --size 1600
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .core import (
    MAX_QUALITY,
    MAX_SIDE,
    MIN_QUALITY,
    MIN_SIDE,
    BatchReport,
    ProgressEvent,
    ResizeError,
    check_paths,
    compute_target_size,
    process_folder,
)

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="PhotoResizer",
        description=(
            "Меняет размер всех фотографий в папке и сохраняет результат "
            "в отдельную копию. Оригиналы не изменяются."
        ),
    )
    parser.add_argument("--source", required=True, help="папка с исходными фото")
    parser.add_argument(
        "--dest",
        required=True,
        help="папка для результата (копия структуры с уменьшенными фото)",
    )
    parser.add_argument(
        "--side",
        choices=("width", "height", "long", "short"),
        default="width",
        help="какую сторону задавать: width, height, long (длинная), short (короткая). "
        "Вторая сторона считается пропорционально.",
    )
    parser.add_argument(
        "--size",
        type=int,
        required=True,
        help=f"целевой размер выбранной стороны в пикселях ({MIN_SIDE}–{MAX_SIDE})",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=90,
        help=f"качество JPEG/WebP, {MIN_QUALITY}–{MAX_QUALITY} (по умолчанию 90)",
    )
    parser.add_argument(
        "--allow-upscale",
        action="store_true",
        help="увеличивать фото, которые меньше целевого размера",
    )
    parser.add_argument(
        "--drop-metadata",
        action="store_true",
        help="не сохранять EXIF/ICC/DPI",
    )
    parser.add_argument(
        "--skip-other-files",
        action="store_true",
        help="не копировать файлы, которые не являются изображениями",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="разрешить запись в существующую непустую папку результата",
    )
    parser.add_argument(
        "--report",
        metavar="FILE",
        help="записать итоговый отчёт в текстовый файл (UTF-8)",
    )
    parser.add_argument("--quiet", action="store_true", help="не печатать прогресс")
    return parser

def _print_summary(report: BatchReport) -> None:
    text = report.summary_text().replace("→", "->").replace("×", "x")
    print(text)

def main(argv: list[str] | None = None) -> int:
    # В собранном --windowed exe потоков вывода может не быть вообще.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

    args = build_parser().parse_args(argv)

    try:
        check_paths(args.source, args.dest)
        compute_target_size(100, 100, args.side, args.size, args.allow_upscale)
    except (ResizeError, ValueError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2

    destination = Path(args.dest).expanduser()
    if destination.exists():
        try:
            not_empty = any(destination.iterdir())
        except OSError:
            not_empty = True
        if not_empty and not args.overwrite:
            print(
                "Ошибка: папка результата уже существует и не пуста. "
                "Используйте --overwrite или выберите другую папку.",
                file=sys.stderr,
            )
            return 2

    def on_progress(event: ProgressEvent) -> None:
        if args.quiet or event.result is None:
            return
        result = event.result
        if result.status == "error":
            print(
                f"\n[{event.done}/{event.total}] ОШИБКА {result.rel_path}: {result.message}",
                flush=True,
            )
        else:
            print(
                f"\r[{event.done}/{event.total}] {result.rel_path}"
                + " " * 20,
                end="",
                flush=True,
            )

    try:
        report = process_folder(
            args.source,
            args.dest,
            side=args.side,
            target=args.size,
            allow_upscale=args.allow_upscale,
            jpeg_quality=args.quality,
            preserve_metadata=not args.drop_metadata,
            copy_other_files=not args.skip_other_files,
            overwrite=args.overwrite,
            progress=on_progress,
        )
    except ResizeError as exc:
        print(f"\nОшибка: {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        print()
    _print_summary(report)

    if args.report:
        try:
            report_path = Path(args.report)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            with open(report_path, "w", encoding="utf-8") as handle:
                handle.write(report.summary_text() + "\n\n")
                for result in report.results:
                    if result.status == "error":
                        handle.write(f"ОШИБКА {result.rel_path}: {result.message}\n")
                    elif result.kind == "image":
                        handle.write(f"{result.status}: {result.rel_path}\n")
        except OSError as exc:
            print(f"Не удалось записать отчёт: {exc}", file=sys.stderr)

    if report.cancelled:
        return 130
    if report.errors:
        return 1
    return 0