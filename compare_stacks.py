"""Compare the pixels of TIFF stacks made by the substrate tool (run from the ELN_LAGE folder).

    python compare_stacks.py 56 57 58 --source 38

Prints, for each attachment id: shape, dtype, and whether its pixels equal
(1) the first file given and (2) the first slices of the source file.
Reads only; changes nothing.
"""
import argparse
import os
import sys

import django
import numpy as np
import tifffile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from experiments.models import Attachment  # noqa: E402


def load(att):
    with tifffile.TiffFile(att.file.path) as tif:
        return tif.series[0].asarray(out="memmap"), tif.series[0].axes


parser = argparse.ArgumentParser()
parser.add_argument("ids", type=int, nargs="+")
parser.add_argument("--source", type=int)
args = parser.parse_args()

first = None
source = None
if args.source:
    s = Attachment.objects.get(pk=args.source)
    source, saxes = load(s)
    print(f"source #{s.pk} {s.original_name}: {saxes} {source.shape} {source.dtype}")
for pk in args.ids:
    a = Attachment.objects.get(pk=pk)
    arr, axes = load(a)
    line = f"#{pk} {a.original_name}: {axes} {arr.shape} {arr.dtype}"
    if first is None:
        first = arr
    else:
        line += f" | same pixels as #{args.ids[0]}: {arr.shape == first.shape and np.array_equal(arr, first)}"
    if source is not None:
        n = arr.shape[0]
        line += f" | equal to source slices 1-{n}: {np.array_equal(arr, source[:n])}"
        line += f" | equal to source slices 2-{n + 1}: {np.array_equal(arr, source[1:n + 1])}"
    print(line)
