"""Show TIFF images in the browser without downloading them.

Browsers cannot display scientific TIFFs (16-bit, z-stacks, several
channels). The server therefore reads ONE plane (or a max projection), maps
its values to 0-255 with a contrast window, and sends a PNG. Only the pages
needed are read from disk, so a 2 GB stack is not loaded to show one slice.

Works for the ImageJ hyperstacks written by the converter (axes TZCYX) and
for most other TIFFs: every axis before Y and X is treated as a "plane" axis;
Z, C and T get their own control, any other axis is shown as Z.

PNG, JPEG, BMP and WebP files are read with Pillow as one plane (grey or
colour). They have no z, no channels and no pixel size, so there is no
scale bar, and the viewer shows them with their own colours (contrast 0-100%).
"""

import io
import json

import numpy as np
import tifffile
from PIL import Image

# Colours used for the channel overlay, in channel order (R, G, B multipliers).
OVERLAY_COLORS = [(0, 1, 0), (1, 0, 1), (0, 0.6, 1), (1, 0.6, 0), (1, 1, 0), (1, 1, 1)]
COLOR_NAMES = ["green", "magenta", "blue", "orange", "yellow", "grey"]
MAX_SIDE = 4096  # hard upper limit for one rendered image


class ViewError(Exception):
    pass


TIFF_SUFFIXES = (".tif", ".tiff")


def _is_tiff(path):
    return str(path).lower().endswith(TIFF_SUFFIXES)


def _pil_array(path):
    """An ordinary picture as a numpy array: (H, W) grey or (H, W, 3) colour."""
    try:
        with Image.open(path) as im:
            im.seek(0)  # first frame of an animated GIF/WebP
            if im.mode in ("I;16", "I;16B", "I;16L", "I", "F", "L"):
                return np.asarray(im)
            if im.mode in ("LA", "1"):
                return np.asarray(im.convert("L"))
            return np.asarray(im.convert("RGB"))  # RGB, RGBA (alpha dropped), palette, CMYK, ...
    except Exception as exc:
        raise ViewError(f"This image cannot be read: {exc}") from exc


def _describe_picture(path):
    a = _pil_array(path)
    rgb = a.ndim == 3
    return {
        "axes": "YXS" if rgb else "YX", "shape": list(a.shape), "dtype": str(a.dtype),
        "z": 1, "c": 1, "t": 1, "rgb": rgb, "height": int(a.shape[0]), "width": int(a.shape[1]),
        "channels": ["RGB" if rgb else "Grey"], "colors": ["grey"],
        "pixel_size_um": None, "z_step_um": None,
        "default_contrast": [0, 100],  # show the picture as it is
    }


def _layout(series):
    """Split the series axes into plane axes (before Y X) and image axes."""
    axes, shape = series.axes, series.shape
    if "Y" not in axes or "X" not in axes:
        raise ViewError(f"No Y/X image axes in this TIFF (axes {axes}).")
    first = axes.index("Y")
    if axes[first:] not in ("YX", "YXS"):
        raise ViewError(f"Unsupported layout {axes}.")
    return axes[:first], shape[:first], axes[first:], shape[first:]


def _channel_names(tif, n):
    names = []
    meta = tif.imagej_metadata or {}
    try:  # the converter writes its own description as JSON in "Info"
        info = json.loads(meta.get("Info", "") or "{}")
        if info.get("channel"):
            names = [info["channel"]]
        elif info.get("channels"):
            names = list(info["channels"])
    except (TypeError, ValueError):
        pass
    if len(names) != n:
        names = [f"C{i + 1}" for i in range(n)]
    return names


def describe(path):
    """Dimensions and metadata for the viewer controls (JSON-friendly)."""
    if not _is_tiff(path):
        return _describe_picture(path)
    try:
        with tifffile.TiffFile(path) as tif:
            series = tif.series[0]
            plane_axes, plane_shape, img_axes, img_shape = _layout(series)
            sizes = dict(zip(plane_axes, plane_shape))
            n_channels = sizes.get("C", 1)
            pixel_size = None
            tag = tif.pages[0].tags.get("XResolution")
            unit = (tif.imagej_metadata or {}).get("unit", "")
            if tag and unit in ("um", "micron", "\\u00B5m", "µm"):
                num, den = tag.value
                if num:
                    pixel_size = den / num
            return {
                "axes": series.axes,
                "shape": list(series.shape),
                "dtype": str(series.dtype),
                "z": int(np.prod([n for a, n in sizes.items() if a not in "CT"]) or 1),
                "c": int(n_channels),
                "t": int(sizes.get("T", 1)),
                "rgb": img_axes == "YXS",
                "height": int(img_shape[0]),
                "width": int(img_shape[1]),
                "channels": _channel_names(tif, n_channels),
                "colors": [COLOR_NAMES[i % len(COLOR_NAMES)] for i in range(n_channels)],
                "pixel_size_um": pixel_size,
                "z_step_um": (tif.imagej_metadata or {}).get("spacing"),
                "default_contrast": [0.1, 99.9],
            }
    except ViewError:
        raise
    except Exception as exc:
        raise ViewError(f"This TIFF cannot be read: {exc}") from exc


def _page_index(plane_axes, plane_shape, z, c, t):
    """Index of the page holding plane (z, c, t). Unknown axes share the z index."""
    other = [(a, n) for a, n in zip(plane_axes, plane_shape) if a not in "CT"]
    other_index = np.unravel_index(z, [n for _, n in other]) if other else ()
    wanted = []
    k = 0
    for a, n in zip(plane_axes, plane_shape):
        if a == "C":
            wanted.append(c)
        elif a == "T":
            wanted.append(t)
        else:
            wanted.append(int(other_index[k]))
            k += 1
    return int(np.ravel_multi_index(wanted, plane_shape)) if plane_shape else 0


def read_plane(path, z=0, c=0, t=0, project=False):
    """One 2-D plane (or the max projection over z) as a numpy array."""
    if not _is_tiff(path):
        return _pil_array(path)
    with tifffile.TiffFile(path) as tif:
        series = tif.series[0]
        plane_axes, plane_shape, _, _ = _layout(series)
        info_z = int(np.prod([n for a, n in zip(plane_axes, plane_shape) if a not in "CT"]) or 1)
        zs = range(info_z) if project else [min(max(z, 0), info_z - 1)]
        sizes = dict(zip(plane_axes, plane_shape))
        c = min(max(c, 0), sizes.get("C", 1) - 1)
        t = min(max(t, 0), sizes.get("T", 1) - 1)
        one_page_per_plane = len(series.pages) == int(np.prod(plane_shape or (1,)))
        whole = None if one_page_per_plane else series.asarray()  # rare layouts: read all once
        result = None
        for zi in zs:
            key = _page_index(plane_axes, plane_shape, zi, c, t)
            if whole is not None:
                plane = whole.reshape((-1,) + whole.shape[len(plane_shape):])[key]
            else:
                plane = tif.asarray(key=key, series=0) if plane_shape else series.asarray()
            result = plane if result is None else np.maximum(result, plane)
        return result


def scale(plane, low_pct=0.1, high_pct=99.9):
    """Map values to 0..1 between two percentiles (auto contrast)."""
    data = plane.astype(np.float32)
    sample = data[:: max(1, data.shape[0] // 512), :: max(1, data.shape[1] // 512)]
    lo, hi = np.percentile(sample, [low_pct, high_pct])
    if hi <= lo:
        hi = lo + 1
    return np.clip((data - lo) / (hi - lo), 0, 1), float(lo), float(hi)


def render_png(path, z=0, t=0, channel="all", project=False, low_pct=None, high_pct=None, max_side=1600):
    """PNG bytes of the requested view, and the contrast limits used.
    Without low_pct/high_pct, the file's default is used (auto for TIFF, as-is for pictures)."""
    info = describe(path)
    default_lo, default_hi = info["default_contrast"]
    low_pct = default_lo if low_pct is None else low_pct
    high_pct = default_hi if high_pct is None else high_pct
    limits = []
    if not _is_tiff(path) and info["dtype"] == "uint8":
        # Ordinary 8-bit picture: black/white points are a share of 0-255, so the
        # default 0-100 % shows it exactly as it is (no stretching, colours kept).
        lo, hi = 255 * low_pct / 100, max(255 * high_pct / 100, 255 * low_pct / 100 + 1)
        plane = read_plane(path).astype(np.float32)
        image = (np.clip((plane - lo) / (hi - lo), 0, 1) * 255).astype(np.uint8)
        limits.append([lo, hi])
    elif info["rgb"]:
        plane = read_plane(path, z, 0, t, project)[..., :3]
        # One contrast window for the three colours together, so colours are not shifted.
        _, lo, hi = scale(plane.reshape(plane.shape[0], -1), low_pct, high_pct)
        image = (np.clip((plane.astype(np.float32) - lo) / max(hi - lo, 1e-9), 0, 1) * 255).astype(np.uint8)
        limits.append([lo, hi])
    elif channel == "all" and info["c"] > 1:
        canvas = np.zeros((info["height"], info["width"], 3), np.float32)
        for ci in range(info["c"]):
            norm, lo, hi = scale(read_plane(path, z, ci, t, project), low_pct, high_pct)
            limits.append([lo, hi])
            canvas += norm[..., None] * np.array(OVERLAY_COLORS[ci % len(OVERLAY_COLORS)], np.float32)
        image = (np.clip(canvas, 0, 1) * 255).astype(np.uint8)
    else:
        ci = 0 if channel == "all" else int(channel)
        norm, lo, hi = scale(read_plane(path, z, ci, t, project), low_pct, high_pct)
        limits.append([lo, hi])
        image = (norm * 255).astype(np.uint8)
    pil = Image.fromarray(image)
    side = min(max_side or MAX_SIDE, MAX_SIDE)
    if max(pil.size) > side:  # smaller image = faster on a slow network
        pil.thumbnail((side, side), Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    pil.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue(), limits
