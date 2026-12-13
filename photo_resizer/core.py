"""Логика пакетного изменения размера фотографий.

Модуль не зависит от графического интерфейса: его используют GUI,
командная строка и тесты. Оригиналы никогда не изменяются: результат
записывается в отдельную копию папки.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Literal

from PIL import Image, ImageOps, UnidentifiedImageError

Side = Literal["width", "height", "long", "short"]

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".jpe",
        ".jfif",
        ".png",
        ".webp",
        ".bmp",
        ".tif",
        ".tiff",
        ".gif",
    }
)

SIDE_TITLES: dict[str, str] = {
    "width": "ширина",
    "height": "высота",
    "long": "длинная сторона",
    "short": "короткая сторона",
}

MIN_SIDE = 1
MAX_SIDE = 20000
MIN_QUALITY = 1
MAX_QUALITY = 100

_FORMAT_BY_SUFFIX: dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".jpe": "JPEG",
    ".jfif": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".gif": "GIF",
}

_METADATA_FORMATS = frozenset({"JPEG", "PNG", "WEBP", "TIFF"})
_EXIF_ORIENTATION = 0x0112

class ResizeError(Exception):
    """Ошибка, которую можно показать пользователю обычным текстом."""

@dataclass(frozen=True)
class ImageInfo:
    """Информация об одном изображении (используется для предпросмотра)."""
    path: Path
    rel_path: Path
    width: int
    height: int

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

@dataclass
class ScanResult:
    """Результат быстрого сканирования папки."""
    root: Path
    total_images: int
    samples: list[ImageInfo] = field(default_factory=list)
    unreadable: int = 0

@dataclass
class FileResult:
    """Результат обработки одного файла."""
    rel_path: Path
    status: str  # "resized" | "skipped" | "copied" | "error"
    kind: str = "image"  # "image" | "other"
    message: str = ""
    original_size: tuple[int, int] | None = None
    new_size: tuple[int, int] | None = None
    bytes_before: int = 0
    bytes_after: int = 0

@dataclass(frozen=True)
class ProgressEvent:
    """Событие прогресса: отправляется после каждого обработанного фото."""
    done: int
    total: int
    rel_path: Path | None = None
    result: FileResult | None = None

    @property
    def percent(self) -> float:
        return 0.0 if self.total <= 0 else 100.0 * self.done / self.total

@dataclass
class BatchReport:
    """Итоги обработки папки."""
    source: Path
    destination: Path
    side: str
    target: int
    total_images: int = 0
    results: list[FileResult] = field(default_factory=list)
    cancelled: bool = False
    elapsed: float = 0.0

    def count(self, status: str) -> int:
        return sum(1 for r in self.results if r.status == status)

    @property
    def resized(self) -> int:
        return self.count("resized")

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results if r.kind == "image" and r.status == "skipped")

    @property
    def errors(self) -> int:
        return self.count("error")

    @property
    def other_copied(self) -> int:
        return sum(1 for r in self.results if r.kind == "other" and r.status == "copied")

    @property
    def bytes_before(self) -> int:
        return sum(r.bytes_before for r in self.results if r.kind == "image")

    @property
    def bytes_after(self) -> int:
        return sum(r.bytes_after for r in self.results if r.kind == "image")

    def summary_lines(self) -> list[str]:
        lines: list[str] = []
        if self.cancelled:
            lines.append("Обработка была остановлена пользователем.")
        lines.append(
            f"Фото: {self.total_images} "
            f"(изменено {self.resized}, пропущено {self.skipped}, ошибок {self.errors})"
        )
        if self.other_copied:
            lines.append(f"Другие файлы: {self.other_copied} скопировано без изменений")

        before, after = self.bytes_before, self.bytes_after
        if before > 0:
            if after < before:
                saved = round((before - after) / before * 100)
                lines.append(
                    f"Размер фото: {human_bytes(before)} → {human_bytes(after)} "
                    f"(меньше на {saved} %)"
                )
            else:
                lines.append(f"Размер фото: {human_bytes(before)} → {human_bytes(after)}")
        lines.append(f"Время: {self.elapsed:.1f} с")
        lines.append(f"Результат: {self.destination}")
        return lines

    def summary_text(self) -> str:
        return "\n".join(self.summary_lines())

def human_bytes(num: int | float) -> str:
    """Превращает количество байт в читаемую строку (1.4 МБ)."""
    value = float(num)
    if value < 1024:
        return f"{int(value)} Б"
    for unit in ("КБ", "МБ", "ГБ", "ТБ"):
        value /= 1024.0
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}"
    return f"{value:.1f} ТБ"

def compute_target_size(
    width: int,
    height: int,
    side: str,
    target: int,
    allow_upscale: bool = False,
) -> tuple[int, int]:
    """Считает новый размер: одна сторона задаётся, вторая — по пропорции."""
    if width < 1 or height < 1:
        raise ValueError("Размер изображения должен быть положительным")
    if side not in SIDE_TITLES:
        raise ValueError(f"Неизвестная сторона: {side!r}")
    if not MIN_SIDE <= target <= MAX_SIDE:
        raise ValueError(f"Целевой размер должен быть от {MIN_SIDE} до {MAX_SIDE} px")

    reference = {
        "width": width,
        "height": height,
        "long": max(width, height),
        "short": min(width, height),
    }[side]

    factor = target / reference
    if not allow_upscale and factor > 1.0:
        factor = 1.0

    return max(1, round(width * factor)), max(1, round(height * factor))

def iter_image_files(root: str | Path) -> Iterator[Path]:
    """Перебирает изображения в папке и всех вложенных папках."""
    root = Path(root)
    for current, dirs, files in os.walk(root):
        dirs.sort(key=str.lower)
        files.sort(key=str.lower)
        for name in files:
            path = Path(current) / name
            if path.suffix.lower() in SUPPORTED_EXTENSIONS:
                yield path

def scan_folder(root: str | Path, sample_limit: int = 12) -> ScanResult:
    """Считает количество фото и запоминает несколько примеров для предпросмотра."""
    root = Path(root)
    total = 0
    unreadable = 0
    samples: list[ImageInfo] = []

    for path in iter_image_files(root):
        total += 1
        if len(samples) >= sample_limit:
            continue
        try:
            with Image.open(path) as image:
                width, height = image.size
                try:
                    orientation = image.getexif().get(_EXIF_ORIENTATION, 1)
                except Exception:  # noqa: BLE001 - битый EXIF не должен мешать
                    orientation = 1
                if orientation in (5, 6, 7, 8):
                    width, height = height, width
                samples.append(
                    ImageInfo(
                        path=path,
                        rel_path=path.relative_to(root),
                        width=width,
                        height=height,
                    )
                )
        except (UnidentifiedImageError, OSError, ValueError):
            unreadable += 1

    return ScanResult(root=root, total_images=total, samples=samples, unreadable=unreadable)

def check_paths(source: str | Path, destination: str | Path) -> None:
    """Проверяет папки до начала работы и поднимает ResizeError с понятным текстом."""
    source_path = Path(source).expanduser()
    destination_path = Path(destination).expanduser()

    if not str(source_path).strip():
        raise ResizeError("Не выбрана папка с фотографиями.")
    if not str(destination_path).strip():
        raise ResizeError("Не выбрана папка для результата.")
    if not source_path.exists():
        raise ResizeError(f"Исходная папка не найдена:\n{source_path}")
    if not source_path.is_dir():
        raise ResizeError(f"Это не папка:\n{source_path}")

    try:
        with os.scandir(source_path):
            pass
    except PermissionError as exc:
        raise ResizeError(f"Нет доступа к папке:\n{source_path}") from exc
    except OSError as exc:
        raise ResizeError(f"Не удалось открыть папку:\n{source_path}\n({exc})") from exc

    try:
        source_resolved = source_path.resolve()
        destination_resolved = destination_path.resolve()
    except OSError as exc:
        raise ResizeError(f"Не удалось определить путь:\n{exc}") from exc

    if destination_resolved == source_resolved:
        raise ResizeError("Папка результата совпадает с исходной папкой.")

    if destination_resolved.is_relative_to(source_resolved):
        raise ResizeError(
            "Папка результата не должна находиться внутри исходной папки — "
            "иначе копирование зациклится.\n\nВыберите папку рядом, а не внутри."
        )

    if source_resolved.is_relative_to(destination_resolved):
        raise ResizeError(
            "Папка результата не должна содержать исходную папку целиком.\n\n"
            "Выберите отдельную папку рядом."
        )

    if destination_path.exists() and not destination_path.is_dir():
        raise ResizeError(f"Путь для результата занят файлом:\n{destination_path}")

def _normalise_format(image_format: str | None, suffix: str) -> str | None:
    fmt = (image_format or "").upper()
    if fmt in {"JPG", "MPO"}:
        fmt = "JPEG"
    elif fmt == "TIF":
        fmt = "TIFF"

    if fmt in {"JPEG", "PNG", "WEBP", "BMP", "GIF", "TIFF"}:
        return fmt
    return _FORMAT_BY_SUFFIX.get(suffix.lower())

def _has_alpha(image: Image.Image) -> bool:
    if image.mode in {"RGBA", "LA"}:
        return True
    return image.mode == "P" and "transparency" in image.info

def _flatten_on_white(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    try:
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    finally:
        rgba.close()

def _save_image(
    image: Image.Image,
    destination: Path,
    fmt: str,
    quality: int,
    preserve_metadata: bool,
    info: dict,
) -> None:
    params: dict = {}

    if preserve_metadata and fmt in _METADATA_FORMATS:
        exif = info.get("exif")
        if exif:
            params["exif"] = exif
        icc_profile = info.get("icc_profile")
        if icc_profile:
            params["icc_profile"] = icc_profile
        dpi = info.get("dpi")
        if dpi:
            params["dpi"] = dpi

    if fmt == "JPEG":
        params.update(quality=quality, optimize=True, progressive=True)
    elif fmt == "WEBP":
        params.update(quality=quality, method=4)
    elif fmt == "PNG":
        params.update(optimize=True)

    image.save(destination, format=fmt, **params)

def resize_image_file(
    source: str | Path,
    destination: str | Path,
    *,
    rel_path: Path,
    side: str,
    target: int,
    allow_upscale: bool = False,
    jpeg_quality: int = 90,
    preserve_metadata: bool = True,
) -> FileResult:
    """Изменяет размер одного изображения. Исходный файл не трогает."""
    source_path = Path(source)
    destination_path = Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)

    stat = source_path.stat()
    bytes_before = stat.st_size
    quality = max(MIN_QUALITY, min(MAX_QUALITY, int(jpeg_quality)))

    with Image.open(source_path) as opened:
        fmt = _normalise_format(opened.format, source_path.suffix)
        if fmt is None:
            shutil.copy2(source_path, destination_path)
            bytes_after = destination_path.stat().st_size
            return FileResult(
                rel_path=rel_path,
                status="skipped",
                message="формат не поддерживается — файл скопирован без изменений",
                bytes_before=bytes_before,
                bytes_after=bytes_after,
            )

        if getattr(opened, "n_frames", 1) > 1 and fmt in {"GIF", "WEBP"}:
            shutil.copy2(source_path, destination_path)
            bytes_after = destination_path.stat().st_size
            return FileResult(
                rel_path=rel_path,
                status="skipped",
                message="анимация — файл скопирован без изменений",
                bytes_before=bytes_before,
                bytes_after=bytes_after,
            )

        image = ImageOps.exif_transpose(opened)
        try:
            original_size = image.size
            new_size = compute_target_size(
                original_size[0],
                original_size[1],
                side,
                target,
                allow_upscale=allow_upscale,
            )

            if new_size == original_size:
                shutil.copy2(source_path, destination_path)
                bytes_after = destination_path.stat().st_size
                message = (
                    "фото меньше целевого размера — не увеличиваем"
                    if not allow_upscale
                    else "размер не изменился"
                )
                return FileResult(
                    rel_path=rel_path,
                    status="skipped",
                    message=message,
                    original_size=original_size,
                    new_size=new_size,
                    bytes_before=bytes_before,
                    bytes_after=bytes_after,
                )

            resized = image.resize(new_size, Image.Resampling.LANCZOS)
            to_save = resized
            try:
                if fmt == "JPEG" and (_has_alpha(resized) or resized.mode not in {"RGB", "L", "CMYK"}):
                    to_save = _flatten_on_white(resized)
                    resized.close()

                try:
                    _save_image(
                        to_save,
                        destination_path,
                        fmt,
                        quality,
                        preserve_metadata,
                        image.info,
                    )
                except Exception:
                    try:
                        destination_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
            finally:
                to_save.close()

            try:
                os.utime(
                    destination_path,
                    (stat.st_atime, stat.st_mtime),
                )
            except OSError:
                pass

            bytes_after = destination_path.stat().st_size
            return FileResult(
                rel_path=rel_path,
                status="resized",
                original_size=original_size,
                new_size=new_size,
                bytes_before=bytes_before,
                bytes_after=bytes_after,
            )
        finally:
            image.close()

def process_folder(
    source: str | Path,
    destination: str | Path,
    *,
    side: str,
    target: int,
    allow_upscale: bool = False,
    jpeg_quality: int = 90,
    preserve_metadata: bool = True,
    copy_other_files: bool = True,
    overwrite: bool = False,
    progress: Callable[[ProgressEvent], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> BatchReport:
    """Обрабатывает всю папку: создаёт копию структуры и меняет размер фото."""
    source_path = Path(source).expanduser()
    destination_path = Path(destination).expanduser()

    # Проверяем параметры один раз, до создания файлов.
    compute_target_size(100, 100, side, target, allow_upscale=allow_upscale)
    check_paths(source_path, destination_path)

    if destination_path.exists():
        try:
            with os.scandir(destination_path) as entries:
                not_empty = any(True for _ in entries)
        except OSError:
            not_empty = True
        if not_empty and not overwrite:
            raise ResizeError(
                "Папка результата уже существует и не пуста:\n"
                f"{destination_path}\n\n"
                "Выберите другую папку или разрешите перезапись."
            )

    try:
        destination_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ResizeError(f"Не удалось создать папку результата:\n{destination_path}\n({exc})") from exc

    image_paths = sorted(iter_image_files(source_path), key=lambda p: str(p).lower())
    report = BatchReport(
        source=source_path,
        destination=destination_path,
        side=side,
        target=target,
        total_images=len(image_paths),
    )

    if progress is not None:
        progress(ProgressEvent(done=0, total=len(image_paths)))

    started = time.perf_counter()
    done = 0

    for current, dirs, files in os.walk(source_path):
        dirs.sort(key=str.lower)
        files.sort(key=str.lower)

        rel_dir = Path(current).relative_to(source_path)
        try:
            (destination_path / rel_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ResizeError(
                f"Не удалось создать папку:\n{destination_path / rel_dir}\n({exc})"
            ) from exc

        for name in files:
            if should_cancel is not None and should_cancel():
                report.cancelled = True
                break

            source_file = Path(current) / name
            rel_path = source_file.relative_to(source_path)
            destination_file = destination_path / rel_path

            if source_file.suffix.lower() not in SUPPORTED_EXTENSIONS:
                if not copy_other_files:
                    continue
                try:
                    destination_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_file, destination_file)
                    report.results.append(
                        FileResult(
                            rel_path=rel_path,
                            status="copied",
                            kind="other",
                            bytes_before=source_file.stat().st_size,
                            bytes_after=destination_file.stat().st_size,
                        )
                    )
                except OSError as exc:
                    report.results.append(
                        FileResult(
                            rel_path=rel_path,
                            status="error",
                            kind="other",
                            message=f"не удалось скопировать: {exc}",
                        )
                    )
                continue

            try:
                result = resize_image_file(
                    source_file,
                    destination_file,
                    rel_path=rel_path,
                    side=side,
                    target=target,
                    allow_upscale=allow_upscale,
                    jpeg_quality=jpeg_quality,
                    preserve_metadata=preserve_metadata,
                )
            except Exception as exc:  # noqa: BLE001 - один битый файл не должен ломать папку
                try:
                    bytes_before = source_file.stat().st_size
                except OSError:
                    bytes_before = 0
                result = FileResult(
                    rel_path=rel_path,
                    status="error",
                    message=f"{type(exc).__name__}: {exc}",
                    bytes_before=bytes_before,
                )

            report.results.append(result)
            done += 1
            if progress is not None:
                progress(
                    ProgressEvent(
                        done=done,
                        total=len(image_paths),
                        rel_path=rel_path,
                        result=result,
                    )
                )

        if report.cancelled:
            break

    report.elapsed = time.perf_counter() - started
    return report