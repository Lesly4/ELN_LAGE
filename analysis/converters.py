"""Image conversions used by analysis runs. Pure Python, no Django here.

ND2 -> TIFF reproduces the manual NIS-Elements export used in the lab:

    File > Save/Export to TIFF files
      - Standard TIFF, stored as multipage TIFF
      - keep original channel combination      -> one multipage file per image
      - mono image for each channel            -> one file per channel
      - keep bit depth, LUTs: none             -> pixel values are NOT rescaled,
                                                  no colour table (grayscale)

Libraries:
  nd2       (BSD-3, Talley Lambert) reads Nikon .nd2 files without NIS-Elements.
  tifffile  (BSD-3, Christoph Gohlke) writes TIFF / ImageJ hyperstacks.

The TIFFs are written as ImageJ hyperstacks (axes TZCYX), so Fiji opens them
with the right number of channels and slices and the pixel size in µm.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform

import numpy as np

# Order of the axes in an ImageJ hyperstack. S = RGB samples (colour cameras).
IMAGEJ_ORDER = "TZCYXS"
# Pixel types ImageJ understands. Others are written as plain TIFF.
IMAGEJ_DTYPES = {np.dtype("uint8"), np.dtype("uint16"), np.dtype("float32")}


class ConversionError(Exception):
    """A problem the researcher can understand (wrong file, unsupported layout...)."""


@dataclass
class ImageData:
    """One image file read into memory, in a reader-independent form."""

    array: np.ndarray            # the pixels
    axes: str                    # one letter per array dimension, e.g. "PZCYX"
    channel_names: list[str]     # one name per C index ("" if unknown)
    pixel_size_um: tuple         # (x, y, z) in micrometres; None when unknown
    info: dict = field(default_factory=dict)  # extra metadata kept for provenance


@dataclass
class OutputFile:
    path: Path
    kind: str                    # "multipage" or "channel"
    channel: str = ""
    position: int | None = None
    shape: tuple = ()
    axes: str = ""
    dtype: str = ""


def software_versions():
    """Versions of everything that touched the pixels (for reproducibility)."""
    versions = {"python": platform.python_version()}
    for package in ("nd2", "tifffile", "numpy"):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:  # pragma: no cover - only if not installed
            versions[package] = "not installed"
    return versions


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def read_nd2(path) -> ImageData:
    """Read a Nikon .nd2 file. Raises ConversionError for files it cannot use."""
    import nd2  # imported here so the rest of the ELN works even without it

    path = str(path)
    if not nd2.is_supported_file(path):
        raise ConversionError("This is not a Nikon .nd2 file (or it is damaged).")
    try:
        with nd2.ND2File(path) as f:
            sizes = dict(f.sizes)
            array = f.asarray()
            axes = "".join(sizes.keys())
            channel_names = []
            if f.metadata and f.metadata.channels:
                channel_names = [ch.channel.name or "" for ch in f.metadata.channels]
            vs = f.voxel_size()
            pixel_size = (vs.x, vs.y, vs.z)
            attrs = f.attributes
            info = {
                "sizes": sizes,
                "dtype": str(f.dtype),
                "bits_significant": getattr(attrs, "bitsPerComponentSignificant", None),
                "is_rgb": bool(f.is_rgb),
                "nd2_version": ".".join(str(v) for v in f.version),
            }
            try:  # objective and microscope, when NIS-Elements recorded them
                ch0 = f.metadata.channels[0]
                info["objective"] = ch0.microscope.objectiveName
                info["objective_magnification"] = ch0.microscope.objectiveMagnification
                info["numerical_aperture"] = ch0.microscope.objectiveNumericalAperture
            except (AttributeError, IndexError, TypeError):
                pass
    except ConversionError:
        raise
    except Exception as exc:  # the library's own errors -> readable message
        raise ConversionError(f"The .nd2 file could not be read: {exc}") from exc
    return ImageData(array, axes, channel_names, pixel_size, info)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _safe(text):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_") or "x"


def _to_imagej_order(array, axes):
    """Reorder the dimensions to TZCYX(S). Returns (array, axes)."""
    unknown = set(axes) - set(IMAGEJ_ORDER)
    if unknown:
        raise ConversionError(
            f"Unsupported dimension(s) {', '.join(sorted(unknown))} in this file "
            f"(found {axes}). Please report it so the converter can be extended."
        )
    target = "".join(a for a in IMAGEJ_ORDER if a in axes)
    return np.transpose(array, [axes.index(a) for a in target]), target


def _write(path, array, axes, pixel_size_um, description):
    import tifffile

    x, y, z = pixel_size_um or (None, None, None)
    kwargs = {}
    if array.dtype in IMAGEJ_DTYPES:
        metadata = {"axes": axes, "mode": "grayscale", "Info": description}
        if x and y:
            kwargs["resolution"] = (1.0 / x, 1.0 / y)
            metadata["unit"] = "um"
        if z and "Z" in axes:
            metadata["spacing"] = z
        tifffile.imwrite(path, array, imagej=True, metadata=metadata, photometric="minisblack"
                         if "S" not in axes else "rgb", **kwargs)
    else:
        # e.g. int16 or uint32: ImageJ cannot store these, keep the values anyway.
        tifffile.imwrite(path, array, metadata={"axes": axes}, description=description)


def nd2_to_tiff(image: ImageData, out_dir, stem, multipage=True, per_channel=True):
    """Write the TIFF files for one image. Returns a list of OutputFile.

    Pixel values are copied as they are (same type, same bit depth).
    A multi-point acquisition (axis P) gives one set of files per position.
    """
    if not (multipage or per_channel):
        raise ConversionError("Choose at least one kind of output.")
    out_dir = Path(out_dir)
    stem = _safe(stem)
    array, axes = image.array, image.axes

    positions = [(None, array, axes)]
    if "P" in axes:
        p = axes.index("P")
        rest = axes.replace("P", "")
        positions = [(i, np.take(array, i, axis=p), rest) for i in range(array.shape[p])]

    outputs = []
    for position, data, data_axes in positions:
        data, data_axes = _to_imagej_order(data, data_axes)
        tag = f"_P{position + 1:02d}" if position is not None else ""
        # The exact pixel size of the .nd2 (x, y, z in µm, full float precision) is kept in the
        # description too: the TIFF resolution tag is a fraction and the viewer must not depend on it.
        source = {"source": stem, "position": position, "channels": image.channel_names,
                  "pixel_size_um": list(image.pixel_size_um) if image.pixel_size_um else None,
                  "converted_by": "ELN LAGE nd2_to_tiff", "software": software_versions()}

        if multipage:
            path = out_dir / f"{stem}{tag}.tif"
            _write(path, data, data_axes, image.pixel_size_um, json.dumps(source))
            outputs.append(OutputFile(path, "multipage", "", position, data.shape, data_axes, str(data.dtype)))

        if per_channel:
            if "C" in data_axes:
                c = data_axes.index("C")
                channel_axes = data_axes.replace("C", "")
                n_channels = data.shape[c]
            else:  # a single-channel image: one "channel" file = the image itself
                c, channel_axes, n_channels = None, data_axes, 1
            for i in range(n_channels):
                name = image.channel_names[i] if i < len(image.channel_names) else ""
                label = f"C{i + 1}" + (f"-{_safe(name)}" if name else "")
                plane = np.take(data, i, axis=c) if c is not None else data
                path = out_dir / f"{stem}{tag}_{label}.tif"
                _write(path, plane, channel_axes, image.pixel_size_um,
                       json.dumps(dict(source, channel=name or f"C{i + 1}")))
                outputs.append(OutputFile(path, "channel", name or f"C{i + 1}", position,
                                          plane.shape, channel_axes, str(plane.dtype)))
    return outputs
