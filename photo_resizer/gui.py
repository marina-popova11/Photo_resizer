"""Графический интерфейс Photo Resizer (tkinter)."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from PIL import Image, ImageOps, ImageTk

from . import core
from .core import (
    MAX_QUALITY,
    MAX_SIDE,
    MIN_QUALITY,
    MIN_SIDE,
    SIDE_TITLES,
    BatchReport,
    ProgressEvent,
    ResizeError,
    check_paths,
    compute_target_size,
    human_bytes,
    process_folder,
    scan_folder,
)
from .icon import create_app_icon

APP_TITLE = "Photo Resizer — изменение размера фотографий"
SETTINGS_APP_NAME = "PhotoResizer"

_SIDE_ORDER = ("width", "height", "long", "short")

def _settings_path() -> Path:
    base = os.getenv("APPDATA") or os.getenv("XDG_CONFIG_HOME")
    if base:
        directory = Path(base) / SETTINGS_APP_NAME
    else:
        directory = Path.home() / f".{SETTINGS_APP_NAME.lower()}"
    return directory / "settings.json"

def _load_settings() -> dict:
    try:
        with open(_settings_path(), encoding="utf-8") as handle:
            data = json.load(handle)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

def _save_settings(data: dict) -> None:
    try:
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass

def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = max(1, limit // 2 - 1)
    tail = max(1, limit - head - 1)
    return text[:head] + "…" + text[-tail:]

def _open_folder(path: str | Path) -> None:
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.run(["open", path], check=False)
    else:
        subprocess.run(["xdg-open", path], check=False)

class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()

        self._settings = _load_settings()
        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._last_result_dir: Path | None = None
        self._scan: core.ScanResult | None = None
        self._scanning = False
        self._scan_token = 0
        self._scan_after_id: str | None = None
        self._dest_manual = False
        self._last_suggestion = ""
        self._thumb_image: ImageTk.PhotoImage | None = None
        self._window_icon: ImageTk.PhotoImage | None = None
        self._busy = False

        self.title(APP_TITLE)
        self.minsize(900, 820)
        geometry = self._settings.get("geometry")
        self.geometry(geometry if isinstance(geometry, str) else "1000x980")

        self.side_var = tk.StringVar(value=str(self._settings.get("side", "width")))
        self.target_var = tk.StringVar(value=str(self._settings.get("target", 1600)))
        self.quality_var = tk.StringVar(value=str(self._settings.get("quality", 90)))
        self.allow_upscale_var = tk.BooleanVar(
            value=bool(self._settings.get("allow_upscale", False))
        )
        self.preserve_metadata_var = tk.BooleanVar(
            value=bool(self._settings.get("preserve_metadata", True))
        )
        self.copy_other_var = tk.BooleanVar(value=bool(self._settings.get("copy_other", True)))

        source = str(self._settings.get("source", "") or "")
        if source and not Path(source).is_dir():
            source = ""
        self.source_var = tk.StringVar(value=source)
        self.dest_var = tk.StringVar(value="")

        self._build_ui()
        self._apply_icon()
        self._set_access("Доступ к папке: не выбран", "#6b7280")

        self.source_var.trace_add("write", self._on_source_changed)
        self.target_var.trace_add("write", lambda *_: self._update_preview())
        self.side_var.trace_add("write", lambda *_: self._update_preview())
        self.allow_upscale_var.trace_add("write", lambda *_: self._update_preview())

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _event: self._cancel_processing())

        self.after(80, self._poll)
        self.after(150, self._initial_scan)
        if not self._settings.get("welcome_seen"):
            self.after(400, self._show_welcome)

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        ui_font = ("Segoe UI", 10) if sys.platform == "win32" else "TkDefaultFont"
        bold_font = ("Segoe UI Semibold", 15) if sys.platform == "win32" else ("TkDefaultFont", 15, "bold")
        log_font = ("Consolas", 9) if sys.platform == "win32" else ("TkFixedFont", 9)
        self.option_add("*Font", ui_font)

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Hint.TLabel", foreground="#6b7280")
        style.configure("Section.TLabelframe.Label", font=(ui_font[0], 10, "bold"))
        style.configure("Start.TButton", padding=(14, 6))
        style.configure("TButton", padding=(10, 4))

        # Вертикальный разделитель: журнал можно растянуть мышью.
        self.paned = ttk.PanedWindow(self, orient="vertical")
        self.paned.pack(fill="both", expand=True)
        top = ttk.Frame(self.paned)
        self._top_frame = top
        self.paned.add(top, weight=0)

        # Заголовок
        header = ttk.Frame(top, padding=(18, 8, 18, 0))
        header.pack(fill="x")
        icon_image = create_app_icon(44)
        self._header_icon = ImageTk.PhotoImage(icon_image)
        ttk.Label(header, image=self._header_icon).pack(side="left", padx=(0, 10))
        text_box = ttk.Frame(header)
        text_box.pack(side="left", fill="x", expand=True)
        ttk.Label(text_box, text="Photo Resizer", font=bold_font).pack(anchor="w")
        ttk.Label(
            text_box,
            text="Уменьшает размер фотографий целой папки и сохраняет результат в копию — оригиналы не меняются.",
            style="Hint.TLabel",
            wraplength=760,
        ).pack(anchor="w")

        # 1. Папки
        folders = ttk.LabelFrame(top, text=" 1. Папки ", padding=(12, 4))
        folders.pack(fill="x", padx=18, pady=(6, 4))
        folders.columnconfigure(1, weight=1)

        ttk.Label(folders, text="Исходная папка с фото:").grid(
            row=0, column=0, sticky="w", pady=(1, 3)
        )
        self.source_entry = ttk.Entry(folders, textvariable=self.source_var)
        self.source_entry.grid(row=0, column=1, sticky="ew", padx=8, pady=(1, 3))
        self.pick_source_button = ttk.Button(
            folders, text="Выбрать папку…", command=self._choose_source
        )
        self.pick_source_button.grid(row=0, column=2, pady=(1, 3))

        ttk.Label(folders, text="Папка результата (копия):").grid(
            row=1, column=0, sticky="w", pady=3
        )
        self.dest_entry = ttk.Entry(folders, textvariable=self.dest_var)
        self.dest_entry.grid(row=1, column=1, sticky="ew", padx=8, pady=3)
        self.pick_dest_button = ttk.Button(
            folders, text="Выбрать папку…", command=self._choose_dest
        )
        self.pick_dest_button.grid(row=1, column=2, pady=3)
        self.dest_entry.bind("<KeyRelease>", self._mark_dest_manual)

        self.access_label = tk.Label(
            folders,
            text="",
            anchor="w",
            font=(ui_font[0], 9),
        )
        self.access_label.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # 2. Размер
        size_frame = ttk.LabelFrame(top, text=" 2. Размер ", padding=(12, 4))
        size_frame.pack(fill="x", padx=18, pady=4)

        row = ttk.Frame(size_frame)
        row.pack(fill="x", pady=1)
        ttk.Label(row, text="Сторона для расчёта:").pack(side="left")
        self.side_radios: list[ttk.Radiobutton] = []
        for value in _SIDE_ORDER:
            radio = ttk.Radiobutton(
                row, text=SIDE_TITLES[value], value=value, variable=self.side_var
            )
            radio.pack(side="left", padx=(10, 0))
            self.side_radios.append(radio)

        row = ttk.Frame(size_frame)
        row.pack(fill="x", pady=(4, 1))
        ttk.Label(row, text="Целевой размер:").pack(side="left")
        self.target_spin = ttk.Spinbox(
            row,
            from_=16,
            to=MAX_SIDE,
            increment=50,
            width=7,
            textvariable=self.target_var,
        )
        self.target_spin.pack(side="left", padx=(8, 4))
        ttk.Label(row, text="px").pack(side="left")
        ttk.Label(
            row,
            text="вторая сторона — автоматически",
            style="Hint.TLabel",
        ).pack(side="left", padx=(8, 0))
        ttk.Label(row, text="Качество:").pack(side="left", padx=(22, 0))
        self.quality_spin = ttk.Spinbox(
            row,
            from_=MIN_QUALITY,
            to=MAX_QUALITY,
            increment=5,
            width=6,
            textvariable=self.quality_var,
        )
        self.quality_spin.pack(side="left", padx=(8, 0))
        ttk.Label(
            row,
            text="(80–90 — легче файл)",
            style="Hint.TLabel",
        ).pack(side="left", padx=(6, 0))

        row = ttk.Frame(size_frame)
        row.pack(fill="x", pady=(5, 0))
        self.upscale_check = ttk.Checkbutton(
            row,
            text="Не увеличивать фото, которые меньше целевого размера",
            variable=self.allow_upscale_var,
            command=self._toggle_upscale_label,
        )
        self.upscale_check.pack(side="left")
        self.upscale_check.configure(text=self._upscale_text(self.allow_upscale_var.get()))
        self.metadata_check = ttk.Checkbutton(
            row,
            text="Сохранять EXIF/ICC/DPI",
            variable=self.preserve_metadata_var,
        )
        self.metadata_check.pack(side="left", padx=(16, 0))
        self.copy_other_check = ttk.Checkbutton(
            row,
            text="Копировать остальные файлы",
            variable=self.copy_other_var,
        )
        self.copy_other_check.pack(side="left", padx=(16, 0))

        # 3. Предпросмотр
        preview = ttk.LabelFrame(top, text=" 3. Предпросмотр ", padding=(12, 4))
        preview.pack(fill="x", padx=18, pady=4)
        thumb_holder = tk.Frame(
            preview,
            width=136,
            height=136,
            bg="#f3f4f6",
            highlightbackground="#d1d5db",
            highlightthickness=1,
        )
        thumb_holder.pack(side="left", padx=(0, 12))
        thumb_holder.pack_propagate(False)
        self.thumb_label = tk.Label(
            thumb_holder,
            text="нет фото",
            bg="#f3f4f6",
            fg="#9ca3af",
            font=(ui_font[0], 9),
        )
        self.thumb_label.pack(expand=True, fill="both")
        self.preview_text = tk.Label(
            preview,
            text="Нажмите «Выбрать папку…» — программа попросит доступ только к этой папке.",
            justify="left",
            anchor="nw",
            fg="#374151",
            font=(ui_font[0], 9),
            wraplength=720,
        )
        self.preview_text.pack(side="left", fill="both", expand=True)

        # 4. Кнопки и прогресс
        actions = ttk.Frame(top, padding=(18, 2))
        actions.pack(fill="x", pady=(4, 4))
        self.start_button = ttk.Button(
            actions, text="Обработать папку", style="Start.TButton", command=self._start
        )
        self.start_button.pack(side="left")
        self.cancel_button = ttk.Button(
            actions, text="Отмена", command=self._cancel_processing, state="disabled"
        )
        self.cancel_button.pack(side="left", padx=8)
        self.open_button = ttk.Button(
            actions, text="Открыть результат", command=self._open_result, state="disabled"
        )
        self.open_button.pack(side="left")

        self.progress = ttk.Progressbar(actions, orient="horizontal", mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=14)
        self.progress_label = ttk.Label(actions, text="0 %", style="Hint.TLabel")
        self.progress_label.pack(side="left")

        # Журнал — отдельная нижняя панель с перетаскиваемой границей.
        log_container = ttk.Frame(self.paned, padding=(18, 4, 18, 14))
        self.paned.add(log_container, weight=1)

        log_frame = ttk.LabelFrame(log_container, text=" Журнал ", padding=(6, 6))
        log_frame.pack(fill="both", expand=True)

        log_toolbar = ttk.Frame(log_frame)
        log_toolbar.pack(fill="x", pady=(0, 4))
        ttk.Label(
            log_toolbar,
            text="Высоту можно менять: потяните за разделитель выше или растяните окно.",
            style="Hint.TLabel",
        ).pack(side="left")
        self.save_log_button = ttk.Button(
            log_toolbar, text="Сохранить…", command=self._save_log
        )
        self.save_log_button.pack(side="right")
        self.clear_log_button = ttk.Button(
            log_toolbar, text="Очистить", command=self._clear_log
        )
        self.clear_log_button.pack(side="right", padx=(0, 6))

        self.log = scrolledtext.ScrolledText(
            log_frame,
            height=14,
            wrap="word",
            font=log_font,
            state="disabled",
            borderwidth=0,
            relief="flat",
        )
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("error", foreground="#b91c1c")
        self.log.tag_configure("skip", foreground="#6b7280")
        self.log.tag_configure("ok", foreground="#166534")
        self.log.tag_configure("head", font=(log_font[0], 9, "bold"))

        self.after(250, self._place_initial_sash)

        self._lock_widgets: list[tk.Widget] = [
            self.source_entry,
            self.dest_entry,
            self.pick_source_button,
            self.pick_dest_button,
            self.target_spin,
            self.quality_spin,
            self.upscale_check,
            self.metadata_check,
            self.copy_other_check,
            *self.side_radios,
        ]

    def _apply_icon(self) -> None:
        try:
            self._window_icon = ImageTk.PhotoImage(create_app_icon(64))
            self.iconphoto(True, self._window_icon)
        except Exception:  # noqa: BLE001 - иконка не критична
            pass

    @staticmethod
    def _upscale_text(upscale_allowed: bool) -> str:
        return (
            "Увеличивать маленькие фото до целевого размера"
            if upscale_allowed
            else "Не увеличивать фото, которые меньше целевого размера"
        )

    def _toggle_upscale_label(self) -> None:
        self.upscale_check.configure(text=self._upscale_text(self.allow_upscale_var.get()))

    def _set_access(self, text: str, color: str) -> None:
        self.access_label.configure(text=text, fg=color)

    def _log(self, line: str, tag: str | None = None) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n", tag)
        try:
            last_line = int(float(self.log.index("end-1c").split(".")[0]))
        except (ValueError, IndexError):
            last_line = 0
        if last_line > 4000:
            self.log.delete("1.0", "1000.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _save_log(self) -> None:
        text = self.log.get("1.0", "end-1c").strip()
        if not text:
            messagebox.showinfo(
                "Журнал пуст", "В журнале пока нет записей.", parent=self
            )
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Сохранить журнал",
            defaultextension=".txt",
            initialfile="photo_resizer_log.txt",
            filetypes=[("Текстовый файл", "*.txt"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            Path(path).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            messagebox.showerror(
                "Не удалось сохранить журнал", str(exc), parent=self
            )
        else:
            self._log(f"Журнал сохранён: {path}", "skip")

    def _place_initial_sash(self) -> None:
        """Ставит разделитель так, чтобы журналу сразу хватило места."""

        try:
            height = self.paned.winfo_height()
        except tk.TclError:
            return
        if height <= 100:
            self.after(150, self._place_initial_sash)
            return
        try:
            top_needed = self._top_frame.winfo_reqheight()
            # Журналу — около 320 px, настройки сверху не сжимаем без нужды.
            position = max(height - 320, top_needed)
            position = min(position, height - 220)
            self.paned.sashpos(0, max(200, position))
        except tk.TclError:
            pass

    # ------------------------------------------------------------- folders

    def _mark_dest_manual(self, _event: tk.Event) -> None:
        self._dest_manual = True

    def _choose_source(self) -> None:
        initial = self.source_var.get().strip() or str(Path.home())
        folder = filedialog.askdirectory(
            parent=self,
            title="Разрешить доступ и выбрать папку с фотографиями",
            initialdir=initial if Path(initial).is_dir() else str(Path.home()),
            mustexist=True,
        )
        if not folder:
            return
        self.source_var.set(str(Path(folder)))
        self._dest_manual = False
        self._update_dest_suggestion()
        self._schedule_scan(0)

    def _choose_dest(self) -> None:
        initial = self.dest_var.get().strip() or self.source_var.get().strip()
        initial_dir = Path(initial) if initial else Path.home()
        if initial_dir.is_file():
            initial_dir = initial_dir.parent
        if not initial_dir.exists():
            initial_dir = Path.home()
        folder = filedialog.askdirectory(
            parent=self,
            title="Куда сохранить копию с уменьшенными фото",
            initialdir=str(initial_dir),
            mustexist=False,
        )
        if not folder:
            return
        self.dest_var.set(str(Path(folder)))
        self._dest_manual = True

    @staticmethod
    def _dest_suggestion(source: str) -> Path:
        source_path = Path(source).expanduser()
        if not source_path.name:
            return Path.home() / "PhotoResizer_result"
        return source_path.parent / f"{source_path.name}_resized"

    def _update_dest_suggestion(self) -> None:
        source = self.source_var.get().strip().strip('"')
        if not source:
            return
        current = self.dest_var.get().strip()
        suggestion = str(self._dest_suggestion(source))
        if not self._dest_manual and (not current or current == self._last_suggestion):
            self.dest_var.set(suggestion)
            self._last_suggestion = suggestion

    def _on_source_changed(self, *_args: object) -> None:
        self._scan = None
        self._update_dest_suggestion()
        self._schedule_scan()

    def _schedule_scan(self, delay: int = 600) -> None:
        if self._scan_after_id is not None:
            try:
                self.after_cancel(self._scan_after_id)
            except (ValueError, tk.TclError):
                pass
        self._scan_after_id = self.after(delay, self._scan_current_source)

    def _initial_scan(self) -> None:
        if self.source_var.get().strip():
            self._update_dest_suggestion()
            self._scan_current_source()

    def _scan_current_source(self) -> None:
        self._scan_after_id = None
        raw = self.source_var.get().strip().strip('"')
        if not raw:
            self._scan = None
            self._set_access("Доступ к папке: не выбран", "#6b7280")
            self.preview_text.configure(
                text="Нажмите «Выбрать папку…» — программа попросит доступ только к этой папке."
            )
            self._set_thumbnail(None)
            return

        folder = Path(raw).expanduser()
        if not folder.is_dir():
            self._scan = None
            self._scanning = False
            self._set_access("Доступ к папке: папка не найдена", "#b91c1c")
            self.preview_text.configure(
                text="Папка не найдена. Проверьте путь или выберите её кнопкой «Выбрать папку…»."
            )
            self._set_thumbnail(None)
            return

        self._scan_token += 1
        token = self._scan_token
        self._scanning = True
        self._set_access("Доступ к папке: проверяю…", "#6b7280")
        self.preview_text.configure(text="Сканирую папку…")

        def work() -> None:
            try:
                result: object = scan_folder(folder)
            except Exception as exc:  # noqa: BLE001 - покажем ошибку в интерфейсе
                result = exc
            self._queue.put(("scan", (token, result)))

        threading.Thread(target=work, daemon=True).start()

    def _set_thumbnail(self, path: Path | None) -> None:
        if path is None:
            self._thumb_image = None
            self.thumb_label.configure(image="", text="нет фото")
            return
        try:
            with Image.open(path) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((120, 120), Image.Resampling.LANCZOS)
                if image.mode not in {"RGB", "RGBA"}:
                    image = image.convert("RGBA")
                self._thumb_image = ImageTk.PhotoImage(image)
            self.thumb_label.configure(image=self._thumb_image, text="")
        except Exception:  # noqa: BLE001 - миниатюра не критична
            self._thumb_image = None
            self.thumb_label.configure(image="", text="нет превью")

    # ------------------------------------------------------------- preview

    def _update_preview(self) -> None:
        if self._scan is None:
            if not self._scanning:
                self.preview_text.configure(
                    text="Выберите папку с фотографиями — здесь появится расчёт нового размера."
                )
            return

        scan = self._scan
        if scan.total_images == 0:
            self.preview_text.configure(
                text="В папке не найдено поддерживаемых изображений.\n"
                "Поддерживаются: JPG, PNG, WebP, BMP, TIFF, GIF."
            )
            return

        lines = [f"Найдено изображений: {scan.total_images}"]
        if scan.unreadable:
            lines.append(f"Не удалось прочитать: {scan.unreadable}")

        try:
            target = int(self.target_var.get().strip())
            side = self.side_var.get()
            allow_upscale = self.allow_upscale_var.get()
            if side not in SIDE_TITLES:
                raise ValueError
        except ValueError:
            lines.append("")
            lines.append("Укажите корректный целевой размер, чтобы увидеть расчёт.")
            self.preview_text.configure(text="\n".join(lines))
            return

        if not MIN_SIDE <= target <= MAX_SIDE:
            lines.append("")
            lines.append(f"Целевой размер должен быть от {MIN_SIDE} до {MAX_SIDE} px.")
            self.preview_text.configure(text="\n".join(lines))
            return

        samples = scan.samples[:2]
        for info in samples:
            try:
                new_width, new_height = compute_target_size(
                    info.width,
                    info.height,
                    side,
                    target,
                    allow_upscale=allow_upscale,
                )
            except ValueError:
                new_width, new_height = info.width, info.height
            line = (
                f"• {_shorten(str(info.rel_path), 32)}: "
                f"{info.width}×{info.height} → {new_width}×{new_height}"
            )
            if (new_width, new_height) == (info.width, info.height) and not allow_upscale:
                line += " (как есть)"
            lines.append(line)

        if scan.total_images > len(samples):
            lines.append(
                f"…и ещё {scan.total_images - len(samples)} фото — "
                "вторая сторона у каждого своя."
            )
        if not allow_upscale:
            lines.append("Фото меньше целевого размера останутся как есть.")
        lines.append(f"Итог: {SIDE_TITLES[side]} ≈ {target} px, пропорции сохраняются.")
        self.preview_text.configure(text="\n".join(lines))

    # ------------------------------------------------------------ actions

    def _open_result(self) -> None:
        if self._last_result_dir is None:
            return
        try:
            _open_folder(self._last_result_dir)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self)

    def _start(self) -> None:
        try:
            source = self._require_path(
                self.source_var, "Выберите исходную папку с фотографиями."
            )
            destination = self._require_path(
                self.dest_var, "Выберите папку, куда сохранить результат."
            )
            target = self._read_int(
                self.target_var, "Целевой размер", MIN_SIDE, MAX_SIDE
            )
            quality = self._read_int(
                self.quality_var, "Качество", MIN_QUALITY, MAX_QUALITY
            )
            check_paths(source, destination)
        except ResizeError as exc:
            messagebox.showerror("Проверьте настройки", str(exc), parent=self)
            return

        if self._scan is not None and self._scan.total_images == 0:
            messagebox.showwarning(
                "Нет изображений",
                "В выбранной папке не найдено поддерживаемых изображений.",
                parent=self,
            )
            return

        overwrite = False
        destination_path = Path(destination)
        if destination_path.exists():
            try:
                not_empty = any(destination_path.iterdir())
            except OSError:
                not_empty = True
            if not_empty:
                if not messagebox.askyesno(
                    "Папка уже существует",
                    f"Папка результата уже не пуста:\n{destination_path}\n\n"
                    "Продолжить и перезаписать совпадающие файлы?",
                    parent=self,
                ):
                    return
                overwrite = True

        self._busy = True
        self._set_busy(True)
        self._cancel_event = threading.Event()
        self._last_result_dir = None
        self.open_button.state(["disabled"])
        self.progress.configure(maximum=1000, value=0)
        self.progress_label.configure(text="0 %")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

        self._log(f"Исходная папка: {source}", "head")
        self._log(f"Папка результата: {destination}", "head")
        self._log(
            f"Параметр: {SIDE_TITLES[self.side_var.get()]} = {target} px, "
            f"качество {quality}, "
            f"увеличение: {'да' if self.allow_upscale_var.get() else 'нет'}"
        )
        self._log("")

        params = {
            "source": source,
            "destination": destination,
            "side": self.side_var.get(),
            "target": target,
            "allow_upscale": self.allow_upscale_var.get(),
            "jpeg_quality": quality,
            "preserve_metadata": self.preserve_metadata_var.get(),
            "copy_other_files": self.copy_other_var.get(),
            "overwrite": overwrite,
        }
        self._worker = threading.Thread(target=self._run_batch, args=(params,), daemon=True)
        self._worker.start()

    def _run_batch(self, params: dict) -> None:
        try:
            report = process_folder(
                params["source"],
                params["destination"],
                side=params["side"],
                target=params["target"],
                allow_upscale=params["allow_upscale"],
                jpeg_quality=params["jpeg_quality"],
                preserve_metadata=params["preserve_metadata"],
                copy_other_files=params["copy_other_files"],
                overwrite=params["overwrite"],
                progress=lambda event: self._queue.put(("progress", event)),
                should_cancel=self._cancel_event.is_set,
            )
            self._queue.put(("done", report))
        except Exception as exc:  # noqa: BLE001 - показываем пользователю
            self._queue.put(("failed", exc))

    def _cancel_processing(self) -> None:
        if not self._busy:
            return
        self._cancel_event.set()
        self.cancel_button.state(["disabled"])
        self._log("Останавливаю после текущего файла…", "skip")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in self._lock_widgets:
            widget.state(["disabled"] if busy else ["!disabled"])
        self.start_button.state(["disabled"] if busy else ["!disabled"])
        self.cancel_button.state(["!disabled"] if busy else ["disabled"])
        self.open_button.state(
            ["disabled"] if busy or self._last_result_dir is None else ["!disabled"]
        )
        if not busy:
            self._toggle_upscale_label()

    def _finish(self, report: BatchReport) -> None:
        self._worker = None
        self._last_result_dir = report.destination
        self._set_busy(False)
        self.progress.configure(
            maximum=max(1, report.total_images),
            value=report.total_images,
        )
        self.progress_label.configure(
            text=f"{report.resized + report.skipped}/{report.total_images}"
            if not report.cancelled
            else "остановлено"
        )

        self._log("")
        for line in report.summary_lines():
            self._log(line)
        self._log("")

        if report.errors and not report.cancelled:
            messagebox.showwarning(
                "Готово с ошибками", report.summary_text(), parent=self
            )
        elif messagebox.askyesno(
            "Готово",
            report.summary_text() + "\n\nОткрыть папку результата?",
            parent=self,
        ):
            self._open_result()

    def _fail(self, exc: Exception) -> None:
        self._worker = None
        self._set_busy(False)
        self.progress_label.configure(text="ошибка")
        self._log(f"Ошибка: {exc}", "error")
        messagebox.showerror("Не удалось обработать папку", str(exc), parent=self)

    # ------------------------------------------------------------- helpers

    def _require_path(self, var: tk.StringVar, error: str) -> str:
        value = var.get().strip().strip('"')
        if not value:
            raise ResizeError(error)
        return value

    @staticmethod
    def _read_int(
        var: tk.StringVar, title: str, minimum: int, maximum: int
    ) -> int:
        raw = var.get().strip().replace(" ", "").replace(",", ".")
        try:
            value = int(raw)
        except ValueError as exc:
            raise ResizeError(f"{title}: введите целое число.") from exc
        if not minimum <= value <= maximum:
            raise ResizeError(f"{title}: допустимо от {minimum} до {maximum}.")
        return value

    @staticmethod
    def _format_result(result: core.FileResult) -> tuple[str, str]:
        rel = result.rel_path.as_posix()
        if result.status == "resized":
            old_width, old_height = result.original_size or (0, 0)
            new_width, new_height = result.new_size or (0, 0)
            return (
                f"✓ {rel} · {old_width}×{old_height} → {new_width}×{new_height} · "
                f"{human_bytes(result.bytes_before)} → {human_bytes(result.bytes_after)}",
                "ok",
            )
        if result.status == "skipped":
            return (f"• {rel} · пропущено: {result.message}", "skip")
        if result.status == "error":
            return (f"✗ {rel} · ошибка: {result.message}", "error")
        return (f"• {rel} · скопировано", "skip")

    # --------------------------------------------------------------- queue

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "scan":
                    self._handle_scan(payload)
                elif kind == "progress":
                    self._handle_progress(payload)
                elif kind == "done":
                    self._finish(payload)
                elif kind == "failed":
                    self._fail(payload)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.after(80, self._poll)

    def _handle_scan(self, payload: tuple[int, object]) -> None:
        token, result = payload
        if token != self._scan_token:
            return
        self._scanning = False
        if isinstance(result, Exception):
            self._scan = None
            self._set_access(f"Не удалось прочитать папку: {result}", "#b91c1c")
            self.preview_text.configure(
                text="Не удалось прочитать папку. Проверьте доступ к ней."
            )
            self._set_thumbnail(None)
            return

        scan = result
        self._scan = scan
        if scan.total_images:
            self._set_access(
                f"Доступ к папке разрешён · найдено фото: {scan.total_images}",
                "#166534",
            )
        else:
            self._set_access("Доступ к папке разрешён · фото не найдено", "#b45309")
        self._set_thumbnail(scan.samples[0].path if scan.samples else None)
        self._update_preview()

    def _handle_progress(self, event: ProgressEvent) -> None:
        total = max(1, event.total)
        self.progress.configure(maximum=total, value=event.done)
        self.progress_label.configure(
            text=f"{event.done} / {event.total} · {event.percent:.0f} %"
        )
        if event.result is not None:
            line, tag = self._format_result(event.result)
            self._log(line, tag)

    # --------------------------------------------------------------- misc

    def _show_welcome(self) -> None:
        messagebox.showinfo(
            "Доступ к папкам",
            "Photo Resizer не получает доступ к дискам автоматически.\n\n"
            "Чтобы разрешить доступ, нажмите «Выбрать папку…» и укажите папку "
            "с фотографиями. Программа будет работать только с папками, "
            "которые вы выбрали сами.\n\n"
            "Оригиналы не изменяются: результат сохраняется в отдельную копию папки.",
            parent=self,
        )
        self._settings["welcome_seen"] = True
        _save_settings(self._settings)

    def _on_close(self) -> None:
        if self._busy:
            if not messagebox.askyesno(
                "Идёт обработка",
                "Остановить обработку и закрыть программу?",
                parent=self,
            ):
                return
            self._cancel_event.set()

        self._settings.update(
            {
                "source": self.source_var.get().strip(),
                "side": self.side_var.get(),
                "target": self.target_var.get().strip(),
                "quality": self.quality_var.get().strip(),
                "allow_upscale": self.allow_upscale_var.get(),
                "preserve_metadata": self.preserve_metadata_var.get(),
                "copy_other": self.copy_other_var.get(),
                "geometry": self.geometry(),
            }
        )
        _save_settings(self._settings)
        self.destroy()

def run() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "PhotoResizer.App"
            )
        except Exception:  # noqa: BLE001
            pass
    app = App()
    app.mainloop()
