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
from .models import AnalysisRun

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
        self.assertRedirects(response, run.get_absolute_url())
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
        # Pages and export
        page = self.client.get(run.get_absolute_url())
        self.assertContains(page, "HuH7_ctrl_C1-DAPI.tif")
        self.assertContains(page, "Denoise.ai")
        self.assertNotContains(page, "run-log")  # no log block on a finished run
        detail = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(detail, "Convert .nd2 to TIFF")
        self.assertContains(detail, f"#{run.pk} Convert Nikon .nd2 to TIFF")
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
        self.assertContains(page, "Why it failed")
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
        response = self.client.post(self.url, {"new_files": SimpleUploadedFile("notes.txt", b"x"), "multipage": "on"})
        self.assertContains(response, "Only .nd2 files can be converted")
        response = self.client.post(self.url, {"new_files": SimpleUploadedFile("a.nd2", b"x")})
        self.assertContains(response, "Choose at least one kind of TIFF output")
        response = self.client.post(self.url, {"multipage": "on"})
        self.assertContains(response, "Choose at least one .nd2 file")
        self.assertFalse(AnalysisRun.objects.exists())

    def test_files_tab_offers_conversion_for_nd2(self):
        self.post(multipage="", per_channel="")  # invalid form: nothing saved
        attachment = Attachment(experiment=self.experiment, uploaded_by=self.user, category="raw_data")
        attachment.fill_metadata(SimpleUploadedFile("z.nd2", b"x"))
        attachment.file.save("z.nd2", SimpleUploadedFile("z.nd2", b"x"), save=False)
        attachment.save()
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, f"{self.url}?file={attachment.pk}")
        form = self.client.get(f"{self.url}?file={attachment.pk}")
        self.assertContains(form, f'value="{attachment.pk}"')
        self.assertContains(form, "checked")

    @mock.patch("analysis.converters.read_nd2", side_effect=lambda path: fake_image())
    def test_permissions(self, _):
        self.post()
        run = AnalysisRun.objects.get()
        viewer = User.objects.create_user("vic", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=viewer, role="viewer")
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(run.get_absolute_url()).status_code, 200)
        self.assertNotContains(self.client.get(self.experiment.get_absolute_url()), self.url)
        stranger = User.objects.create_user("sam", password="pw-test-123")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(run.get_absolute_url()).status_code, 404)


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
