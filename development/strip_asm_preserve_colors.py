#!/usr/bin/env python3
"""
strip_asm_preserve_colors.py

Like test_strip_asm.py, but preserves per-shape colors from the original STEP file.

Key findings about this pythonocc build:
  - XCAFDoc_ColorTool.GetColor(TDF_Label, ...) is broken (SWIG overload resolution bug)
  - XCAFDoc_ColorTool.GetColor(TopoDS_Shape, int, Quantity_Color) WORKS
  - Colors are stored against unlocated canonical shapes in the XDE color table
  - Must follow component reference labels explicitly to accumulate placements correctly

Strategy:
  - Read via STEPCAFControl_Reader into XDE doc
  - Walk XDE label tree: assembly → component refs (with placement) → referred shapes (leaf)
  - Color lookup via GetColor(shape_tool.GetShape(leaf_label), int, color) — unlocated shape
  - Bake accumulated transforms into geometry
  - Write flat XDE STEP with colors via SetColor(shape, color, int)
"""

import os

print("Script started, importing OCC...")

from OCC.Core.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCC.Core.TDocStd import TDocStd_Document
from OCC.Core.XCAFApp import XCAFApp_Application
from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool
from OCC.Core.TDF import TDF_Label, TDF_LabelSequence
from OCC.Core.Quantity import Quantity_Color
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.Interface import Interface_Static
from OCC.Core.TopAbs import TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE
from OCC.Core.TopExp import TopExp_Explorer
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_Transform

print("Imports done.")

# Integer values for XCAFDoc_ColorType (label-based GetColor is broken in this build;
# shape-based GetColor with plain int works fine)
_CTYPE_SURF = 1   # XCAFDoc_ColorSurf
_CTYPE_GEN  = 0   # XCAFDoc_ColorGen
_CTYPE_CURV = 2   # XCAFDoc_ColorCurv


# ---------------------------------------------------------------------------
# Step 1: Read STEP file into XDE document
# ---------------------------------------------------------------------------

def read_step_xde(path: str):
    app = XCAFApp_Application.GetApplication()
    doc = TDocStd_Document("MDTV-XCAF")
    app.NewDocument("MDTV-XCAF", doc)

    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    reader.SetNameMode(True)

    status = reader.ReadFile(path)
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed to read STEP file: {path!r} (status={status})")

    reader.Transfer(doc)
    return doc


# ---------------------------------------------------------------------------
# Step 2: Color lookup using shape-based GetColor (only working overload)
# ---------------------------------------------------------------------------

def get_canonical_color(label, shape_tool, color_tool):
    """
    Look up the color for a shape label.
    Uses GetColor(shape, int, color) — the only overload that works in this build.
    The shape from shape_tool.GetShape(label) is the unlocated canonical shape,
    which is what the XDE color table is keyed against.
    Returns a Quantity_Color or None.
    """
    shape = shape_tool.GetShape(label)
    color = Quantity_Color()
    for ctype in (_CTYPE_SURF, _CTYPE_GEN, _CTYPE_CURV):
        if color_tool.GetColor(shape, ctype, color):
            return color
    return None


# ---------------------------------------------------------------------------
# Step 3: Walk XDE label tree correctly
#
# XDE structure:
#   Assembly label
#     └── Component ref label  (has placement location, references a shape label)
#           └── → Referred label  (assembly or simple shape)
#
# shape_tool.GetComponents() returns component ref labels.
# shape_tool.GetReferredShape(ref_label, referred_label) gives the referred label.
# shape_tool.GetShape(ref_label).Location() gives the component placement.
# ---------------------------------------------------------------------------

def collect_leaves(label, shape_tool, color_tool, parent_loc, parent_color, leaves):
    """
    Recursively walk the XDE label tree.
    Accumulates placement transforms by following component references.
    Inherits color downward when a child has none of its own.
    Appends (unlocated_shape, accumulated_loc, color) for each leaf.
    """
    own_color = get_canonical_color(label, shape_tool, color_tool)
    color = own_color or parent_color

    if shape_tool.IsAssembly(label):
        components = TDF_LabelSequence()
        shape_tool.GetComponents(label, components, False)
        for i in range(1, components.Length() + 1):
            ref_label = components.Value(i)

            # The component ref shape carries the placement as its location
            ref_shape = shape_tool.GetShape(ref_label)
            ref_loc   = ref_shape.Location()
            combined  = parent_loc.Multiplied(ref_loc)

            # Color override on the reference itself (less common)
            ref_color = get_canonical_color(ref_label, shape_tool, color_tool) or color

            # Follow the reference to the actual shape/assembly label
            referred = TDF_Label()
            shape_tool.GetReferredShape(ref_label, referred)
            collect_leaves(referred, shape_tool, color_tool, combined, ref_color, leaves)

    else:
        # Simple shape — leaf geometry
        shape = shape_tool.GetShape(label)
        shape.Location(TopLoc_Location())   # strip any residual location
        leaves.append((shape, parent_loc, color))


# ---------------------------------------------------------------------------
# Step 4: Bake transforms into geometry
# ---------------------------------------------------------------------------

def bake_leaves(leaves):
    """
    For each (shape, location, color), apply the accumulated transform.
    Returns a list of (baked_shape, color).
    """
    result = []
    for shape, loc, color in leaves:
        trsf = loc.Transformation() if not loc.IsIdentity() else None

        for shape_type in (TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE):
            exp = TopExp_Explorer(shape, shape_type)
            found = False
            while exp.More():
                sub = exp.Current()
                if trsf is not None:
                    sub = BRepBuilderAPI_Transform(sub, trsf, True).Shape()
                sub.Location(TopLoc_Location())  # clear residual location
                result.append((sub, color))
                found = True
                exp.Next()
            if found:
                break  # don't double-add as both solid and face

    return result


# ---------------------------------------------------------------------------
# Step 5: Write flat STEP with colors
# ---------------------------------------------------------------------------

def write_flat_step_colored(baked, output_path: str):
    """
    Write baked (shape, color) pairs as a flat STEP AP214 file with colors.

    Color associations require shapes to be reachable as component labels within
    an XDE assembly hierarchy — the writer won't encode colors for bare free shapes.
    We use a single root assembly with each part as a component at identity location.
    This preserves the "flat" nature (no nested assemblies) while keeping the XDE
    structure that the writer needs to emit COLOUR_RGB entities linked to shapes.
    """
    app = XCAFApp_Application.GetApplication()
    out_doc = TDocStd_Document("MDTV-XCAF")
    app.NewDocument("MDTV-XCAF", out_doc)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool(out_doc.Main())
    color_tool  = XCAFDoc_DocumentTool.ColorTool(out_doc.Main())

    # Root assembly label — one level above the parts
    root_label = shape_tool.NewShape()

    identity = TopLoc_Location()
    colored_count = 0

    for shape, color in baked:
        # Register the shape as a standalone part definition
        part_label = shape_tool.AddShape(shape)

        # Add it as a component of the root assembly (identity placement)
        shape_tool.AddComponent(root_label, part_label, identity)

        if color is not None:
            # Shape-level color (Rhino, most viewers)
            try:
                color_tool.SetColor(part_label, color, _CTYPE_SURF)
            except TypeError:
                color_tool.SetColor(shape, color, _CTYPE_SURF)

            # Face-level color — Creo reads SURFACE_STYLE_FILL_AREA on individual
            # ADVANCED_FACE entities; setting color per-face ensures that link exists.
            exp = TopExp_Explorer(shape, TopAbs_FACE)
            while exp.More():
                face = exp.Current()
                color_tool.SetColor(face, color, _CTYPE_SURF)
                exp.Next()

            colored_count += 1

    shape_tool.UpdateAssemblies()
    print(f"  Shapes with color set: {colored_count} / {len(baked)}")

    # Force AP214 schema — required for COLOUR_RGB entities to be linked correctly
    Interface_Static.SetCVal("write.step.schema", "AP214IS")

    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.Transfer(out_doc)

    status = writer.Write(output_path)
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed to write STEP file: {output_path!r} (status={status})")

    # Verify color entities in output
    with open(output_path, 'r', errors='replace') as f:
        content = f.read()
    colour_count = content.count('COLOUR_RGB')
    print(f"  COLOUR_RGB entities in output file: {colour_count}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def strip_assembly_preserve_colors(input_path: str, output_path: str):
    print(f"Input : {input_path}")
    print(f"Output: {output_path}")

    # 1. Read
    print("\n[1/4] Reading STEP file (XDE / color-aware)...")
    doc = read_step_xde(input_path)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
    color_tool  = XCAFDoc_DocumentTool.ColorTool(doc.Main())
    print("  Done.")

    # 2. Collect leaves via XDE label tree
    print("\n[2/4] Walking XDE label tree...")
    free_labels = TDF_LabelSequence()
    shape_tool.GetFreeShapes(free_labels)
    print(f"  Top-level free shapes: {free_labels.Length()}")

    leaves = []
    for i in range(1, free_labels.Length() + 1):
        collect_leaves(
            free_labels.Value(i), shape_tool, color_tool,
            TopLoc_Location(), None, leaves
        )

    print(f"  Leaf shapes collected: {len(leaves)}")
    colored = sum(1 for _, _, c in leaves if c is not None)
    print(f"  Leaves with color: {colored} / {len(leaves)}")

    if not leaves:
        print("WARNING: No leaf shapes found.")
        return

    # 3. Bake transforms
    print("\n[3/4] Baking transforms into geometry...")
    baked = bake_leaves(leaves)
    print(f"  Geometry items: {len(baked)}")

    if not baked:
        print("WARNING: No geometry collected — output will be empty.")
        return

    # 4. Write
    print(f"\n[4/4] Writing flat colored STEP...")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    write_flat_step_colored(baked, output_path)
    print(f"Done. Wrote {len(baked)} items to: {output_path}")


if __name__ == "__main__":
    input_step  = "./data/Mixer_Satellite_Dante_Mech1.step"
    output_step = "./output/stripped_geometry_colored.step"

    strip_assembly_preserve_colors(input_step, output_step)
