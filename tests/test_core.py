from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from photo_resizer.core import (  # noqa: E402
    BatchReport,
    ResizeError,
    compute_target_size,
    process_folder,
    scan_folder,
)


def make_image(path: Path, size: tuple[int, int], color: tuple[int, int, int] = (180, 40, 40)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    try:
        image.save(path, quality=95)
    finally:
        image.close()


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


class ComputeTargetSizeTests(unittest.TestCase):
    def test_width_keeps_aspect(self) -> None:
        self.assertEqual(compute_target_size(4000, 3000, "width", 1600), (1600, 1200))

    def test_height_keeps_aspect(self) -> None:
        self.assertEqual(compute_target_size(4000, 3000, "height", 600), (800, 600))

    def test_long_side_landscape(self) -> None:
        self.assertEqual(compute_target_size(4000, 3000, "long", 2000), (2000, 1500))

    def test_long_side_portrait(self) -> None:
        self.assertEqual(compute_target_size(3000, 4000, "long", 2000), (1500, 2000))

    def test_short_side(self) -> None:
        self.assertEqual(compute_target_size(4000, 3000, "short", 600), (800, 600))

    def test_no_upscale(self) -> None:
        self.assertEqual(compute_target_size(1000, 500, "width", 2000), (1000, 500))

    def test_upscale_allowed(self) -> None:
        self.assertEqual(
            compute_target_size(1000, 500, "width", 2000, allow_upscale=True), (2000, 1000)
        )

    def test_invalid_arguments(self) -> None:
        with self.assertRaises(ValueError):
            compute_target_size(100, 100, "width", 0)
        with self.assertRaises(ValueError):
            compute_target_size(100, 100, "diagonal", 100)
        with self.assertRaises(ValueError):
            compute_target_size(0, 100, "width", 100)


class ProcessFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.source = self.root / "Фото"
        self.dest = self.root / "Фото_resized"

        make_image(self.source / "a.jpg", (400, 300))
        make_image(self.source / "sub" / "b.png", (300, 150))
        (self.source / "sub" / "readme.txt").write_text("hello", encoding="utf-8")
        (self.source / "empty").mkdir(parents=True)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_resizes_copy_and_keeps_originals(self) -> None:
        report = process_folder(self.source, self.dest, side="width", target=200)

        self.assertEqual(report.resized, 2)
        self.assertEqual(report.errors, 0)
        self.assertEqual(report.other_copied, 1)
        self.assertEqual(image_size(self.dest / "a.jpg"), (200, 150))
        self.assertEqual(image_size(self.dest / "sub" / "b.png"), (200, 100))
        self.assertEqual(image_size(self.source / "a.jpg"), (400, 300))
        self.assertEqual(
            (self.dest / "sub" / "readme.txt").read_text(encoding="utf-8"), "hello"
        )
        self.assertTrue((self.dest / "empty").is_dir())
        self.assertIn("Фото: 2", report.summary_text())

    def test_does_not_upscale_by_default(self) -> None:
        make_image(self.source / "small.jpg", (100, 50))
        report = process_folder(self.source, self.dest, side="width", target=800)

        self.assertEqual(image_size(self.dest / "small.jpg"), (100, 50))
        skipped = [r for r in report.results if r.rel_path.name == "small.jpg"]
        self.assertEqual(skipped[0].status, "skipped")
        self.assertIn("не увеличиваем", skipped[0].message)

    def test_upscale_when_allowed(self) -> None:
        make_image(self.source / "small.jpg", (100, 50))
        process_folder(
            self.source,
            self.dest,
            side="width",
            target=800,
            allow_upscale=True,
        )
        self.assertEqual(image_size(self.dest / "small.jpg"), (800, 400))

    def test_progress_events(self) -> None:
        events = []
        report = process_folder(
            self.source,
            self.dest,
            side="width",
            target=200,
            progress=events.append,
        )
        self.assertEqual(report.total_images, 2)
        self.assertEqual(events[0].done, 0)
        self.assertEqual(events[0].total, 2)
        self.assertEqual(events[-1].done, 2)
        self.assertEqual(events[-1].total, 2)
        self.assertAlmostEqual(events[-1].percent, 100.0)

    def test_cancel_stops_processing(self) -> None:
        calls = {"n": 0}

        def should_cancel() -> bool:
            calls["n"] += 1
            return calls["n"] > 1

        report = process_folder(
            self.source,
            self.dest,
            side="width",
            target=200,
            should_cancel=should_cancel,
        )
        self.assertTrue(report.cancelled)
        self.assertLess(report.resized + report.skipped, 2)

    def test_destination_inside_source_is_rejected(self) -> None:
        with self.assertRaises(ResizeError):
            process_folder(
                self.source,
                self.source / "out",
                side="width",
                target=200,
            )

    def test_same_folder_is_rejected(self) -> None:
        with self.assertRaises(ResizeError):
            process_folder(self.source, self.source, side="width", target=200)

    def test_existing_destination_requires_overwrite(self) -> None:
        self.dest.mkdir()
        (self.dest / "old.txt").write_text("old", encoding="utf-8")
        with self.assertRaises(ResizeError):
            process_folder(self.source, self.dest, side="width", target=200)

        report = process_folder(
            self.source, self.dest, side="width", target=200, overwrite=True
        )
        self.assertEqual(report.resized, 2)

    def test_corrupt_image_does_not_stop_batch(self) -> None:
        (self.source / "broken.jpg").write_bytes(b"not an image")
        report = process_folder(self.source, self.dest, side="width", target=200)
        self.assertEqual(report.resized, 2)
        self.assertEqual(report.errors, 1)
        broken = [r for r in report.results if r.rel_path.name == "broken.jpg"]
        self.assertEqual(broken[0].status, "error")

    def test_skip_other_files(self) -> None:
        process_folder(
            self.source,
            self.dest,
            side="width",
            target=200,
            copy_other_files=False,
        )
        self.assertFalse((self.dest / "sub" / "readme.txt").exists())
        self.assertTrue((self.dest / "a.jpg").exists())

    def test_transparency_flattened_for_jpeg(self) -> None:
        rgba = Image.new("RGBA", (200, 200), (255, 0, 0, 128))
        try:
            rgba.save(self.source / "alpha.png")
        finally:
            rgba.close()
        process_folder(self.source, self.dest, side="width", target=100)
        with Image.open(self.dest / "alpha.png") as image:
            self.assertEqual(image.size, (100, 100))

    def test_exif_orientation_is_applied(self) -> None:
        image = Image.new("RGB", (400, 200), (10, 20, 30))
        exif = Image.Exif()
        exif[0x0112] = 6  # поворот на 90 градусов
        try:
            image.save(self.source / "rotated.jpg", exif=exif, quality=95)
        finally:
            image.close()

        process_folder(self.source, self.dest, side="width", target=100)

        with Image.open(self.dest / "rotated.jpg") as result:
            # 400×200 с поворотом превращается в 200×400, затем ширина 100 → 100×200
            self.assertEqual(result.size, (100, 200))
            self.assertEqual(result.getexif().get(0x0112, 1), 1)

    def test_quality_reduces_jpeg_size(self) -> None:
        big = Image.effect_noise((1200, 900), 60).convert("RGB")
        try:
            big.save(self.source / "noise.jpg", quality=98)
        finally:
            big.close()
        process_folder(self.source, self.dest, side="width", target=600, jpeg_quality=60)
        self.assertLess(
            (self.dest / "noise.jpg").stat().st_size,
            (self.source / "noise.jpg").stat().st_size,
        )

    def test_summary_counts(self) -> None:
        report = process_folder(self.source, self.dest, side="width", target=200)
        self.assertIsInstance(report, BatchReport)
        self.assertEqual(report.skipped, 0)
        self.assertGreater(report.bytes_before, 0)
        lines = report.summary_lines()
        self.assertTrue(any("Фото:" in line for line in lines))


class ScanFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.source = self.root / "scan"
        make_image(self.source / "one.jpg", (400, 300))
        make_image(self.source / "nested" / "two.png", (100, 200))

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_counts_and_samples(self) -> None:
        scan = scan_folder(self.source)
        self.assertEqual(scan.total_images, 2)
        self.assertEqual(len(scan.samples), 2)
        self.assertEqual(scan.samples[0].size, (400, 300))


if __name__ == "__main__":
    unittest.main()
