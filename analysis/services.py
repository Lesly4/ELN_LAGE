"""Run a workflow and record everything about it (the view stays small)."""

import tempfile
from pathlib import Path

from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

from experiments.models import Attachment, Entry
from experiments.richtext import sanitize

from . import converters
from .models import AnalysisOutput, AnalysisRun

FIXED_LABELS = {"format": "Format", "bit_depth": "Bit depth", "lut": "LUT", "calibration": "Calibration",
                "multi_point": "Multi-point"}
FIXED_SETTINGS = {
    "format": "TIFF (ImageJ hyperstack, axes TZCYX)",
    "bit_depth": "kept (pixel values copied, no rescaling)",
    "lut": "none (grayscale)",
    "calibration": "pixel size and z-step written in µm",
    "multi_point": "one set of files per position",
}


def _save_attachment(experiment, user, path, name, category, description):
    attachment = Attachment(experiment=experiment, category=category, description=description[:300], uploaded_by=user)
    with open(path, "rb") as handle:
        django_file = File(handle, name=name)
        attachment.fill_metadata(django_file)
        attachment.file.save(name, django_file, save=False)
    attachment.save()
    return attachment


def run_nd2_to_tiff(experiment, user, inputs, multipage, per_channel, prior_steps="", notes="", add_entry=True):
    """Convert each input .nd2 attachment. Always returns the saved AnalysisRun.

    If one file fails, the run is marked failed, its log says why, and no
    output of that run is kept (all or nothing, so results are never partial).
    """
    run = AnalysisRun.objects.create(
        experiment=experiment, workflow=AnalysisRun.Workflow.ND2_TO_TIFF, status=AnalysisRun.Status.FAILED,
        parameters={"multipage": multipage, "per_channel": per_channel, **FIXED_SETTINGS},
        software=converters.software_versions(), prior_steps=prior_steps, notes=notes,
        started_by=user, started_at=timezone.now(),
    )
    run.inputs.set(inputs)
    log, input_info, saved = [], {}, []
    try:
        with transaction.atomic(), tempfile.TemporaryDirectory() as tmp:
            for source in inputs:
                log.append(f"Reading {source.original_name} (SHA-256 {source.sha256[:12]}...)")
                image = converters.read_nd2(source.file.path)
                input_info[str(source.pk)] = {
                    "name": source.original_name, "sha256": source.sha256, "axes": image.axes,
                    "shape": list(image.array.shape), "channels": image.channel_names,
                    "pixel_size_um": list(image.pixel_size_um), **image.info,
                }
                out_dir = Path(tmp) / str(source.pk)
                out_dir.mkdir()
                written = converters.nd2_to_tiff(
                    image, out_dir, Path(source.original_name).stem, multipage=multipage, per_channel=per_channel,
                )
                for out in written:
                    what = "all channels" if out.kind == "multipage" else f"channel {out.channel}"
                    attachment = _save_attachment(
                        experiment, user, out.path, out.path.name, Attachment.Category.PROCESSED,
                        f"TIFF ({what}) converted from {source.original_name}, analysis run #{run.pk}",
                    )
                    saved.append(attachment.file.name)
                    AnalysisOutput.objects.create(
                        run=run, file=attachment, source=source, kind=out.kind, channel=out.channel,
                        position=None if out.position is None else out.position + 1,
                        image_info={"shape": list(out.shape), "axes": out.axes, "dtype": out.dtype},
                    )
                    log.append(f"  wrote {out.path.name} {out.axes} {list(out.shape)} {out.dtype}")
            run.status = AnalysisRun.Status.SUCCESS
    except converters.ConversionError as exc:
        log.append(f"FAILED: {exc}")
        _discard_files(saved)
    except Exception as exc:  # unexpected: keep the message for the log
        log.append(f"FAILED (unexpected error): {type(exc).__name__}: {exc}")
        _discard_files(saved)
    run.finished_at = timezone.now()
    run.log = "\n".join(log)
    run.input_info = input_info
    run.save()
    if add_entry and run.status == AnalysisRun.Status.SUCCESS:
        write_entry(run)
    return run


def _discard_files(names):
    """The database rows were rolled back; remove the files already written to disk."""
    for name in names:
        default_storage.delete(name)


def write_entry(run):
    """A 'Protocol step' notebook entry that summarises the run, with links."""
    inputs = "".join(f"<li>{escape(a.original_name)}</li>" for a in run.inputs.all())
    outputs = run.outputs.select_related("file")
    kinds = []
    if run.parameters.get("multipage"):
        kinds.append("one multipage TIFF per image")
    if run.parameters.get("per_channel"):
        kinds.append("one mono TIFF per channel")
    html = (
        f"<p><strong>Image conversion .nd2 → TIFF</strong> (analysis run #{run.pk})</p>"
        f"<p>Input files:</p><ul>{inputs}</ul>"
        f"<p>Output: {escape(', '.join(kinds))}; bit depth kept, no LUT, pixel size in µm. "
        f"{outputs.count()} TIFF files are attached to this entry.</p>"
    )
    if run.prior_steps:
        html += f"<p>Before conversion: {escape(run.prior_steps)}</p>"
    if run.notes:
        html += f"<p>Notes: {escape(run.notes)}</p>"
    versions = ", ".join(f"{k} {v}" for k, v in run.software.items())
    html += f"<p><em>Software: {escape(versions)}</em></p>"
    entry = Entry.objects.create(
        experiment=run.experiment, entry_type=Entry.EntryType.PROTOCOL, content=sanitize(html),
        author=run.started_by, occurred_at=run.started_at,
    )
    Attachment.objects.filter(pk__in=outputs.values("file_id")).update(entry=entry)
    run.entry = entry
    run.save(update_fields=["entry"])
    return entry
