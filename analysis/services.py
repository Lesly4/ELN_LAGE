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


def exact_calibration(info, attachment):
    """Files converted before the exact values were written into the TIFF: take them
    from the run's record of the original .nd2 (full precision, not the rounded TIFF tag)."""
    if info.get("pixel_size_source") == "nd2":
        return
    output = AnalysisOutput.objects.filter(file=attachment, source__isnull=False).select_related("run").first()
    if not output:
        return
    record = output.run.input_info.get(str(output.source_id)) or {}
    sizes = record.get("pixel_size_um") or []
    if not sizes and output.run.workflow == AnalysisRun.Workflow.REMOVE_SUBSTRATE and output.source:
        # a trimmed file: look one step further back, at the file it was cut from
        return exact_calibration(info, output.source)
    if sizes and sizes[0]:
        info["pixel_size_um"] = float(sizes[0])
        if len(sizes) > 2 and sizes[2] and info.get("z", 1) > 1:
            info["z_step_um"] = float(sizes[2])
        info["pixel_size_source"] = "nd2"


def image_files(attachment):
    """The files of the same image as `attachment` (itself first): the other channel
    files and the multipage file made by the same conversion (same source, same position).

    The substrate is marked once, on the membrane channel (WGA); the protocol then
    removes the same slices from the nuclei channel (DAPI) too.
    """
    files = [attachment]
    made = AnalysisOutput.objects.filter(file=attachment, run__workflow=AnalysisRun.Workflow.ND2_TO_TIFF).first()
    if made:
        others = (
            AnalysisOutput.objects.filter(run=made.run, source=made.source, position=made.position)
            .exclude(file=attachment).select_related("file").order_by("kind", "channel")
        )
        files += [o.file for o in others if not o.file.is_deleted]
    return files


def substrate_siblings(mark):
    return image_files(mark.file)


def _stack_depth(attachment):
    from .tiffview import describe
    try:
        return describe(attachment.file.path).get("z")
    except Exception:
        return None


def run_remove_substrate(experiment, user, marks, include_siblings=True, add_entry=True, notes=""):
    """Step 3: for each marked image keep slices 1..start-1 in a NEW TIFF (the original is kept).

    All or nothing, like the conversion: if one file fails, no new file is kept.
    """
    from . import substack
    from .tiffview import describe

    run = AnalysisRun.objects.create(
        experiment=experiment, workflow=AnalysisRun.Workflow.REMOVE_SUBSTRATE, status=AnalysisRun.Status.FAILED,
        parameters={
            "rule": "keep slices 1 to (first substrate slice - 1); remove the substrate slices to the end of the stack",
            "include_other_channels": include_siblings,
            "marks": [{"id": m.pk, "file": m.file.original_name, "substrate": m.ratio} for m in marks],
            "bit_depth": "kept (pixel values copied, no rescaling)",
            "calibration": "pixel size and z-step copied from the original",
        },
        software=converters.software_versions(), notes=notes, started_by=user, started_at=timezone.now(),
    )
    log, input_info, saved, seen, inputs = [], {}, [], set(), []
    try:
        with transaction.atomic(), tempfile.TemporaryDirectory() as tmp:
            for mark in marks:
                keep = mark.substrate_start - 1
                files = substrate_siblings(mark) if include_siblings else [mark.file]
                for source in files:
                    if source.pk in seen:
                        continue
                    seen.add(source.pk)
                    inputs.append(source)
                    info = describe(source.file.path)
                    exact_calibration(info, source)
                    depth = info.get("z") or 1
                    if depth != mark.total_slices:
                        raise converters.ConversionError(
                            f"{source.original_name} has {depth} slices, but the mark {mark.ratio} "
                            f"was made on a stack of {mark.total_slices}."
                        )
                    pixel = None
                    if info.get("pixel_size_um"):
                        pixel = [info["pixel_size_um"], info["pixel_size_um"], info.get("z_step_um")]
                    stem = Path(source.original_name).stem
                    name = f"{stem}_z1-{keep}.tif"
                    removed = {
                        "source_file": source.original_name, "source_sha256": source.sha256,
                        "substrate_mark": mark.ratio, "kept_slices": [1, keep],
                        "removed_slices": [mark.substrate_start, mark.total_slices], "analysis_run": run.pk,
                    }
                    log.append(f"Trimming {source.original_name}: keep 1–{keep}, remove {mark.removed}")
                    out_path = Path(tmp) / f"{source.pk}_{name}"
                    shape, axes, dtype = substack.keep_first_slices(
                        source.file.path, out_path, keep, extra_info={"substrate_removed": removed}, pixel_size_um=pixel,
                    )
                    attachment = _save_attachment(
                        experiment, user, out_path, name, Attachment.Category.PROCESSED,
                        f"Slices 1–{keep} of {source.original_name} (substrate slices {mark.removed} removed), "
                        f"analysis run #{run.pk}",
                    )
                    saved.append(attachment.file.name)
                    made = AnalysisOutput.objects.filter(file=source).first()
                    AnalysisOutput.objects.create(
                        run=run, file=attachment, source=source, kind=AnalysisOutput.Kind.SUBSTACK,
                        channel=made.channel if made else "", position=made.position if made else None,
                        image_info={"shape": shape, "axes": axes, "dtype": dtype},
                    )
                    input_info[str(source.pk)] = {
                        "name": source.original_name, "sha256": source.sha256, "total_slices": mark.total_slices,
                        "kept": [1, keep], "removed": [mark.substrate_start, mark.total_slices],
                        "mark_id": mark.pk, "marked_on": mark.file.original_name, "pixel_size_um": pixel,
                    }
                    log.append(f"  wrote {name} {axes} {shape} {dtype}")
            run.status = AnalysisRun.Status.SUCCESS
    except converters.ConversionError as exc:
        log.append(f"FAILED: {exc}")
        _discard_files(saved)
    except Exception as exc:  # unexpected: keep the message for the log
        log.append(f"FAILED (unexpected error): {type(exc).__name__}: {exc}")
        _discard_files(saved)
    run.inputs.set(inputs)
    run.finished_at = timezone.now()
    run.log = "\n".join(log)
    run.input_info = input_info
    run.save()
    if add_entry and run.status == AnalysisRun.Status.SUCCESS:
        write_substack_entry(run)
    return run


def write_substack_entry(run):
    """A 'Protocol step' entry with one table row per new file."""
    rows = ""
    for out in run.outputs.select_related("file", "source").order_by("source__original_name"):
        rec = run.input_info.get(str(out.source_id)) or {}
        kept, removed = rec.get("kept") or ["", ""], rec.get("removed") or ["", ""]
        rows += (
            f"<tr><td>{escape(out.source.original_name)}</td><td>{removed[0]}/{rec.get('total_slices', '')}</td>"
            f"<td>{removed[0]}–{removed[1]}</td><td>{kept[0]}–{kept[1]}</td><td>{escape(out.file.original_name)}</td></tr>"
        )
    html = (
        f"<p><strong>Remove substrate slices</strong> (analysis run #{run.pk})</p>"
        "<p>The slices from the first substrate slice to the end of the stack were removed. "
        "The kept slices were saved as new TIFF files (pixel values, bit depth and calibration unchanged); "
        "the original files are kept.</p>"
        "<table><thead><tr><th>Image</th><th>Substrate / total</th><th>Removed</th><th>Kept</th><th>New file</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
    if run.notes:
        html += f"<p>Notes: {escape(run.notes)}</p>"
    versions = ", ".join(f"{k} {v}" for k, v in run.software.items())
    html += f"<p><em>Software: {escape(versions)}</em></p>"
    entry = Entry.objects.create(
        experiment=run.experiment, entry_type=Entry.EntryType.PROTOCOL, content=sanitize(html),
        author=run.started_by, occurred_at=run.started_at,
    )
    Attachment.objects.filter(pk__in=run.outputs.values("file_id")).update(entry=entry)
    run.entry = entry
    run.save(update_fields=["entry"])
    return entry
