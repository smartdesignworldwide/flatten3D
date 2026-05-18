#!/usr/bin/env python3
"""
test_color_api.py

Diagnostic: figure out which XCAFDoc_ColorTool.GetColor overload actually
works in this pythonocc installation, and whether colors are stored per-label
or per-shape in our STEP file.
"""

import sys

from OCC.Core.STEPCAFControl import STEPCAFControl_Reader
from OCC.Core.TDocStd import TDocStd_Document
from OCC.Core.XCAFApp import XCAFApp_Application
from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool
from OCC.Core.TDF import TDF_LabelSequence, TDF_Label
from OCC.Core.Quantity import Quantity_Color, Quantity_ColorRGBA
from OCC.Core.IFSelect import IFSelect_RetDone

# ---- probe the XCAFDoc_ColorType enum ----
try:
    from OCC.Core.XCAFDoc import XCAFDoc_ColorSurf, XCAFDoc_ColorGen, XCAFDoc_ColorCurv
    print(f"Direct import: XCAFDoc_ColorSurf={XCAFDoc_ColorSurf!r}  type={type(XCAFDoc_ColorSurf).__name__}")
    CTYPES_DIRECT = [XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_ColorCurv]
except ImportError as e:
    print(f"Direct import failed: {e}")
    CTYPES_DIRECT = []

try:
    from OCC.Core.XCAFDoc import XCAFDoc_ColorType
    surf = XCAFDoc_ColorType.XCAFDoc_ColorSurf
    print(f"Enum class: XCAFDoc_ColorType.XCAFDoc_ColorSurf={surf!r}  type={type(surf).__name__}")
    CTYPES_ENUM = [XCAFDoc_ColorType.XCAFDoc_ColorGen,
                   XCAFDoc_ColorType.XCAFDoc_ColorSurf,
                   XCAFDoc_ColorType.XCAFDoc_ColorCurv]
except Exception as e:
    print(f"Enum class import failed: {e}")
    CTYPES_ENUM = []

CTYPES_INT = [0, 1, 2]  # raw integers


# ---- read STEP ----
input_step = "./data/Mixer_Satellite_Dante_Mech1.step"

app = XCAFApp_Application.GetApplication()
doc = TDocStd_Document("MDTV-XCAF")
app.NewDocument("MDTV-XCAF", doc)

reader = STEPCAFControl_Reader()
reader.SetColorMode(True)
status = reader.ReadFile(input_step)
if status != IFSelect_RetDone:
    sys.exit(f"Read failed: {status}")
reader.Transfer(doc)
print("STEP read OK.")

shape_tool = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
color_tool  = XCAFDoc_DocumentTool.ColorTool(doc.Main())
print(f"color_tool type: {type(color_tool).__name__}")

# ---- collect ALL labels ----
all_labels = TDF_LabelSequence()
shape_tool.GetShapes(all_labels)
print(f"\nTotal shape labels: {all_labels.Length()}")

# ---- probe GetColor on first few labels ----
print("\n--- Probing GetColor overloads on shape labels ---")
for i in range(1, min(all_labels.Length() + 1, 6)):
    label = all_labels.Value(i)
    shape = shape_tool.GetShape(label)
    print(f"\nLabel {i}: IsAssembly={shape_tool.IsAssembly(label)}"
          f"  IsSimpleShape={shape_tool.IsSimpleShape(label)}"
          f"  IsReference={shape_tool.IsReference(label)}")

    # 2-arg with Quantity_Color
    try:
        c = Quantity_Color()
        r = color_tool.GetColor(label, c)
        print(f"  GetColor(label, Quantity_Color)            -> {r}  color={c.Name() if r else 'n/a'}")
    except Exception as e:
        print(f"  GetColor(label, Quantity_Color)            -> ERROR: {e}")

    # 2-arg with Quantity_ColorRGBA
    try:
        c = Quantity_ColorRGBA()
        r = color_tool.GetColor(label, c)
        print(f"  GetColor(label, Quantity_ColorRGBA)        -> {r}")
    except Exception as e:
        print(f"  GetColor(label, Quantity_ColorRGBA)        -> ERROR: {e}")

    # 3-arg with direct-import enum
    for ctype in CTYPES_DIRECT[:1]:  # just try first one
        try:
            c = Quantity_Color()
            r = color_tool.GetColor(label, ctype, c)
            print(f"  GetColor(label, direct_enum, Color)        -> {r}  color={c.Name() if r else 'n/a'}")
        except Exception as e:
            print(f"  GetColor(label, direct_enum, Color)        -> ERROR: {e}")

    # 3-arg with integer
    for ctype in CTYPES_INT[:1]:  # just try 0
        try:
            c = Quantity_Color()
            r = color_tool.GetColor(label, ctype, c)
            print(f"  GetColor(label, int({ctype}), Color)           -> {r}  color={c.Name() if r else 'n/a'}")
        except Exception as e:
            print(f"  GetColor(label, int({ctype}), Color)           -> ERROR: {e}")

    # 3-arg shape-based with integer
    try:
        c = Quantity_Color()
        r = color_tool.GetColor(shape, 1, c)
        print(f"  GetColor(shape, int(1), Color)             -> {r}  color={c.Name() if r else 'n/a'}")
    except Exception as e:
        print(f"  GetColor(shape, int(1), Color)             -> ERROR: {e}")

# ---- check which labels actually HAVE a color ----
print("\n--- Scanning all labels for any color ---")
found_colors = 0
for i in range(1, all_labels.Length() + 1):
    label = all_labels.Value(i)
    for ctype in CTYPES_INT:
        try:
            c = Quantity_Color()
            if color_tool.GetColor(label, ctype, c):
                print(f"  Label {i} (ctype={ctype}): color={c.Name()}")
                found_colors += 1
                break
        except Exception:
            break  # if int doesn't work, stop trying

if found_colors == 0:
    print("  No colors found via label+int approach.")

# ---- try IsSet ----
print("\n--- Checking IsSet on labels ---")
for i in range(1, min(all_labels.Length() + 1, 6)):
    label = all_labels.Value(i)
    for ctype in CTYPES_INT:
        try:
            r = color_tool.IsSet(label, ctype)
            if r:
                print(f"  Label {i} IsSet(label, {ctype}) = {r}")
        except Exception as e:
            print(f"  Label {i} IsSet(label, {ctype}) ERROR: {e}")
            break
