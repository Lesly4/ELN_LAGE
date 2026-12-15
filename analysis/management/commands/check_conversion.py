"""Check an analysis run: re-read the .nd2 inputs and compare every TIFF pixel by pixel.

    python manage.py check_conversion 3        # run #3
    python manage.py check_conversion --all    # every finished ND2 -> TIFF run

For each output it checks: same pixel values, same pixel type (bit depth),
same dimensions, pixel size in µm, and that the file on disk still has the
SHA-256 recorded at conversion time.
"""

import hashlib

import numpy as np
import tifffile
from django.core.management.base import BaseCommand, CommandError

from analysis import converters
from analysis.models import AnalysisRun


def sha256_of(field_file):
    digest = hashlib.sha256()
    with field_file.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_pixels(image, output):
    """What the TIFF of `output` should contain, computed again from the .nd2 data."""
    array, axes = image.array, image.axes
    if "P" in axes:
        array = np.take(array, output.position - 1, axis=axes.index("P"))
        axes = axes.replace("P", "")
    array, axes = converters._to_imagej_order(array, axes)
    if output.kind == "channel" and "C" in axes:
        index = image.channel_names.index(output.channel) if output.channel in image.channel_names \
            else int(output.channel.lstrip("C")) - 1
        array = np.take(array, index, axis=axes.index("C"))
        axes = axes.replace("C", "")
    return array, axes


def check_run(run):
    """Return a list of (file name, problem) pairs; empty means everything matches."""
    problems = []
    images = {}
    for output in run.outputs.select_related("file", "source"):
        name = output.file.original_name
        if output.source is None:
            problems.append((name, "the source .nd2 file no longer exists"))
            continue
        if output.source_id not in images:
            images[output.source_id] = converters.read_nd2(output.source.file.path)
        image = images[output.source_id]
        if sha256_of(output.file.file) != output.file.sha256:
            problems.append((name, "file changed on disk since conversion (checksum differs)"))
        expected, axes = expected_pixels(image, output)
        with tifffile.TiffFile(output.file.file.path) as tif:
            actual = tif.asarray()
            imagej = tif.imagej_metadata or {}
            resolution = tif.pages[0].tags.get("XResolution")
        if actual.dtype != expected.dtype:
            problems.append((name, f"pixel type {actual.dtype}, expected {expected.dtype}"))
        if actual.shape != expected.shape:
            problems.append((name, f"shape {actual.shape}, expected {expected.shape} ({axes})"))
        elif not np.array_equal(actual, expected):
            problems.append((name, "pixel values differ from the .nd2"))
        x = image.pixel_size_um[0]
        if x and resolution and actual.dtype in converters.IMAGEJ_DTYPES:
            num, den = resolution.value
            if abs(den / num - x) > 1e-4 * x or imagej.get("unit") != "um":
                problems.append((name, f"pixel size {den / num:.5f} µm, expected {x:.5f} µm"))
    return problems


class Command(BaseCommand):
    help = "Re-read the .nd2 inputs of a conversion run and compare every TIFF pixel by pixel."

    def add_arguments(self, parser):
        parser.add_argument("run_ids", nargs="*", type=int)
        parser.add_argument("--all", action="store_true", help="Check every finished ND2 -> TIFF run.")

    def handle(self, *args, **options):
        runs = AnalysisRun.objects.filter(workflow=AnalysisRun.Workflow.ND2_TO_TIFF, status=AnalysisRun.Status.SUCCESS)
        if not options["all"]:
            if not options["run_ids"]:
                raise CommandError("Give a run number (e.g. check_conversion 3) or --all.")
            runs = runs.filter(pk__in=options["run_ids"])
        if not runs.exists():
            raise CommandError("No finished .nd2 -> TIFF run found with that number.")
        failed = 0
        for run in runs.order_by("pk"):
            problems = check_run(run)
            count = run.outputs.count()
            if problems:
                failed += 1
                self.stdout.write(self.style.ERROR(f"Run #{run.pk}: {len(problems)} problem(s) in {count} files"))
                for name, problem in problems:
                    self.stdout.write(f"  {name}: {problem}")
            else:
                self.stdout.write(self.style.SUCCESS(
                    f"Run #{run.pk}: OK, {count} TIFF files identical to the .nd2 data "
                    "(pixel values, bit depth, dimensions, pixel size, checksum)"))
        if failed:
            raise CommandError(f"{failed} run(s) with problems.")
