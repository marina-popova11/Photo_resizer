"""Photo Resizer: пакетное изменение размера фотографий."""

from .core import (
    BatchReport,
    FileResult,
    ResizeError,
    compute_target_size,
    human_bytes,
    process_folder,
    scan_folder,
)

__all__ = [
    "BatchReport",
    "FileResult",
    "ResizeError",
    "compute_target_size",
    "human_bytes",
    "process_folder",
    "scan_folder",
]

__version__ = "1.0.0"
