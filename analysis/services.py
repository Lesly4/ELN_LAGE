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


def unique_name(experiment, name):
    """`name`, or `name_2`, `name_3`... if the experiment already has a file called so
    (e.g. a step run twice), so that two different files never share one name."""
    stem, suffix = Path(name).stem, Path(name).suffix
    taken = set(Attachment.objects.filter(experiment=experiment, original_name__startswith=stem)
                .values_list("original_name", flat=True))
    candidate, k = name, 2
    while candidate in taken:
        candidate, k = f"{stem}_{k}{suffix}", k + 1
    return candidate


def _save_attachment(experiment, user, path, name, category, description):
    name = unique_name(experiment, name)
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
    if not sizes and output.run.workflow != AnalysisRun.Workflow.ND2_TO_TIFF and output.source:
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


def near_substrate_plan(substrate_start, z_step_um, thickness_um):
    """Step 4 of the TNT protocol: remove `thickness_um` of stack right above the glass.

    Lesly's rule (2026-12-21): the µm value is the THICKNESS removed, n slices x z-step, so
    4 slices of 0.5 µm = 2 µm and 5 µm = 10 slices. The slices removed are the n just under the
    first substrate slice (counted from 1); the first kept slice is then (n + 1) x z-step above it.
    Example: substrate at 26, z-step 0.5 µm, 5 µm -> remove 16-25 (10 slices), keep 1-15.
    Returns (last kept slice, number of slices removed).
    """
    import math

    if not z_step_um or z_step_um <= 0:
        raise converters.ConversionError("The z-step of this stack is unknown, so a thickness in µm cannot be turned into slices.")
    # the tolerance absorbs float noise in z-steps such as 0.49999999999 µm (5 µm / 0.5 µm = exactly 10 slices)
    n_removed = max(0, math.ceil(thickness_um / z_step_um - 1e-6))
    return substrate_start - 1 - n_removed, n_removed


def run_remove_near_substrate(experiment, user, mark, sources, distance_um=None, add_entry=True, n_slices=None):
    """Step 4: from the step 3 files (slices 1..start-1) remove the slices closest to the glass,
    in NEW TIFFs. All or nothing.

    The experimentalist gives EITHER a thickness (`distance_um`: µm of stack to remove right above
    the glass, turned into n = ceil(thickness / z-step) slices) OR a number of slices (`n_slices`).
    The record keeps the thickness really removed (n x z-step) and the height of the first kept
    slice above the first substrate slice ((n + 1) x z-step).
    """
    from . import substack
    from .tiffview import describe

    run = AnalysisRun.objects.create(
        experiment=experiment, workflow=AnalysisRun.Workflow.REMOVE_NEAR_SUBSTRATE, status=AnalysisRun.Status.FAILED,
        parameters={
            "rule": "remove n slices right above the first substrate slice; thickness removed = n x z-step",
            "requested_um": distance_um, "distance_um": distance_um, "thickness_um": None, "first_kept_height_um": None, "n_slices": n_slices, "chosen_by": "slices" if n_slices is not None else "distance",
            "mark": {"id": mark.pk, "file": mark.file.original_name, "substrate": mark.ratio},
            "bit_depth": "kept (pixel values copied, no rescaling)",
            "calibration": "pixel size and z-step copied from the original",
        },
        software=converters.software_versions(), started_by=user, started_at=timezone.now(),
    )
    log, input_info, saved = [], {}, []
    try:
        with transaction.atomic(), tempfile.TemporaryDirectory() as tmp:
            for source in sources:
                info = describe(source.file.path)
                exact_calibration(info, source)
                depth = info.get("z") or 1
                if depth != mark.substrate_start - 1:
                    raise converters.ConversionError(
                        f"{source.original_name} has {depth} slices, but step 3 with the mark {mark.ratio} "
                        f"keeps {mark.substrate_start - 1}.")
                z_step = info.get("z_step_um")
                if n_slices is not None:
                    last_kept, n_removed = mark.substrate_start - 1 - n_slices, n_slices
                    if last_kept < 1:
                        raise converters.ConversionError(
                            f"Cannot remove {n_slices} slices: the files have only {mark.substrate_start - 1}.")
                else:
                    last_kept, n_removed = near_substrate_plan(mark.substrate_start, z_step, distance_um)
                    if last_kept < 1:
                        raise converters.ConversionError(
                            f"Nothing would be left: {distance_um:g} µm is {n_removed} slices, "
                            f"but the files have only {mark.substrate_start - 1}.")
                thickness = n_removed * z_step if z_step else None
                height = (n_removed + 1) * z_step if z_step else None
                run.parameters.update(distance_um=thickness, thickness_um=thickness, first_kept_height_um=height,
                                      n_slices_removed=n_removed)
                origin = AnalysisOutput.objects.filter(file=source).select_related("source").first()
                stem = Path(origin.source.original_name if origin and origin.source else source.original_name).stem
                # the name says what was cut off: e.g. _z1-15_minus5um = 5 µm of stack removed above the glass
                name = (f"{stem}_z1-{last_kept}_minus{thickness:g}um.tif" if thickness
                        else f"{stem}_z1-{last_kept}_minus{n_removed}slices.tif")
                record = {
                    "source_file": source.original_name, "source_sha256": source.sha256, "substrate_mark": mark.ratio,
                    "n_slices": n_removed, "thickness_removed_um": thickness, "first_kept_height_um": height,
                    "z_step_um": z_step, "kept_slices": [1, last_kept],
                    "removed_slices": [last_kept + 1, mark.substrate_start - 1] if n_removed else [], "analysis_run": run.pk,
                }
                log.append(f"{source.original_name}: keep 1–{last_kept}, remove {n_removed} slice(s)"
                           + (f" = {thickness:g} µm above the glass" if thickness else ""))
                out_path = Path(tmp) / f"{source.pk}_{name}"
                if n_removed:
                    shape, axes, dtype = substack.keep_first_slices(
                        source.file.path, out_path, last_kept, extra_info={"near_substrate_removed": record})
                else:  # nothing to remove: an identical copy keeps the chain of files complete
                    import shutil
                    shutil.copyfile(source.file.path, out_path)
                    shape, axes, dtype = info.get("shape", []), info.get("axes", ""), info.get("dtype", "")
                attachment = _save_attachment(
                    experiment, user, out_path, name, Attachment.Category.PROCESSED,
                    f"Slices 1–{last_kept} of {source.original_name}: {n_removed} slice{'s' if n_removed != 1 else ''} "
                    f"right above the glass removed" + (f" ({thickness:g} µm)" if thickness else "")
                    + f", analysis run #{run.pk}",
                )
                saved.append(attachment.file.name)
                AnalysisOutput.objects.create(
                    run=run, file=attachment, source=source, kind=AnalysisOutput.Kind.ABOVE,
                    channel=origin.channel if origin else "", position=origin.position if origin else None,
                    image_info={"shape": list(shape), "axes": axes, "dtype": dtype},
                )
                input_info[str(source.pk)] = {
                    "name": source.original_name, "sha256": source.sha256, "z_step_um": z_step,
                    "thickness_removed_um": thickness, "first_kept_height_um": height, "kept": [1, last_kept],
                    "removed": [last_kept + 1, mark.substrate_start - 1] if n_removed else [],
                    "substrate_start": mark.substrate_start, "mark_id": mark.pk,
                    "pixel_size_um": [info.get("pixel_size_um"), info.get("pixel_size_um"), z_step],
                }
                log.append(f"  wrote {name} {axes} {list(shape)} {dtype}")
            run.status = AnalysisRun.Status.SUCCESS
    except converters.ConversionError as exc:
        log.append(f"FAILED: {exc}")
        _discard_files(saved)
    except Exception as exc:  # unexpected: keep the message for the log
        log.append(f"FAILED (unexpected error): {type(exc).__name__}: {exc}")
        _discard_files(saved)
    run.inputs.set(sources)
    run.finished_at = timezone.now()
    run.log = "\n".join(log)
    run.input_info = input_info
    run.save()
    if add_entry and run.status == AnalysisRun.Status.SUCCESS:
        n = run.parameters.get("n_slices_removed")
        thickness = run.parameters.get("thickness_um")
        how = (f"the {n} slices right above the glass were removed"
               + (f", i.e. {thickness:g} µm of stack (slices × z-step)" if thickness else "")
               + (" (chosen by number of slices)" if n_slices is not None else f" (chosen as {distance_um:g} µm)"))
        rows = "".join(
            f"<tr><td>{escape(o.source.original_name)}</td><td>{mark.ratio}</td>"
            f"<td>{escape(str(rec.get('z_step_um')))} µm</td>"
            f"<td>{'–'.join(map(str, rec['removed'])) if rec.get('removed') else 'none'}</td>"
            f"<td>{rec['kept'][0]}–{rec['kept'][1]}</td><td>{escape(o.file.original_name)}</td></tr>"
            for o in run.outputs.select_related("file", "source").order_by("source__original_name")
            for rec in [run.input_info.get(str(o.source_id)) or {}]
        )
        html = (
            f"<p><strong>Remove the slices closest to the glass</strong> (analysis run #{run.pk})</p>"
            f"<p>Starting from the files without the substrate slices, {how}. "
            "The kept slices were saved as new TIFF files; the earlier files are kept.</p>"
            "<table><thead><tr><th>From</th><th>Substrate / total</th><th>Z-step</th><th>Removed</th><th>Kept</th>"
            f"<th>New file</th></tr></thead><tbody>{rows}</tbody></table>"
            f"<p><em>Software: {escape(', '.join(f'{k} {v}' for k, v in run.software.items()))}</em></p>"
        )
        entry = Entry.objects.create(experiment=experiment, entry_type=Entry.EntryType.PROTOCOL, content=sanitize(html),
                                     author=user, occurred_at=run.started_at)
        Attachment.objects.filter(pk__in=run.outputs.values("file_id")).update(entry=entry)
        run.entry = entry
        run.save(update_fields=["entry"])
    return run


# ---------------------------------------------------------------------------
# Step 5 of the TNT workflow: count the nuclei
# ---------------------------------------------------------------------------


def nuclei_partner(attachment, info=None):
    """The membrane image to show next to a nuclei image: (file, channel) or (None, None).

    A multi-channel file holds both: the membrane is its WGA/TRITC channel. A one-channel
    file made by the ELN (conversion, step 3 or 4) has sister files from the same run and
    position: the one whose channel looks like a membrane stain is used.
    """
    from . import nuclei
    from .tiffview import describe

    info = info or describe(attachment.file.path)
    if info["c"] > 1:
        nuc = nuclei.guess_channel(info["channels"], nuclei.NUCLEI_WORDS)
        mem = nuclei.guess_channel(info["channels"], nuclei.MEMBRANE_WORDS)
        if mem is None or mem == nuc:
            mem = next((i for i in range(info["c"]) if i != (nuc or 0)), None)
        return attachment, mem
    made = AnalysisOutput.objects.filter(file=attachment).first()
    if not made:
        return None, None
    sisters = [o for o in AnalysisOutput.objects.filter(run=made.run, position=made.position)
               .exclude(file=attachment).select_related("file") if o.channel and not o.file.is_deleted]
    for o in sisters:
        if any(w in o.channel.lower() for w in nuclei.MEMBRANE_WORDS):
            return o.file, 0
    return (sisters[0].file, 0) if sisters else (None, None)


def nuclei_channel(info):
    """The channel of a file to count on: the Hoechst/DAPI one if the names say so, else the first."""
    from . import nuclei
    found = nuclei.guess_channel(info["channels"], nuclei.NUCLEI_WORDS)
    return 0 if found is None else found


def run_count_nuclei(experiment, user, attachment, channel, slices, method, points, low_pct=0.1, high_pct=99.9,
                     membrane=None, membrane_channel=None, add_entry=True, save_projection=False, notes=""):
    """Save the count of one image: update its NucleiCount, and write the files in a new run
    (CSV, PNG with numbered points, Fiji .roi, and on request the projection as TIFF).

    Returns (count, run). All or nothing: if a file cannot be written, nothing is saved.
    """
    from . import nuclei
    from .models import NucleiCount
    from .tiffview import describe

    info = describe(attachment.file.path)
    exact_calibration(info, attachment)
    if not 0 <= channel < info["c"]:
        raise nuclei.CountError("Unknown channel.")
    points = nuclei.clean_points(points, info["width"], info["height"])
    plane = nuclei.project(attachment.file.path, slices, method, c=channel)
    slices = sorted({int(s) for s in slices})
    counted = sum(1 for p in points if not p["excluded"])
    excluded = len(points) - counted
    pixel = info.get("pixel_size_um")
    stem = Path(attachment.original_name).stem
    z_text = ", ".join(map(str, slices))
    meta = {
        "image": attachment.original_name, "image_sha256": attachment.sha256,
        "channel": info["channels"][channel], "slices merged": z_text,
        "z projection": nuclei.PROJECTIONS[method], "nuclei counted": counted,
        "cells excluded (cut by the edge)": excluded, "pixel size (um)": pixel if pixel else "unknown",
        "counted by": str(user), "date": timezone.localtime().strftime("%Y-%m-%d %H:%M"),
    }
    run = AnalysisRun.objects.create(
        experiment=experiment, workflow=AnalysisRun.Workflow.COUNT_NUCLEI, status=AnalysisRun.Status.FAILED,
        parameters={"slices": slices, "projection": method, "projection_name": nuclei.PROJECTIONS[method],
                    "channel": info["channels"][channel], "contrast_pct": [low_pct, high_pct],
                    "counted": counted, "excluded": excluded,
                    "membrane": membrane.original_name if membrane else "",
                    "rule": "manual count (Multi-point); cells cut by the edge marked excluded, not counted"},
        software=converters.software_versions(), notes=notes, started_by=user, started_at=timezone.now(),
    )
    log, saved = [], []
    kinds = AnalysisOutput.Kind
    try:
        with transaction.atomic(), tempfile.TemporaryDirectory() as tmp:
            files = [
                (f"{stem}_count.csv", nuclei.counts_csv(points, pixel, meta).encode("utf-8"), kinds.COUNT_TABLE,
                 Attachment.Category.ANALYSIS, f"Nuclei counting: {counted} nuclei, one row per point"),
                (f"{stem}_count.png", nuclei.counted_png(plane, points, low_pct, high_pct, pixel), kinds.COUNT_IMAGE,
                 Attachment.Category.IMAGE, f"Nuclei counting: {nuclei.PROJECTIONS[method]} of slices {z_text}, numbered points"),
            ]
            if counted:
                files.append((f"{stem}_count.roi", nuclei.multipoint_roi(points, f"{stem}_count"), kinds.COUNT_ROI,
                              Attachment.Category.ANALYSIS, f"Nuclei counting: {counted} points, opens in Fiji as a Multi-point"))
            for name, data, kind, category, text in files:
                path = Path(tmp) / name
                path.write_bytes(data)
                files_meta = {"bytes": len(data)}
                attachment_out = _save_attachment(experiment, user, path, name, category, f"{text} (analysis run #{run.pk})")
                saved.append(attachment_out.file.name)
                AnalysisOutput.objects.create(run=run, file=attachment_out, source=attachment, kind=kind,
                                              channel=info["channels"][channel], image_info=files_meta)
                log.append(f"wrote {name}")
            if save_projection:
                name = f"{stem}_{method}_z{'-'.join(map(str, slices))}.tif"
                path = Path(tmp) / name
                shape, dtype = nuclei.write_projection_tiff(path, plane, pixel, {
                    "z_projection": nuclei.PROJECTIONS[method], "slices": slices, "source_file": attachment.original_name,
                    "source_sha256": attachment.sha256, "pixel_size_um": [pixel, pixel, None], "analysis_run": run.pk})
                out = _save_attachment(experiment, user, path, name, Attachment.Category.PROCESSED,
                                       f"{nuclei.PROJECTIONS[method]} of slices {z_text} of {attachment.original_name} "
                                       f"(analysis run #{run.pk})")
                saved.append(out.file.name)
                AnalysisOutput.objects.create(run=run, file=out, source=attachment, kind=kinds.PROJECTION,
                                              channel=info["channels"][channel],
                                              image_info={"shape": shape, "axes": "YX", "dtype": dtype})
                log.append(f"wrote {name} {shape} {dtype}")
            count, _ = NucleiCount.objects.update_or_create(file=attachment, defaults={
                "experiment": experiment, "channel": channel, "membrane": membrane, "membrane_channel": membrane_channel,
                "slices": slices, "projection": method, "display": {"lo": low_pct, "hi": high_pct}, "points": points,
                "counted": counted, "excluded": excluded, "notes": notes, "run": run, "counted_by": user,
            })
            run.status = AnalysisRun.Status.SUCCESS
    except Exception as exc:
        log.append(f"FAILED: {exc}")
        _discard_files(saved)
        count = None
    run.inputs.set([attachment] + ([membrane] if membrane and membrane != attachment else []))
    run.input_info = {str(attachment.pk): {"name": attachment.original_name, "sha256": attachment.sha256,
                                           "z": info["z"], "pixel_size_um": [pixel, pixel, info.get("z_step_um")]}}
    run.finished_at = timezone.now()
    run.log = "\n".join(log)
    run.save()
    if count and add_entry:
        write_count_entry(run, count, info)
    return count, run


def write_count_entry(run, count, info):
    """A 'Result (measured)' notebook entry with the count and the PNG attached."""
    from . import nuclei
    outputs = list(run.outputs.select_related("file"))
    files = "".join(f"<li>{escape(o.file.original_name)}</li>" for o in outputs)
    html = (
        f"<p><strong>Nuclei counting</strong> (analysis run #{run.pk})</p>"
        f"<p><strong>{count.counted} nuclei</strong> counted on {escape(count.file.original_name)}"
        f" ({escape(info['channels'][count.channel])}).</p>"
        "<table><tbody>"
        f"<tr><td>Slices merged</td><td>{', '.join(map(str, count.slices))} (of {info['z']})</td></tr>"
        f"<tr><td>Z projection</td><td>{nuclei.PROJECTIONS[count.projection]}</td></tr>"
        f"<tr><td>Cells excluded (cut by the edge)</td><td>{count.excluded}</td></tr>"
        f"<tr><td>Membrane image looked at</td><td>{escape(count.membrane.original_name) if count.membrane else 'none'}</td></tr>"
        "</tbody></table>"
        f"<p>Files (Files tab, nuclei counting):</p><ul>{files}</ul>"
    )
    if run.notes:
        html += f"<p>Notes: {escape(run.notes)}</p>"
    entry = Entry.objects.create(experiment=run.experiment, entry_type=Entry.EntryType.RESULT, content=sanitize(html),
                                 author=run.started_by, occurred_at=run.started_at)
    Attachment.objects.filter(pk__in=[o.file_id for o in outputs]).update(entry=entry)
    run.entry = entry
    run.save(update_fields=["entry"])
    return entry
