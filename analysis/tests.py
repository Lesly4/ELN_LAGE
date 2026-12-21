"""Tests of the analysis app: the converter itself, then the web workflow.

No real .nd2 file is needed: read_nd2() is replaced by a fake that returns
synthetic pixels, so the tests check OUR code (axes, bit depth, files,
provenance). Reading real .nd2 files is the job of the `nd2` library.
"""

import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np
import tifffile
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from experiments.models import Attachment, Entry, Experiment
from projects.models import ProjectMembership
from projects.testing import default_project

from . import converters
from .models import AnalysisRun, SubstrateMark

User = get_user_model()


def fake_image(axes="ZCYX", shape=(3, 2, 8, 10), dtype="uint16", channels=("DAPI", "WGA 488")):
    array = (np.arange(int(np.prod(shape))) % 4000).astype(dtype).reshape(shape)
    return converters.ImageData(array, axes, list(channels), (0.21, 0.21, 0.5), {"sizes": dict(zip(axes, shape)), "dtype": dtype})


class ConverterTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_multipage_and_per_channel_keep_values_and_bit_depth(self):
        image = fake_image()
        outputs = converters.nd2_to_tiff(image, self.tmp, "cells")
        self.assertEqual([o.path.name for o in outputs], ["cells.tif", "cells_C1-DAPI.tif", "cells_C2-WGA_488.tif"])
        both = tifffile.imread(outputs[0].path)
        self.assertEqual(both.dtype, np.uint16)
        self.assertTrue(np.array_equal(both, image.array))           # no rescaling
        dapi = tifffile.imread(outputs[1].path)
        self.assertTrue(np.array_equal(dapi, image.array[:, 0]))     # channel 1 only

    def test_imagej_calibration_is_written(self):
        out = converters.nd2_to_tiff(fake_image(), self.tmp, "cells", per_channel=False)[0]
        with tifffile.TiffFile(out.path) as tif:
            self.assertEqual(tif.series[0].axes, "ZCYX")
            self.assertEqual(tif.imagej_metadata["spacing"], 0.5)
            self.assertEqual(tif.imagej_metadata["unit"], "um")
            num, den = tif.pages[0].tags["XResolution"].value
            self.assertAlmostEqual(den / num, 0.21, places=4)

    def test_axes_are_reordered_for_imagej(self):
        image = fake_image(axes="CZYX", shape=(2, 3, 8, 10))
        out = converters.nd2_to_tiff(image, self.tmp, "cells", per_channel=False)[0]
        self.assertEqual(out.axes, "ZCYX")
        self.assertTrue(np.array_equal(tifffile.imread(out.path), image.array.transpose(1, 0, 2, 3)))

    def test_multi_point_gives_files_per_position(self):
        image = fake_image(axes="PCYX", shape=(2, 2, 8, 10))
        names = [o.path.name for o in converters.nd2_to_tiff(image, self.tmp, "plate")]
        self.assertEqual(names, ["plate_P01.tif", "plate_P01_C1-DAPI.tif", "plate_P01_C2-WGA_488.tif",
                                 "plate_P02.tif", "plate_P02_C1-DAPI.tif", "plate_P02_C2-WGA_488.tif"])

    def test_single_channel_image(self):
        image = fake_image(axes="YX", shape=(8, 10), dtype="uint8", channels=())
        outputs = converters.nd2_to_tiff(image, self.tmp, "bf")
        self.assertEqual([o.path.name for o in outputs], ["bf.tif", "bf_C1.tif"])
        self.assertEqual(tifffile.imread(outputs[1].path).dtype, np.uint8)

    def test_unknown_axis_is_a_clear_error(self):
        image = fake_image(axes="QYX", shape=(2, 8, 10))
        with self.assertRaisesMessage(converters.ConversionError, "Unsupported dimension"):
            converters.nd2_to_tiff(image, self.tmp, "x")

    def test_not_an_nd2_file(self):
        bogus = self.tmp / "fake.nd2"
        bogus.write_bytes(b"this is not a microscope file")
        with self.assertRaises(converters.ConversionError):
            converters.read_nd2(bogus)


class Nd2WorkflowTests(TestCase):
    def setUp(self):
        # A fresh media folder per test, so files on disk can be checked exactly.
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        media_override = override_settings(MEDIA_ROOT=self.media)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.user = User.objects.create_user("ana", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="TNT", responsible=self.user, created_by=self.user)
        self.url = reverse("analysis:nd2_to_tiff", args=[self.experiment.pk])

    def post(self, **extra):
        data = {"new_files": SimpleUploadedFile("HuH7 ctrl.nd2", b"fake nd2 bytes"), "multipage": "on",
                "per_channel": "on", "prior_steps": "Denoise.ai in NIS-Elements", "add_entry": "on"}
        data.update(extra)
        return self.client.post(self.url, data)

    @mock.patch("analysis.converters.read_nd2", side_effect=lambda path: fake_image())
    def test_conversion_records_everything(self, _):
        response = self.post()
        run = AnalysisRun.objects.get()
        first = run.outputs.first()
        # Back to the Analysis tab, in the image viewer, on the first TIFF.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, f"{self.experiment.get_absolute_url()}?tool=viewer&view={first.file_id}#analysis")
        self.assertEqual(run.status, "success")
        self.assertEqual(run.outputs.count(), 3)
        raw = Attachment.objects.get(category="raw_data")
        self.assertEqual(list(run.inputs.all()), [raw])
        self.assertEqual(run.input_info[str(raw.pk)]["channels"], ["DAPI", "WGA 488"])
        self.assertIn("tifffile", run.software)
        self.assertEqual(run.prior_steps, "Denoise.ai in NIS-Elements")
        # Outputs are normal files of the experiment, linked to their source and to the entry.
        tiffs = Attachment.objects.filter(category="processed")
        self.assertEqual(sorted(t.original_name for t in tiffs), ["HuH7_ctrl.tif", "HuH7_ctrl_C1-DAPI.tif", "HuH7_ctrl_C2-WGA_488.tif"])
        self.assertTrue(all(len(t.sha256) == 64 for t in tiffs))
        self.assertTrue(all(o.source == raw for o in run.outputs.all()))
        entry = Entry.objects.get()
        self.assertEqual(run.entry, entry)
        self.assertEqual(entry.entry_type, "protocol")
        self.assertIn("Denoise.ai", entry.content)
        self.assertEqual(set(tiffs.values_list("entry", flat=True)), {entry.pk})
        # Everything is on the experiment page: form, viewer, run with its outputs and details.
        page = self.client.get(response.url)
        self.assertContains(page, "Conversion finished: 3 TIFF files created")
        # No history card: the run's record is in the (i) panel of each TIFF it produced.
        self.assertContains(page, f'data-provenance="{first.file_id}"')
        self.assertContains(page, f"Made by conversion #{run.pk}")
        self.assertContains(page, "tv-info-btn")
        self.assertNotContains(page, 'data-open-tool="history"')
        self.assertContains(page, f'data-view-file="{run.outputs.last().file_id}"')  # sibling in the (i) panel
        self.assertContains(page, f'data-initial="{first.file_id}"')
        self.assertContains(page, "data-tiff-viewer")
        self.assertContains(page, "Denoise.ai")
        self.assertContains(page, 'data-initial-tool="viewer"')
        for tool in ("convert", "viewer"):  # the cards of the toolbox and their panels
            self.assertContains(page, f'data-open-tool="{tool}"')
            self.assertContains(page, f'data-tool-panel="{tool}"')
        self.assertNotContains(page, "run-log")
        self.assertRedirects(self.client.get(reverse("analysis:run_detail", args=[self.experiment.pk, run.pk])),
                             run.get_absolute_url(), fetch_redirect_response=False)
        data = json.loads(self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"])).content)
        exported = data["analysis_runs"][0]
        self.assertEqual(len(exported["outputs"]), 3)
        self.assertEqual(exported["outputs"][0]["derived_from_sha256"], raw.sha256)

    @mock.patch("analysis.converters.read_nd2", side_effect=lambda path: fake_image())
    def test_existing_file_and_no_entry(self, _):
        self.post(add_entry="", per_channel="")
        raw = Attachment.objects.get(category="raw_data")
        response = self.client.post(self.url, {"inputs": [raw.pk], "multipage": "on"})
        self.assertEqual(response.status_code, 302)
        run = AnalysisRun.objects.order_by("pk").last()
        self.assertEqual(run.outputs.count(), 1)
        self.assertIsNone(run.entry)
        self.assertFalse(Entry.objects.exists())

    def test_failed_conversion_keeps_input_and_no_partial_output(self):
        response = self.post()  # real reader: the bytes are not an .nd2 file
        run = AnalysisRun.objects.get()
        self.assertEqual(run.status, "failed")
        self.assertIn("FAILED", run.log)
        self.assertEqual(run.outputs.count(), 0)
        self.assertTrue(Attachment.objects.filter(category="raw_data").exists())
        self.assertFalse(Attachment.objects.filter(category="processed").exists())
        self.assertFalse(Entry.objects.exists())
        page = self.client.get(response.url)
        self.assertContains(page, "The conversion failed; no TIFF was kept. Reason:")
        self.assertContains(page, "not a Nikon .nd2 file")

    @mock.patch("analysis.converters.read_nd2")
    def test_error_in_second_file_removes_tiffs_of_first(self, reader):
        reader.side_effect = [fake_image(), converters.ConversionError("broken")]
        self.client.post(self.url, {"new_files": [SimpleUploadedFile("a.nd2", b"1"), SimpleUploadedFile("b.nd2", b"2")],
                                    "multipage": "on"})
        run = AnalysisRun.objects.get()
        self.assertEqual(run.status, "failed")
        self.assertFalse(Attachment.objects.filter(category="processed").exists())
        out_dir = Path(self.media) / "attachments" / self.experiment.safe_identifier
        self.assertEqual(sorted(p.name.split("_", 1)[1] for p in out_dir.iterdir()), ["a.nd2", "b.nd2"])

    def test_form_validation(self):
        response = self.client.post(self.url, {"new_files": SimpleUploadedFile("notes.txt", b"x"), "multipage": "on"}, follow=True)
        self.assertContains(response, "Only .nd2 files can be converted")
        response = self.client.post(self.url, {"new_files": SimpleUploadedFile("a.nd2", b"x")}, follow=True)
        self.assertContains(response, "Choose at least one kind of TIFF output")
        response = self.client.post(self.url, {"multipage": "on"}, follow=True)
        self.assertContains(response, "Choose at least one .nd2 file")
        self.assertFalse(AnalysisRun.objects.exists())

    def test_files_tab_offers_conversion_and_viewer(self):
        attachment = Attachment(experiment=self.experiment, uploaded_by=self.user, category="raw_data")
        attachment.fill_metadata(SimpleUploadedFile("z.nd2", b"x"))
        attachment.file.save("z.nd2", SimpleUploadedFile("z.nd2", b"x"), save=False)
        attachment.save()
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, f"{self.url}?file={attachment.pk}")
        # The old form address now opens the form inside the tab, with the file ticked.
        response = self.client.get(f"{self.url}?file={attachment.pk}", follow=True)
        self.assertContains(response, f'value="{attachment.pk}"')
        self.assertContains(response, "checked")
        self.assertContains(response, 'data-initial-tool="convert"')

    @mock.patch("analysis.converters.read_nd2", side_effect=lambda path: fake_image())
    def test_permissions(self, _):
        self.post()
        run = AnalysisRun.objects.get()
        viewer = User.objects.create_user("vic", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=viewer, role="viewer")
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"multipage": "on"}).status_code, 403)
        page = self.client.get(run.get_absolute_url())
        self.assertNotContains(page, self.url)  # no conversion form for viewers
        self.assertContains(page, "data-tiff-viewer")  # but they can look at the images
        tiff = run.outputs.first().file
        self.assertEqual(self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, tiff.pk])).status_code, 200)
        stranger = User.objects.create_user("sam", password="pw-test-123")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(run.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("analysis:tiff_plane", args=[self.experiment.pk, tiff.pk])).status_code, 404)


class CheckConversionCommandTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        media_override = override_settings(MEDIA_ROOT=self.media)
        media_override.enable()
        self.addCleanup(media_override.disable)
        user = User.objects.create_user("cc")
        self.experiment = Experiment.objects.create(project=default_project(), title="C", responsible=user, created_by=user)
        source = Attachment(experiment=self.experiment, uploaded_by=user, category="raw_data")
        upload = SimpleUploadedFile("p.nd2", b"x")
        source.fill_metadata(upload)
        source.file.save("p.nd2", upload, save=False)
        source.save()
        self.image = fake_image(axes="PZCYX", shape=(2, 3, 2, 8, 10))
        from .services import run_nd2_to_tiff
        with mock.patch("analysis.converters.read_nd2", return_value=self.image):
            self.run_obj = run_nd2_to_tiff(self.experiment, user, [source], True, True, add_entry=False)

    def call(self):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        with mock.patch("analysis.converters.read_nd2", return_value=self.image):
            call_command("check_conversion", str(self.run_obj.pk), stdout=out)
        return out.getvalue()

    def test_identical_files_pass(self):
        self.assertEqual(self.run_obj.outputs.count(), 6)
        self.assertIn("OK, 6 TIFF files identical", self.call())

    def test_changed_pixels_are_reported(self):
        from django.core.management.base import CommandError
        output = self.run_obj.outputs.get(kind="channel", channel="WGA 488", position=2)
        path = output.file.file.path
        data = tifffile.imread(path)
        data[0, 0, 0] += 1
        tifffile.imwrite(path, data, imagej=True, metadata={"axes": "ZYX"})
        with self.assertRaises(CommandError):
            self.call()


class TiffTestBase(TestCase):
    """A user, an experiment and a converted test stack, in a private MEDIA dir."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        media_override = override_settings(MEDIA_ROOT=self.media)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.user = User.objects.create_user("vera", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="V", responsible=self.user, created_by=self.user)
        self.image = fake_image(axes="ZCYX", shape=(4, 2, 30, 40))
        self.paths = converters.nd2_to_tiff(self.image, self.tmp, "stack")

    def attach(self, path):
        a = Attachment(experiment=self.experiment, uploaded_by=self.user, category="processed")
        with open(path, "rb") as handle:
            from django.core.files import File
            f = File(handle, name=Path(path).name)
            a.fill_metadata(f)
            a.file.save(Path(path).name, f, save=False)
        a.save()
        return a


class TiffViewerTests(TiffTestBase):
    """The viewer engine (analysis/tiffview.py) and its two URLs."""

    def test_describe_hyperstack(self):
        from . import tiffview
        info = tiffview.describe(self.paths[0].path)
        self.assertEqual((info["z"], info["c"], info["t"], info["width"], info["height"]), (4, 2, 1, 40, 30))
        self.assertEqual(info["channels"], ["DAPI", "WGA 488"])
        self.assertAlmostEqual(info["pixel_size_um"], 0.21, places=4)
        self.assertEqual(tiffview.describe(self.paths[2].path)["channels"], ["WGA 488"])

    def test_read_plane_and_projection(self):
        from . import tiffview
        path = self.paths[0].path
        self.assertTrue(np.array_equal(tiffview.read_plane(path, z=2, c=1), self.image.array[2, 1]))
        self.assertTrue(np.array_equal(tiffview.read_plane(path, c=0, project=True), self.image.array[:, 0].max(axis=0)))
        self.assertTrue(np.array_equal(tiffview.read_plane(path, z=99, c=9), self.image.array[3, 1]))  # clamped

    def test_generic_and_rgb_tiffs(self):
        from . import tiffview
        stack = np.arange(3 * 20 * 25, dtype="uint16").reshape(3, 20, 25)
        tifffile.imwrite(self.tmp / "plain.tif", stack)
        info = tiffview.describe(self.tmp / "plain.tif")
        self.assertEqual((info["z"], info["c"]), (3, 1))
        self.assertTrue(np.array_equal(tiffview.read_plane(self.tmp / "plain.tif", z=1), stack[1]))
        rgb = np.zeros((20, 25, 3), "uint8")
        tifffile.imwrite(self.tmp / "rgb.tif", rgb, photometric="rgb")
        self.assertTrue(tiffview.describe(self.tmp / "rgb.tif")["rgb"])
        png, _ = tiffview.render_png(self.tmp / "rgb.tif")
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_info_and_plane_urls(self):
        from PIL import Image as PILImage
        a = self.attach(self.paths[0].path)
        info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, a.pk])).json()
        self.assertEqual(info["c"], 2)
        self.assertEqual(info["name"], "stack.tif")
        for query in ["", "?c=1&z=2", "?mip=1&c=all", "?lo=5&hi=95&size=20", "?c=bad&z=x"]:
            response = self.client.get(info["plane"] + query)
            self.assertEqual(response["Content-Type"], "image/png", query)
            image = PILImage.open(__import__("io").BytesIO(response.content))
            self.assertEqual(image.mode, "RGB" if "c=1" not in query else "L", query)
        small = PILImage.open(__import__("io").BytesIO(self.client.get(info["plane"] + "?size=20").content))
        self.assertEqual(max(small.size), 20)

    def test_only_images_and_page_link(self):
        a = self.attach(self.paths[1].path)
        other = Attachment(experiment=self.experiment, uploaded_by=self.user, category="raw_data")
        other.fill_metadata(SimpleUploadedFile("x.nd2", b"x"))
        other.file.save("x.nd2", SimpleUploadedFile("x.nd2", b"x"), save=False)
        other.save()
        self.assertEqual(self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, other.pk])).status_code, 404)
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, f'?view={a.pk}#analysis')  # eye icon in the Files tab
        self.assertContains(page, "stack_C1-DAPI.tif</option>")


class ViewerUploadTests(TiffTestBase):
    """Uploading TIFFs straight into the viewer (no conversion)."""

    def url(self):
        return reverse("analysis:view_upload", args=[self.experiment.pk])

    def upload(self, *files):
        return self.client.post(self.url(), {"files": list(files), "category": "image", "description": ""})

    def test_upload_tiff_opens_viewer(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        data = Path(self.paths[0].path).read_bytes()
        response = self.upload(SimpleUploadedFile("cells.tif", data, content_type="image/tiff"))
        a = Attachment.objects.get(original_name="cells.tif")
        self.assertEqual(a.category, "image")
        self.assertRedirects(response, f"{self.experiment.get_absolute_url()}?tool=viewer&view={a.pk}#analysis",
                             fetch_redirect_response=False)
        info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, a.pk])).json()
        self.assertEqual(info["z"], 4)
        page = self.client.get(f"{self.experiment.get_absolute_url()}?view={a.pk}&info=1")
        self.assertContains(page, "Not produced in the ELN")  # its (i) panel
        self.assertContains(page, 'data-show-info="1"')

    def test_wrong_extension_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.upload(SimpleUploadedFile("notes.docx", b"x"))
        self.assertFalse(Attachment.objects.exists())

    def test_unreadable_tiff_removed(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        good = SimpleUploadedFile("good.tif", Path(self.paths[0].path).read_bytes())
        bad = SimpleUploadedFile("broken.tif", b"not a tiff at all")
        response = self.upload(good, bad)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Attachment.objects.exists())  # all-or-nothing
        leftover = [p for p in Path(self.media).rglob("*.tif")]
        self.assertEqual(leftover, [])

    def test_viewer_cannot_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from projects.models import ProjectMembership
        other = User.objects.create_user("viewer1", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=other, role="viewer")
        self.client.force_login(other)
        response = self.upload(SimpleUploadedFile("cells.tif", Path(self.paths[0].path).read_bytes()))
        self.assertEqual(response.status_code, 403)


class PictureAndOtherExperimentTests(TiffTestBase):
    """PNG/JPEG in the viewer, and images of the user's other experiments."""

    def picture(self, name, mode="RGB"):
        import io
        from PIL import Image as PILImage
        im = PILImage.new(mode, (60, 40), (200, 30, 90) if mode == "RGB" else 120)
        buf = io.BytesIO()
        im.save(buf, "JPEG" if name.endswith(".jpg") else "PNG")
        path = self.tmp / name
        path.write_bytes(buf.getvalue())
        return self.attach(path)

    def test_png_and_jpeg_are_shown_with_their_colours(self):
        import io
        from PIL import Image as PILImage
        for name in ("photo.png", "photo.jpg"):
            a = self.picture(name)
            info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, a.pk])).json()
            self.assertEqual((info["width"], info["height"], info["z"], info["rgb"]), (60, 40, 1, True))
            self.assertEqual(info["default_contrast"], [0, 100])
            png = self.client.get(info["plane"] + "?lo=0&hi=100")
            self.assertEqual(png.status_code, 200)
            r, g, b = PILImage.open(io.BytesIO(png.content)).convert("RGB").getpixel((5, 5))
            # A uniform picture: the colour must stay (JPEG may move values a little).
            self.assertTrue(r > g and r > b, (name, r, g, b))
            # Without contrast parameters (thumbnails of the picker) the picture is shown as it is too.
            plain = PILImage.open(io.BytesIO(self.client.get(info["plane"]).content)).convert("RGB").getpixel((5, 5))
            self.assertTrue(all(abs(x - y) < 12 for x, y in zip(plain, (200, 30, 90))), (name, plain))
        grey = self.picture("grey.png", mode="L")
        info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, grey.pk])).json()
        self.assertFalse(info["rgb"])
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, "photo.png</option>")
        self.assertContains(page, f'?view={grey.pk}#analysis')
        self.assertContains(page, 'id="tv-pick-modal"')  # "Choose from Files" picker
        self.assertContains(page, f'data-view-file="{grey.pk}" data-bs-dismiss="modal"')

    def test_images_of_other_visible_experiments_only(self):
        from projects.models import Project, ProjectMembership
        mine = Experiment.objects.create(project=self.experiment.project, title="Other one", responsible=self.user, created_by=self.user)
        stranger = User.objects.create_user("zed", password="pw-test-123")
        closed_project = Project.objects.create(title="Closed", responsible=stranger, created_by=stranger)
        ProjectMembership.objects.create(project=closed_project, user=stranger, role="owner")
        hidden = Experiment.objects.create(project=closed_project, title="Hidden", responsible=stranger, created_by=stranger)
        a = self.attach(self.paths[0].path); a.experiment = mine; a.save()
        b = self.attach(self.paths[1].path); b.experiment = hidden; b.save()
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, f'label="{mine.identifier} · Other one"')
        self.assertContains(page, reverse("analysis:tiff_info", args=[mine.pk, a.pk]))
        self.assertContains(page, "From another experiment")
        self.assertNotContains(page, "Hidden")
        # Even with a guessed URL, the hidden experiment's image stays closed.
        self.assertEqual(self.client.get(reverse("analysis:tiff_info", args=[hidden.pk, b.pk])).status_code, 404)


class SnapshotTests(TiffTestBase):
    """'Add to notebook': the current view becomes a figure in a new entry."""

    def post(self, source, **extra):
        data = {"file": source.pk, "z": "2", "t": "0", "c": "all", "mip": "", "lo": "0.1", "hi": "99.9",
                "caption": "TNT between two cells", "entry_type": "observation"}
        data.update(extra)
        return self.client.post(reverse("analysis:snapshot", args=[self.experiment.pk]), data)

    def test_view_becomes_entry_with_figure(self):
        import io
        from PIL import Image as PILImage
        source = self.attach(self.paths[0].path)
        response = self.post(source)
        entry = Entry.objects.get()
        self.assertRedirects(response, f"{self.experiment.get_absolute_url()}#entry-{entry.pk}", fetch_redirect_response=False)
        figure = Attachment.objects.get(entry=entry)
        self.assertEqual(figure.category, "image")
        self.assertEqual(figure.original_name, "stack_z3_overlay_figure.png")
        self.assertEqual(entry.entry_type, "observation")
        # The image, the caption, what the view shows, and a link back to the source survive the sanitizer.
        self.assertIn(f'src="/{self.experiment.pk}/files/{figure.pk}/?inline=1"', entry.content)
        self.assertIn("TNT between two cells", entry.content)
        self.assertIn("Slice 3 of 4", entry.content)
        self.assertIn("Channels overlaid: DAPI (green), WGA 488 (magenta)", entry.content)
        self.assertIn(f'href="/{self.experiment.pk}/?view={source.pk}&amp;info=1#analysis"', entry.content)
        self.assertIn("Scale bar:", entry.content)
        with figure.file.open("rb") as handle:
            image = PILImage.open(io.BytesIO(handle.read())).convert("RGB")
        self.assertEqual(image.size[0], 40)  # small test image: not enlarged
        y = image.size[1] - 8 - 1  # bottom margin of the bar
        self.assertTrue(any(image.getpixel((x, y)) == (255, 255, 255) for x in range(40)))  # burned-in bar

    def test_projection_and_single_channel(self):
        source = self.attach(self.paths[0].path)
        self.post(source, mip="1", c="1", caption="")
        entry = Entry.objects.get()
        self.assertIn("Maximum intensity projection over 4 slices", entry.content)
        self.assertIn("Channel: WGA 488", entry.content)
        self.assertEqual(Attachment.objects.get(entry=entry).original_name, "stack_MIP_WGA-488_figure.png")

    def test_source_in_hidden_experiment_is_refused(self):
        from projects.models import Project, ProjectMembership
        stranger = User.objects.create_user("zed", password="pw-test-123")
        closed = Project.objects.create(title="Closed", responsible=stranger, created_by=stranger)
        ProjectMembership.objects.create(project=closed, user=stranger, role="owner")
        hidden = Experiment.objects.create(project=closed, title="Hidden", responsible=stranger, created_by=stranger)
        source = self.attach(self.paths[0].path); source.experiment = hidden; source.save()
        self.assertEqual(self.post(source).status_code, 404)
        self.assertFalse(Entry.objects.exists())

    def test_viewer_role_cannot_add(self):
        from projects.models import ProjectMembership
        source = self.attach(self.paths[0].path)
        reader = User.objects.create_user("reader", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=reader, role="viewer")
        self.client.force_login(reader)
        self.assertEqual(self.post(source).status_code, 403)


class SubstrateTests(TiffTestBase):
    """Step 2 of the TNT workflow: side views and the substrate slice per z-stack."""

    def test_side_views(self):
        import io
        from PIL import Image as PILImage
        stack = self.attach(self.paths[0].path)  # 4 slices, 30 x 40 px, 0.21 µm/px, z-step 0.5 µm
        url = reverse("analysis:tiff_side", args=[self.experiment.pk, stack.pk])
        xz = self.client.get(url, {"axis": "xz", "pos": 5, "c": 1})
        self.assertEqual(xz.status_code, 200)
        image = PILImage.open(io.BytesIO(xz.content))
        self.assertEqual(image.size[0], 40)  # X across
        self.assertAlmostEqual(float(xz["X-Z-Scale"]), 0.5 / 0.21, places=2)
        self.assertEqual(image.size[1], round(4 * 0.5 / 0.21))  # Z down, in true proportion
        yz = PILImage.open(io.BytesIO(self.client.get(url, {"axis": "yz", "pos": 5}).content))
        self.assertEqual(yz.size[1], 30)  # Y down, Z across
        from . import tiffview
        profile, _ = tiffview._z_profile(stack.file.path, "xz", 5, c=1)
        self.assertTrue(np.array_equal(profile, self.image.array[:, 1, 5, :]))  # real pixel values
        means = self.client.get(reverse("analysis:tiff_zprofile", args=[self.experiment.pk, stack.pk]), {"c": 1}).json()["mean"]
        self.assertEqual(len(means), 4)
        self.assertAlmostEqual(means[2], float(self.image.array[2, 1].mean()), places=3)

    def test_mark_save_change_delete_and_notebook(self):
        stack = self.attach(self.paths[0].path)
        save = reverse("analysis:substrate_save", args=[self.experiment.pk])
        data = self.client.post(save, {"file": stack.pk, "start": 3, "c": 1, "notes": "ctrl 7h"}).json()
        self.assertEqual((data["ratio"], data["removed"], data["kept"], data["channel"]), ("3/4", "3–4", "1–2", "WGA 488"))
        data = self.client.post(save, {"file": stack.pk, "start": 4, "c": 1}).json()  # changed: still one mark
        self.assertFalse(data["created"])
        self.assertEqual(SubstrateMark.objects.get().ratio, "4/4")
        self.assertEqual(self.client.post(save, {"file": stack.pk, "start": 9}).status_code, 400)  # beyond the stack
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, 'data-open-tool="substrate"')
        self.assertContains(page, "1 image marked")
        self.assertContains(page, "marked 4/4")  # badge in the "Choose" picker
        mark = SubstrateMark.objects.get()
        state = self.client.post(reverse("analysis:substrate_delete", args=[self.experiment.pk, mark.pk])).json()["state"]
        self.assertIsNone(state["mark"])
        self.assertFalse(SubstrateMark.objects.exists())

    def test_viewer_role_cannot_mark(self):
        from projects.models import ProjectMembership
        stack = self.attach(self.paths[0].path)
        reader = User.objects.create_user("reader", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=reader, role="viewer")
        self.client.force_login(reader)
        response = self.client.post(reverse("analysis:substrate_save", args=[self.experiment.pk]), {"file": stack.pk, "start": 2})
        self.assertEqual(response.status_code, 403)


class OrthogonalViewerTests(TiffTestBase):
    """Orthogonal views (XY + XZ + YZ) and the image details panel of the viewer."""

    def test_info_links_side_view_value_and_origin(self):
        stack = self.attach(self.paths[0].path)
        info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, stack.pk])).json()
        self.assertEqual(info["side"], reverse("analysis:tiff_side", args=[self.experiment.pk, stack.pk]))
        self.assertEqual(info["value"], reverse("analysis:tiff_value", args=[self.experiment.pk, stack.pk]))
        self.assertEqual(info["origin"]["kind"], "upload")  # not made by a conversion run here
        self.assertEqual(info["size"], stack.size)

    def test_pixel_values_under_the_cursor(self):
        stack = self.attach(self.paths[0].path)  # ZCYX (4, 2, 30, 40)
        url = reverse("analysis:tiff_value", args=[self.experiment.pk, stack.pk])
        data = self.client.get(url, {"x": 7, "y": 3, "z": 2}).json()
        self.assertEqual(data["values"], [int(self.image.array[2, c, 3, 7]) for c in range(2)])  # raw 16-bit values
        data = self.client.get(url, {"x": 7, "y": 3, "mip": "1"}).json()
        self.assertEqual(data["values"], [int(self.image.array[:, c, 3, 7].max()) for c in range(2)])
        clamped = self.client.get(url, {"x": 999, "y": -5, "z": 99}).json()
        self.assertEqual((clamped["x"], clamped["y"], clamped["z"]), (39, 0, 3))

    def test_side_view_overlay_of_all_channels(self):
        import io
        from PIL import Image as PILImage
        stack = self.attach(self.paths[0].path)
        url = reverse("analysis:tiff_side", args=[self.experiment.pk, stack.pk])
        overlay = PILImage.open(io.BytesIO(self.client.get(url, {"axis": "xz", "pos": 5, "c": "all"}).content))
        self.assertEqual(overlay.mode, "RGB")  # colour overlay, same colours as the top view
        single = PILImage.open(io.BytesIO(self.client.get(url, {"axis": "xz", "pos": 5, "c": 1}).content))
        self.assertEqual(single.mode, "L")
        self.assertEqual(overlay.size, single.size)

    def test_page_has_layout_switch_and_details_panel(self):
        self.attach(self.paths[0].path)
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, 'data-mode="ortho"')
        self.assertContains(page, 'class="tv-details"')
        self.assertContains(page, 'data-pane="xz"')
        self.assertNotContains(page, "tv-meta")


class ExactPixelSizeTests(TiffTestBase):
    """Lesly (2026-12-21): pixel size and z-step are shown exactly as in the original .nd2."""

    def test_converter_keeps_exact_nd2_values(self):
        from . import tiffview
        odd = (0.10359907150268555, 0.10359907150268555, 0.49999999999)
        image = fake_image(axes="ZCYX", shape=(3, 2, 10, 12))
        image.pixel_size_um = odd
        path = converters.nd2_to_tiff(image, self.tmp, "exact")[0].path
        info = tiffview.describe(path)
        self.assertEqual(info["pixel_size_um"], odd[0])  # equal, not almost equal
        self.assertEqual(info["z_step_um"], odd[2])
        self.assertEqual(info["pixel_size_source"], "nd2")

    def test_plain_tiff_uses_its_resolution_tag(self):
        from . import tiffview
        tifffile.imwrite(self.tmp / "plain.tif", np.zeros((2, 8, 8), "uint16"), imagej=True,
                         resolution=(1 / 0.25, 1 / 0.25), metadata={"axes": "ZYX", "unit": "um", "spacing": 1.0})
        info = tiffview.describe(self.tmp / "plain.tif")
        self.assertAlmostEqual(info["pixel_size_um"], 0.25)
        self.assertEqual(info["pixel_size_source"], "tiff")

    def test_files_converted_before_the_fix_use_the_run_record(self):
        from django.utils import timezone
        from .models import AnalysisOutput, AnalysisRun
        tifffile.imwrite(self.tmp / "old.tif", np.zeros((2, 8, 8), "uint16"), imagej=True,
                         resolution=(1 / 0.1036, 1 / 0.1036), metadata={"axes": "ZYX", "unit": "um", "spacing": 0.5})
        old = self.attach(self.tmp / "old.tif")
        nd2 = self.attach(self.tmp / "old.tif")  # stands for the original .nd2
        run = AnalysisRun.objects.create(
            experiment=self.experiment, workflow=AnalysisRun.Workflow.choices[0][0], status="success",
            started_by=self.user, started_at=timezone.now(),
            input_info={str(nd2.pk): {"pixel_size_um": [0.10359907150268555, 0.10359907150268555, 0.5000000001]}})
        AnalysisOutput.objects.create(run=run, file=old, source=nd2, kind="multipage")
        info = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, old.pk])).json()
        self.assertEqual(info["pixel_size_um"], 0.10359907150268555)
        self.assertEqual(info["z_step_um"], 0.5000000001)
        self.assertEqual(info["pixel_size_source"], "nd2")


class SubstrateFixture(TestCase):
    """A converted 5-slice image (WGA, DAPI, multipage) with the substrate marked at 4/5 on WGA."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        media_override = override_settings(MEDIA_ROOT=self.media)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.user = User.objects.create_user("tina", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="T", responsible=self.user, created_by=self.user)
        self.image = fake_image(axes="ZCYX", shape=(5, 2, 12, 16))
        self.image.pixel_size_um = (0.10359907150268555, 0.10359907150268555, 0.49999999999)
        with mock.patch("analysis.converters.read_nd2", return_value=self.image):
            self.client.post(reverse("analysis:nd2_to_tiff", args=[self.experiment.pk]), {
                "new_files": SimpleUploadedFile("ctrl.nd2", b"nd2"), "multipage": "on", "per_channel": "on"})
        self.wga = Attachment.objects.get(original_name="ctrl_C2-WGA_488.tif")
        self.dapi = Attachment.objects.get(original_name="ctrl_C1-DAPI.tif")
        self.multi = Attachment.objects.get(original_name="ctrl.tif")
        self.mark = SubstrateMark.objects.create(experiment=self.experiment, file=self.wga, substrate_start=4,
                                                 total_slices=5, channel="WGA 488", marked_by=self.user)
        self.url = reverse("analysis:substrate_remove", args=[self.experiment.pk])


class RemoveSubstrateTests(SubstrateFixture):
    """Step 3 of the TNT workflow: keep slices 1..start-1 in new TIFFs (Fiji: Delete Slice + Save As)."""

    def test_keeps_slices_above_the_substrate_for_every_channel(self):
        from . import tiffview
        originals = {a.pk: a.sha256 for a in (self.wga, self.dapi, self.multi)}
        response = self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on", "add_entry": "on"})
        self.assertRedirects(response, f"{self.experiment.get_absolute_url()}?tool=substrate&file={self.wga.pk}#analysis",
                             fetch_redirect_response=False)
        run = AnalysisRun.objects.get(workflow="remove_substrate")
        self.assertEqual(run.status, "success", run.log)
        names = sorted(o.file.original_name for o in run.outputs.all())
        self.assertEqual(names, ["ctrl_C1-DAPI_z1-3.tif", "ctrl_C2-WGA_488_z1-3.tif", "ctrl_z1-3.tif"])
        wga_cut = run.outputs.get(source=self.wga).file
        dapi_cut = run.outputs.get(source=self.dapi).file
        multi_cut = run.outputs.get(source=self.multi).file
        # Same pixels as slices 1-3 of the original, nothing rescaled.
        self.assertTrue(np.array_equal(tifffile.imread(wga_cut.file.path), self.image.array[:3, 1]))
        self.assertTrue(np.array_equal(tifffile.imread(dapi_cut.file.path), self.image.array[:3, 0]))
        self.assertTrue(np.array_equal(tifffile.imread(multi_cut.file.path), self.image.array[:3]))
        self.assertEqual(tifffile.imread(wga_cut.file.path).dtype, np.uint16)
        # Exact calibration carried over; the record of what was removed is in the file.
        info = tiffview.describe(wga_cut.file.path)
        self.assertEqual((info["z"], info["pixel_size_um"], info["z_step_um"]), (3, 0.10359907150268555, 0.49999999999))
        with tifffile.TiffFile(wga_cut.file.path) as tif:
            record = json.loads(tif.imagej_metadata["Info"])["substrate_removed"]
        self.assertEqual((record["kept_slices"], record["removed_slices"]), ([1, 3], [4, 5]))
        # Originals untouched; the run and the notebook keep the record.
        for a in (self.wga, self.dapi, self.multi):
            a.refresh_from_db()
            self.assertEqual(a.sha256, originals[a.pk])
            self.assertTrue(Path(a.file.path).exists())
        self.assertEqual(run.input_info[str(self.dapi.pk)]["removed"], [4, 5])
        self.assertIn("<td>4–5</td><td>1–3</td>", run.entry.content)
        self.assertEqual(run.entry.attachments.count(), 3)
        # Viewer: origin and provenance of a trimmed file; trimmed files are not offered for marking again.
        origin = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, wga_cut.pk])).json()["origin"]
        self.assertEqual((origin["kind"], origin["source"]), ("substrate", "ctrl_C2-WGA_488.tif"))
        page = self.client.get(self.experiment.get_absolute_url(), {"tool": "trim"})  # old link
        self.assertEqual(page.context["tool"], "substrate")
        self.assertContains(page, "ctrl_C2-WGA_488_z1-3.tif")
        self.assertEqual(page.context["trimmed_count"], 1)
        self.assertContains(page, "done 4/5")  # badge in the "Choose" picker
        self.assertNotContains(page, 'data-open-tool="trim"')
        self.assertContains(page, "Kept slices 1–3")
        self.assertEqual(len(page.context["stack_files"]), 3)

    def test_running_step2_twice_gives_distinct_names_and_one_result(self):
        """Lesly (2026-12-21): three files with the same name in Result. A second run must not
        reuse a name, and Result (and step ③) must use only the newest run."""
        self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on"})
        self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on"})
        names = list(Attachment.objects.filter(original_name__contains="_z1-3").values_list("original_name", flat=True))
        self.assertEqual(len(names), 6)
        self.assertEqual(len(set(names)), 6)
        self.assertIn("ctrl_C2-WGA_488_z1-3_2.tif", names)
        state = self.client.get(reverse("analysis:substrate_state", args=[self.experiment.pk, self.wga.pk])).json()
        made = sorted(f["name"] for f in state["made"])
        self.assertEqual(made, ["ctrl_C1-DAPI_z1-3_2.tif", "ctrl_C2-WGA_488_z1-3_2.tif", "ctrl_z1-3_2.tif"])
        near = reverse("analysis:substrate_near", args=[self.experiment.pk])
        answer = self.client.post(near, {"file": self.wga.pk, "slices": 1}).json()
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(len(answer["state"]["near"]["made"]), 3)

    def test_only_the_marked_file_when_asked(self):
        self.client.post(self.url, {"marks": [self.mark.pk]})
        run = AnalysisRun.objects.get(workflow="remove_substrate")
        self.assertEqual([o.source for o in run.outputs.all()], [self.wga])
        self.assertIsNone(run.entry)

    def test_wrong_mark_saves_nothing(self):
        self.mark.total_slices = 9  # does not match the 5-slice files
        self.mark.save()
        before = Attachment.objects.count()
        self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on", "add_entry": "on"})
        run = AnalysisRun.objects.get(workflow="remove_substrate")
        self.assertEqual(run.status, "failed")
        self.assertIn("was made on a stack of 9", run.log)
        self.assertEqual(Attachment.objects.count(), before)
        self.assertFalse(list(Path(self.media).rglob("*_z1-*.tif")))

    def test_viewer_role_cannot_trim(self):
        reader = User.objects.create_user("reader2", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=reader, role="viewer")
        self.client.force_login(reader)
        self.assertEqual(self.client.post(self.url, {"marks": [self.mark.pk]}).status_code, 403)
        self.assertFalse(AnalysisRun.objects.filter(workflow="remove_substrate").exists())

    def test_state_of_one_image_follows_the_marks(self):
        """The right-hand panel: one image, its mark (own or from the other channel), new files."""
        state_url = lambda f: reverse("analysis:substrate_state", args=[self.experiment.pk, f.pk])
        before = self.client.get(state_url(self.dapi)).json()
        self.assertEqual(before["mark"]["ratio"], "4/5")  # covered by the WGA mark
        self.assertFalse(before["mark"]["own"])
        self.assertFalse(before["done"])
        # Trimming from the panel answers JSON with the new state.
        answer = self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on", "file": self.wga.pk},
                                  HTTP_ACCEPT="application/json").json()
        self.assertTrue(answer["ok"])
        self.assertTrue(answer["state"]["done"])
        self.assertEqual(len(answer["state"]["made"]), 3)
        self.assertIn("?view=", answer["state"]["made"][0]["url"])
        # Download one file, or all of them in one .zip (same bytes, the TIFF names kept).
        one = self.client.get(answer["state"]["made"][0]["download"])
        self.assertEqual(one.status_code, 200)
        import io
        import zipfile
        response = self.client.get(answer["state"]["download_all"])
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertIn("ctrl_C2-WGA_488_slices_1-3.zip", response["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content))) as zf:
            self.assertEqual(sorted(zf.namelist()), ["ctrl_C1-DAPI_z1-3.tif", "ctrl_C2-WGA_488_z1-3.tif", "ctrl_z1-3.tif"])
            cut = Attachment.objects.get(original_name="ctrl_C1-DAPI_z1-3.tif")
            self.assertEqual(zf.read("ctrl_C1-DAPI_z1-3.tif"), Path(cut.file.path).read_bytes())
        # Changing the mark after trimming: "to do again".
        save = reverse("analysis:substrate_save", args=[self.experiment.pk])
        state = self.client.post(save, {"file": self.wga.pk, "start": 3, "c": 1}).json()["state"]
        self.assertEqual((state["done"], state["older"]), (False, True))
        # Removing the mark keeps the trimmed files.
        state = self.client.post(reverse("analysis:substrate_delete", args=[self.experiment.pk, self.mark.pk]),
                                 {"file": self.wga.pk}).json()["state"]
        self.assertIsNone(state["mark"])
        self.assertEqual(Attachment.objects.filter(original_name__contains="_z1-3").count(), 3)

    def test_upload_from_the_substrate_tool_opens_it_there(self):
        tifffile.imwrite(Path(self.media) / "up.tif", np.zeros((3, 8, 8), "uint16"), imagej=True, metadata={"axes": "ZYX"})
        with open(Path(self.media) / "up.tif", "rb") as handle:
            response = self.client.post(reverse("analysis:view_upload", args=[self.experiment.pk]),
                                        {"files": SimpleUploadedFile("up.tif", handle.read()), "category": "image", "next": "substrate"})
        new = Attachment.objects.get(original_name="up.tif")
        self.assertRedirects(response, f"{self.experiment.get_absolute_url()}?tool=substrate&file={new.pk}#analysis",
                             fetch_redirect_response=False)
        page = self.client.get(self.experiment.get_absolute_url(), {"tool": "substrate", "file": new.pk})
        self.assertEqual(page.context["sub_first"], new)


class NearSubstrateTests(SubstrateFixture):
    """Step 4: remove the slices less than N µm above the first substrate slice."""

    def test_plan_counts_slices_from_the_substrate(self):
        from .services import near_substrate_plan
        # Lesly's rule (2026-12-21): the µm value is the thickness removed, n x z-step.
        self.assertEqual(near_substrate_plan(26, 0.5, 5), (15, 10))  # 5 µm = 10 slices, keep 1-15
        self.assertEqual(near_substrate_plan(26, 0.5, 2), (21, 4))  # 4 slices = 2 µm
        self.assertEqual(near_substrate_plan(26, 0.49999999999, 5), (15, 10))  # float noise in the .nd2 z-step
        self.assertEqual(near_substrate_plan(26, 0.3, 5), (8, 17))  # 16 x 0.3 = 4.8 < 5, so 17 slices (5.1 µm)
        self.assertEqual(near_substrate_plan(26, 1.0, 0), (25, 0))  # nothing asked: nothing removed

    def test_step4_from_the_step3_files(self):
        near = reverse("analysis:substrate_near", args=[self.experiment.pk])
        # Not possible before step 3.
        self.assertEqual(self.client.post(near, {"file": self.wga.pk, "distance": 1}).status_code, 400)
        self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on"})
        state = self.client.get(reverse("analysis:substrate_state", args=[self.experiment.pk, self.wga.pk])).json()
        self.assertTrue(state["near"]["ready"])
        self.assertEqual(state["near"]["plan"], {"last_kept": -7, "removed": 10})  # 5 µm is more than this tiny stack
        bad = self.client.post(near, {"file": self.wga.pk, "distance": 5}).json()
        self.assertIn("Nothing would be left", bad["message"])
        self.assertFalse(AnalysisRun.objects.filter(workflow="remove_near_substrate", status="success").exists())
        # 0.5 µm with z-step 0.5 = one slice: slice 3 goes, slices 1-2 stay.
        answer = self.client.post(near, {"file": self.wga.pk, "distance": 0.5, "add_entry": "on"}).json()
        self.assertTrue(answer["ok"], answer)
        run = AnalysisRun.objects.get(workflow="remove_near_substrate", status="success")
        names = sorted(o.file.original_name for o in run.outputs.all())
        self.assertEqual(names, ["ctrl_C1-DAPI_z1-2_minus0.5um.tif", "ctrl_C2-WGA_488_z1-2_minus0.5um.tif", "ctrl_z1-2_minus0.5um.tif"])
        out = Attachment.objects.get(original_name="ctrl_C2-WGA_488_z1-2_minus0.5um.tif")
        self.assertTrue(np.array_equal(tifffile.imread(out.file.path), self.image.array[:2, 1]))
        from . import tiffview
        info = tiffview.describe(out.file.path)
        self.assertEqual((info["z"], info["pixel_size_um"], info["z_step_um"]), (2, 0.10359907150268555, 0.49999999999))
        self.assertIn("<td>3–3</td><td>1–2</td>", run.entry.content)
        self.assertEqual(run.parameters["chosen_by"], "distance")
        near_state = answer["state"]["near"]
        self.assertTrue(near_state["done"])
        self.assertAlmostEqual(near_state["thickness_um"], 0.5, places=6)
        self.assertAlmostEqual(run.parameters["first_kept_height_um"], 1.0, places=6)
        # Download all step 4 files in one zip.
        response = self.client.get(near_state["download_all"])
        self.assertIn("slices_1-2_minus0.5um.zip", response["Content-Disposition"])
        # The step 3 files are still there.
        self.assertEqual(Attachment.objects.filter(original_name__endswith="_z1-3.tif").count(), 3)
        origin = self.client.get(reverse("analysis:tiff_info", args=[self.experiment.pk, out.pk])).json()["origin"]
        self.assertEqual(origin["workflow"], "Remove slices close to the substrate")


    def test_step4_by_number_of_slices(self):
        """Lesly (2026-12-21): the experimentalist chooses how many slices to remove (9 was only an example)."""
        near = reverse("analysis:substrate_near", args=[self.experiment.pk])
        self.client.post(self.url, {"marks": [self.mark.pk], "include_siblings": "on"})
        too_many = self.client.post(near, {"file": self.wga.pk, "slices": 3}).json()  # step 3 files have 3 slices
        self.assertIn("Cannot remove 3 slices", too_many["message"])
        answer = self.client.post(near, {"file": self.wga.pk, "slices": 2, "add_entry": "on"}).json()
        self.assertTrue(answer["ok"], answer)
        run = AnalysisRun.objects.get(workflow="remove_near_substrate", status="success")
        self.assertEqual((run.parameters["chosen_by"], run.parameters["n_slices"]), ("slices", 2))
        self.assertAlmostEqual(run.parameters["thickness_um"], 1.0, places=6)  # 2 slices x 0.5 µm removed
        self.assertAlmostEqual(run.parameters["first_kept_height_um"], 1.5, places=6)  # 3 x 0.5 µm above the glass
        out = Attachment.objects.get(original_name="ctrl_C2-WGA_488_z1-1_minus1um.tif")
        self.assertTrue(np.array_equal(tifffile.imread(out.file.path).squeeze(), self.image.array[0, 1]))
        self.assertEqual(answer["state"]["near"]["n_slices"], 2)
        self.assertIn("the 2 slices right above the glass were removed", run.entry.content)


class NucleiCountTests(SubstrateFixture):
    """Step 5: count the nuclei on a Z projection of chosen slices (Fiji Multi-point)."""

    def save(self, **extra):
        data = {"file": self.dapi.pk, "channel": 0, "membrane": self.wga.pk, "membrane_channel": 0,
                "slices": "1,3", "projection": "sum", "lo": 0.1, "hi": 99.9,
                "points": json.dumps([{"x": 2, "y": 3}, {"x": 10.5, "y": 4.25}, {"x": 15, "y": 11, "excluded": True}])}
        data.update(extra)
        return self.client.post(reverse("analysis:count_save", args=[self.experiment.pk]), data)

    def test_projections_match_fiji_maths(self):
        from . import nuclei
        stack = self.image.array[:, 0].astype(np.float64)  # DAPI, 5 slices
        chosen = stack[[0, 2, 4]]
        path = self.dapi.file.path
        self.assertTrue(np.array_equal(nuclei.project(path, [1, 3, 5], "max"), chosen.max(0)))
        self.assertTrue(np.array_equal(nuclei.project(path, [1, 3, 5], "min"), chosen.min(0)))
        self.assertTrue(np.allclose(nuclei.project(path, [5, 1, 3], "sum"), chosen.sum(0)))  # order does not matter
        self.assertTrue(np.allclose(nuclei.project(path, [1, 3, 5], "average"), chosen.mean(0)))
        self.assertTrue(np.allclose(nuclei.project(path, [1, 3, 5], "sd"), chosen.std(0, ddof=1)))
        self.assertTrue(np.array_equal(nuclei.project(path, [1, 3, 5], "median"), np.median(chosen, 0)))
        self.assertEqual(nuclei.project(path, [1, 3], "sum").dtype, np.float32)  # never clipped
        self.assertEqual(nuclei.project(path, [1, 3], "max").dtype, np.uint16)
        with self.assertRaises(nuclei.CountError):
            nuclei.project(path, [6], "max")

    def test_roi_and_csv(self):
        from . import nuclei
        pts = [{"x": 2, "y": 3, "excluded": False}, {"x": 10.5, "y": 4.25, "excluded": False},
               {"x": 15, "y": 11, "excluded": True}]
        roi = nuclei.multipoint_roi(pts, "ctrl_count")
        self.assertEqual(roi[:4], b"Iout")
        self.assertEqual(nuclei.read_multipoint_roi(roi), [(2.0, 3.0), (10.5, 4.25)])  # excluded cell not in the .roi
        text = nuclei.counts_csv(pts, 0.1, {"image": "x.tif"})
        rows = [line for line in text.splitlines() if not line.startswith("#")]
        self.assertEqual(rows[0], "n,status,x_px,y_px,x_um,y_um")
        self.assertEqual(rows[2], "2,counted,10.50,4.25,1.0500,0.4250")
        self.assertEqual(rows[3], ",excluded,15.00,11.00,1.5000,1.1000")

    def test_state_finds_the_membrane_and_suggests_slices(self):
        state = self.client.get(reverse("analysis:count_state", args=[self.experiment.pk, self.dapi.pk])).json()
        self.assertEqual(state["channels"], ["DAPI"])
        self.assertEqual(state["membrane"]["file"], self.wga.pk)
        self.assertEqual(state["suggested"], [1, 2, 4])  # start, middle, end of 5 slices
        self.assertIsNone(state["saved"])
        # A multipage file holds both: the membrane is its WGA channel.
        multi = self.client.get(reverse("analysis:count_state", args=[self.experiment.pk, self.multi.pk])).json()
        self.assertEqual((multi["channel"], multi["membrane"]["channel"], multi["membrane"]["same_file"]), (0, 1, True))

    def test_projection_png(self):
        url = reverse("analysis:count_projection", args=[self.experiment.pk, self.dapi.pk])
        response = self.client.get(url, {"z": "1,3", "m": "sum"})
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(self.client.get(url, {"z": "9", "m": "sum"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"z": "1", "m": "nope"}).status_code, 400)

    def test_save_writes_files_entry_and_can_be_changed(self):
        from . import nuclei
        from .models import NucleiCount
        answer = self.save(add_entry="on", save_projection="on").json()
        self.assertTrue(answer["ok"], answer)
        count = NucleiCount.objects.get(file=self.dapi)
        self.assertEqual((count.counted, count.excluded, count.slices, count.projection), (2, 1, [1, 3], "sum"))
        run = AnalysisRun.objects.get(workflow="count_nuclei")
        names = sorted(o.file.original_name for o in run.outputs.all())
        self.assertEqual(names, ["ctrl_C1-DAPI_count.csv", "ctrl_C1-DAPI_count.png", "ctrl_C1-DAPI_count.roi",
                                 "ctrl_C1-DAPI_sum_z1-3.tif"])
        roi = Attachment.objects.get(original_name="ctrl_C1-DAPI_count.roi")
        self.assertEqual(nuclei.read_multipoint_roi(Path(roi.file.path).read_bytes()), [(2.0, 3.0), (10.5, 4.25)])
        csv_text = Path(Attachment.objects.get(original_name="ctrl_C1-DAPI_count.csv").file.path).read_text()
        self.assertIn("# slices merged: 1, 3", csv_text)
        self.assertIn("# nuclei counted: 2", csv_text)
        tif = Attachment.objects.get(original_name="ctrl_C1-DAPI_sum_z1-3.tif")
        self.assertTrue(np.allclose(tifffile.imread(tif.file.path), self.image.array[[0, 2], 0].astype(np.float32).sum(0)))
        self.assertEqual(run.entry.entry_type, Entry.EntryType.RESULT)
        self.assertIn("<strong>2 nuclei</strong>", run.entry.content)
        self.assertEqual(answer["state"]["saved"]["counted"], 2)
        # Reopened and changed: still one count for the image, a new run with new files.
        self.assertTrue(self.save(points=json.dumps([{"x": 1, "y": 1}])).json()["ok"])
        count.refresh_from_db()
        self.assertEqual((NucleiCount.objects.count(), count.counted, count.excluded), (1, 1, 0))
        self.assertEqual(AnalysisRun.objects.filter(workflow="count_nuclei", status="success").count(), 2)
        # The badge of the Choose picker and the card say it is counted.
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, "1 nuclei")
        self.assertContains(page, "1 image counted")

    def test_bad_points_save_nothing(self):
        answer = self.save(points=json.dumps([{"x": 99, "y": 1}]))
        self.assertEqual(answer.status_code, 400)
        self.assertIn("outside the image", answer.json()["message"])
        self.assertFalse(Attachment.objects.filter(original_name__contains="_count").exists())
        self.assertFalse(AnalysisRun.objects.filter(workflow="count_nuclei", status="success").exists())

    def test_viewer_cannot_save(self):
        viewer = User.objects.create_user("vic", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=viewer, role="viewer")
        self.client.force_login(viewer)
        self.assertEqual(self.save().status_code, 403)

    def test_tool_opens_on_the_nuclei_file(self):
        page = self.client.get(self.experiment.get_absolute_url() + "?tool=count")
        self.assertEqual(page.context["count_first"], self.dapi)
        self.assertContains(page, 'data-open-tool="count"')
