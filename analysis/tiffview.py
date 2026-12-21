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
            z_step = (tif.imagej_metadata or {}).get("spacing")
            source = "tiff"
            exact = _exact_pixel_size(tif)  # written by our converter: the .nd2 values, not rounded
            if exact:
                if exact[0]:
                    pixel_size = float(exact[0])
                if len(exact) > 2 and exact[2]:
                    z_step = float(exact[2])
                source = "nd2"
            return {
                "pixel_size_source": source if pixel_size else None,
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
                "z_step_um": z_step,
                "default_contrast": [0.1, 99.9],
            }
    except ViewError:
        raise
    except Exception as exc:
        raise ViewError(f"This TIFF cannot be read: {exc}") from exc


def _exact_pixel_size(tif):
    """[x, y, z] in µm stored by the ELN converter in the ImageJ "Info" text, or None."""
    text = (tif.imagej_metadata or {}).get("Info")
    if not text:
        return None
    try:
        values = json.loads(text).get("pixel_size_um")
    except (ValueError, AttributeError):
        return None
    return values if isinstance(values, list) and values else None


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


def render_image(path, z=0, t=0, channel="all", project=False, low_pct=None, high_pct=None, max_side=1600):
    """PIL image of the requested view, and the contrast limits used.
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
    return pil, limits


def render_png(path, z=0, t=0, channel="all", project=False, low_pct=None, high_pct=None, max_side=1600):
    """PNG bytes of the requested view, and the contrast limits used."""
    pil, limits = render_image(path, z, t, channel, project, low_pct, high_pct, max_side)
    buffer = io.BytesIO()
    pil.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue(), limits


def nice_length(target_um):
    """A round scale-bar length (1, 2 or 5 x 10^n µm) close to target_um."""
    exponent = 10 ** np.floor(np.log10(target_um))
    for step in (5, 2, 1):
        if step * exponent <= target_um:
            return float(step * exponent)
    return float(exponent)


# Fonts that have the µ sign (Pillow's built-in font does not). The first one found is used.
LABEL_FONTS = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf", "arial.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial.ttf",
               "C:/Windows/Fonts/arial.ttf")


def _label_font(size):
    from PIL import ImageFont
    for name in LABEL_FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return None


def burn_scale_bar(pil, um_per_pixel):
    """Draw a white scale bar with its length in the bottom-right corner.
    Returns the bar length in µm. The bar is part of the picture, so it stays
    when the figure is copied or printed."""
    from PIL import ImageDraw, ImageFont
    pil = pil.convert("RGB") if pil.mode != "RGB" else pil
    w, h = pil.size
    length_um = nice_length(w * um_per_pixel / 5)
    bar_px = max(1, round(length_um / um_per_pixel))
    thick = max(3, h // 120)
    margin = max(8, w // 40)
    font, label = _label_font(max(12, h // 28)), f"{length_um:g} µm"
    if font is None:  # no font with the µ sign on this computer: write "um"
        font, label = ImageFont.load_default(size=max(12, h // 28)), f"{length_um:g} um"
    draw = ImageDraw.Draw(pil)
    tb = draw.textbbox((0, 0), label, font=font)
    x1, y1 = w - margin, h - margin
    x0 = x1 - bar_px
    draw.rectangle([x0 - 1, y1 - thick - 1, x1 + 1, y1 + 1], fill=(0, 0, 0))  # thin outline: visible on white too
    draw.rectangle([x0, y1 - thick, x1, y1], fill=(255, 255, 255))
    tx = x0 + (bar_px - (tb[2] - tb[0])) / 2
    ty = y1 - thick - (tb[3] - tb[1]) - max(4, h // 150) - tb[1]
    draw.text((tx, ty), label, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return pil, length_um


def snapshot(path, z=0, t=0, channel="all", project=False, low_pct=None, high_pct=None, max_side=2048):
    """The current view as a figure (PIL image) with a burned-in scale bar when
    the pixel size is known. Returns (image, info, limits, scale_bar_um)."""
    info = describe(path)
    pil, limits = render_image(path, z, t, channel, project, low_pct, high_pct, max_side)
    bar_um = None
    if info.get("pixel_size_um"):
        um_per_pixel = info["pixel_size_um"] * info["width"] / pil.size[0]
        pil, bar_um = burn_scale_bar(pil, um_per_pixel)
    return pil, info, limits, bar_um


# ---------------------------------------------------------------------------
# Side views (XZ and YZ), used to find where the substrate starts
# ---------------------------------------------------------------------------


def _z_profile(path, axis, pos, c=0, t=0):
    """The stack cut along one line: XZ (row `pos`) -> (Z, X); YZ (column `pos`) -> (Z, Y).
    Pages are read one by one (only one plane in memory at a time)."""
    info = describe(path)
    if info["rgb"] or info["z"] < 2:
        raise ViewError("This image has no z-stack: a side view needs several slices.")
    limit = info["height"] if axis == "xz" else info["width"]
    pos = min(max(int(pos), 0), limit - 1)
    if _is_tiff(path) and set(info["axes"]) <= set("TZCYX") and "Z" in info["axes"]:
        try:  # fast path: uncompressed TIFF (what the converter writes) mapped from disk
            data = tifffile.memmap(path, mode="r")
            if data.ndim == len(info["axes"]):
                index = tuple({"T": t, "C": c, "Z": slice(None), "Y": pos if axis == "xz" else slice(None),
                               "X": pos if axis == "yz" else slice(None)}[a] for a in info["axes"])
                return np.array(data[index]), info
        except Exception:
            pass  # compressed or unusual file: read page by page below
    rows = []
    for z in range(info["z"]):
        plane = read_plane(path, z=z, c=c, t=t)
        rows.append(np.array(plane[pos, :] if axis == "xz" else plane[:, pos]))
    return np.stack(rows), info


def side_view_png(path, axis="xz", pos=0, c=0, t=0, low_pct=0.1, high_pct=99.9, max_side=1600):
    """PNG of a side view, with z stretched to its real proportion
    (z-step / pixel size) so the stack is not flattened. Slice 1 is at the top
    (XZ) or on the left (YZ), as in the stack. c="all" gives the colour overlay
    of all channels (same colours as the top view). Returns (png, z_scale)."""
    info = describe(path)
    if c == "all" and info["c"] > 1:
        canvas = None
        for ci in range(info["c"]):
            profile, info = _z_profile(path, axis, pos, ci, t)
            norm, _, _ = scale(profile, low_pct, high_pct)
            layer = norm[..., None] * np.array(OVERLAY_COLORS[ci % len(OVERLAY_COLORS)], np.float32)
            canvas = layer if canvas is None else canvas + layer
        image = Image.fromarray((np.clip(canvas, 0, 1) * 255).astype(np.uint8))
    else:
        profile, info = _z_profile(path, axis, pos, 0 if c == "all" else int(c), t)
        norm, _, _ = scale(profile, low_pct, high_pct)
        image = Image.fromarray((norm * 255).astype(np.uint8))  # (Z, N): one row per slice
    n = profile.shape[1]
    shrink = min(1.0, max_side / n)
    z_scale = 1.0
    if info.get("z_step_um") and info.get("pixel_size_um"):
        z_scale = min(max(float(info["z_step_um"]) / info["pixel_size_um"], 1.0), 40.0)
    width, height = max(1, round(n * shrink)), max(info["z"], round(info["z"] * z_scale * shrink))
    image = image.resize((width, height), Image.Resampling.NEAREST)  # NEAREST: slices stay sharp bands
    if axis == "yz":
        image = image.transpose(Image.Transpose.TRANSPOSE)  # Y down, Z to the right
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue(), z_scale


def pixel_values(path, x, y, z=0, t=0, project=False):
    """Raw value(s) of one pixel, one per channel (3 for RGB pictures).
    Used by "Under the cursor" in the image details of the viewer."""
    info = describe(path)
    x = min(max(int(x), 0), info["width"] - 1)
    y = min(max(int(y), 0), info["height"] - 1)
    z = min(max(int(z), 0), info["z"] - 1)
    if info["rgb"] or not _is_tiff(path):
        value = read_plane(path)[y, x]
        values = np.atleast_1d(value)[:3].tolist()
    elif not project and set(info["axes"]) <= set("TZCYX"):
        values = None
        try:  # fast path: uncompressed TIFF read straight from disk
            data = tifffile.memmap(path, mode="r")
            if data.ndim == len(info["axes"]):
                index = tuple({"T": t, "C": slice(None), "Z": z, "Y": y, "X": x}[a] for a in info["axes"])
                values = np.atleast_1d(np.array(data[index])).tolist()
        except Exception:
            values = None
        if values is None:
            values = [read_plane(path, z=z, c=ci, t=t)[y, x].item() for ci in range(info["c"])]
    else:
        values = [read_plane(path, z=z, c=ci, t=t, project=project)[y, x].item() for ci in range(info["c"])]
    return {"x": x, "y": y, "z": z, "values": [v if isinstance(v, int) else float(v) for v in values]}


def z_intensity(path, c=0, t=0):
    """Mean intensity of each slice (whole plane) for one channel.
    The substrate often shows as a rise of the membrane signal near the glass."""
    info = describe(path)
    if info["rgb"] or info["z"] < 2:
        raise ViewError("This image has no z-stack.")
    if _is_tiff(path) and set(info["axes"]) <= set("TZCYX") and "Z" in info["axes"]:
        try:
            data = tifffile.memmap(path, mode="r")
            if data.ndim == len(info["axes"]):
                index = tuple({"T": t, "C": c, "Z": slice(None), "Y": slice(None), "X": slice(None)}[a] for a in info["axes"])
                stack = data[index]
                return [float(stack[z].mean(dtype=np.float64)) for z in range(stack.shape[0])]
        except Exception:
            pass
    return [float(read_plane(path, z=z, c=c, t=t).mean(dtype=np.float64)) for z in range(info["z"])]
