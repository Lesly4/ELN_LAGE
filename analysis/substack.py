"""Step 3 of the TNT workflow: keep only the slices above the substrate.

In Fiji this was done by hand (Image > Stacks > Delete Slice, from the last
slice down to the first substrate slice, then File > Save As > Tiff in
another folder). Here the kept slices 1 .. start-1 are written to a NEW TIFF;
the original file is never changed.

Pixel values, bit depth, channels, pixel size and z-step are copied as they
are. The exact calibration of the original .nd2 is written into the ImageJ
"Info" text, as the converter does (see converters.py).
"""

import json

import numpy as np
import tifffile

from .converters import IMAGEJ_DTYPES, ConversionError


def keep_first_slices(src, dst, keep, extra_info=None, pixel_size_um=None):
    """Write slices 1..keep of the TIFF `src` to `dst`. Returns (shape, axes, dtype)."""
    with tifffile.TiffFile(src) as tif:
        series = tif.series[0]
        axes = series.axes
        if "Z" not in axes:
            raise ConversionError(f"{src}: no Z axis, so there are no slices to remove.")
        total = series.shape[axes.index("Z")]
        if not 1 <= keep < total:
            raise ConversionError(f"Cannot keep {keep} of {total} slices: at least one slice must be removed and one kept.")
        meta = dict(tif.imagej_metadata or {})
        page = tif.pages[0]
        x_res = page.tags.get("XResolution")
        y_res = page.tags.get("YResolution")
        try:  # uncompressed TIFF (what the converter writes): read from disk, not all in RAM first
            data = tifffile.memmap(src, mode="r")
            if data.ndim != len(axes):
                data = series.asarray()
        except Exception:
            data = series.asarray()
        kept = np.ascontiguousarray(np.take(data, np.arange(keep), axis=axes.index("Z")))
        del data

    try:
        info = json.loads(meta.get("Info") or "{}")
        if not isinstance(info, dict):
            info = {"previous_info": info}
    except ValueError:
        info = {"previous_info": meta.get("Info")}
    if pixel_size_um and not info.get("pixel_size_um"):
        info["pixel_size_um"] = list(pixel_size_um)
    info.update(extra_info or {})
    description = json.dumps(info)

    if kept.dtype in IMAGEJ_DTYPES:
        metadata = {"axes": axes, "mode": "grayscale", "Info": description}
        for key in ("unit", "spacing"):
            if meta.get(key) is not None:
                metadata[key] = meta[key]
        kwargs = {}
        if x_res and y_res:
            (xn, xd), (yn, yd) = x_res.value, y_res.value
            if xd and yd:
                kwargs["resolution"] = (xn / xd, yn / yd)
        tifffile.imwrite(dst, kept, imagej=True, metadata=metadata, photometric="minisblack", **kwargs)
    else:
        tifffile.imwrite(dst, kept, metadata={"axes": axes}, description=description)
    return list(kept.shape), axes, str(kept.dtype)
