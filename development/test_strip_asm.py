#!/usr/bin/env python3
"""
test_strip_asm.py

Experiment: read a STEP file, print the shape tree, then strip all assembly
structure and write a flat STEP containing only baked-in geometry.

Goal: the output STEP has no assembly entities — just shapes with transforms baked in.
"""

import os
import sys

print("Script started, importing OCC...")

from OCC.Core.STEPControl import STEPControl_Reader, STEPControl_Writer, STEPControl_AsIs
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.Interface import Interface_Static_SetCVal
from OCC.Core.TopoDS import TopoDS_Compound, TopoDS_Iterator
from OCC.Core.TopAbs import TopAbs_COMPOUND, TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE
from OCC.Core.TopExp import TopExp_Explorer
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCC.Core.gp import gp_Trsf

print("Imports done.")


# ---------------------------------------------------------------------------
# Step 1: Read STEP file
# ---------------------------------------------------------------------------

def read_step(path: str):
    reader = STEPControl_Reader()
    status = reader.ReadFile(path)
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed to read STEP file: {path!r} (status={status})")
    reader.TransferRoots()
    return reader.OneShape()


# ---------------------------------------------------------------------------
# Step 2: Print the shape tree
# ---------------------------------------------------------------------------

SHAPE_TYPE_NAMES = {
    0: "COMPOUND",
    1: "COMPSOLID",
    2: "SOLID",
    3: "SHELL",
    4: "FACE",
    5: "WIRE",
    6: "EDGE",
    7: "VERTEX",
    8: "SHAPE",
}

def print_shape_tree(shape, depth=0, max_depth=6):
    if depth > max_depth:
        return
    indent = "  " * depth
    stype = SHAPE_TYPE_NAMES.get(shape.ShapeType(), f"?{shape.ShapeType()}")
    loc = shape.Location()
    has_loc = not loc.IsIdentity()
    loc_str = "  [has transform]" if has_loc else ""
    print(f"{indent}{stype}{loc_str}")

    if shape.ShapeType() == TopAbs_COMPOUND:
        it = TopoDS_Iterator(shape)
        while it.More():
            print_shape_tree(it.Value(), depth + 1, max_depth)
            it.Next()


# ---------------------------------------------------------------------------
# Step 3: Collect leaves and bake transforms
# ---------------------------------------------------------------------------

def collect_leaves(shape, parent_loc, leaves):
    """
    Recursively walk the shape tree. Accumulate location transforms as we go.
    At non-compound leaves, record the shape + accumulated location.
    """
    # Combine parent location with this shape's own location
    loc = shape.Location()
    combined = parent_loc.Multiplied(loc)

    if shape.ShapeType() == TopAbs_COMPOUND:
        it = TopoDS_Iterator(shape, False, False)  # don't propagate location
        while it.More():
            collect_leaves(it.Value(), combined, leaves)
            it.Next()
    else:
        leaves.append((shape, combined))


def bake_and_flatten(leaves):
    """
    For each (shape, location), bake the transform into the geometry,
    then collect into a flat compound with no location metadata.
    """
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    count = 0

    for shape, loc in leaves:
        trsf = loc.Transformation() if not loc.IsIdentity() else None

        # Try to find sub-geometry: solids > shells > faces
        for shape_type in (TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE):
            exp = TopExp_Explorer(shape, shape_type)
            found = False
            while exp.More():
                sub = exp.Current()
                if trsf is not None:
                    sub = BRepBuilderAPI_Transform(sub, trsf, True).Shape()
                sub.Location(TopLoc_Location())  # clear residual location
                builder.Add(compound, sub)
                count += 1
                found = True
                exp.Next()
            if found:
                break  # don't double-add as both solid and face

    return compound, count


# ---------------------------------------------------------------------------
# Step 4: Write flat STEP
# ---------------------------------------------------------------------------

def write_flat_step(compound, output_path: str):
    Interface_Static_SetCVal("write.step.schema", "AP214")
    writer = STEPControl_Writer()
    writer.Transfer(compound, STEPControl_AsIs)
    status = writer.Write(output_path)
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed to write STEP file: {output_path!r} (status={status})")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def strip_assembly(input_path: str, output_path: str):
    print(f"Input : {input_path}")
    print(f"Output: {output_path}")

    # 1. Read
    print("\n[1/4] Reading STEP file...")
    shape = read_step(input_path)
    print(f"  Done. Top-level shape type: {SHAPE_TYPE_NAMES.get(shape.ShapeType(), '?')}")

    # 2. Print tree
    print("\n[2/4] Shape tree:")
    print_shape_tree(shape)

    # 3. Collect leaves and bake transforms
    print("\n[3/4] Collecting leaf geometry and baking transforms...")
    leaves = []
    collect_leaves(shape, TopLoc_Location(), leaves)
    print(f"  Found {len(leaves)} leaf shape(s)")

    compound, count = bake_and_flatten(leaves)
    print(f"  Collected {count} geometry item(s) into flat compound")

    if count == 0:
        print("WARNING: No geometry collected — output file will be empty.")

    # 4. Write
    print(f"\n[4/4] Writing flat STEP (no assembly structure)...")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    write_flat_step(compound, output_path)
    print(f"Done. Wrote {count} items to: {output_path}")


if __name__ == "__main__":
    input_step  = "./data/Mixer_Satellite_Dante_Mech1.step"
    output_step = "./output/stripped_geometry.step"

    strip_assembly(input_step, output_step)
