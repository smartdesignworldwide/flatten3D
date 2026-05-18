"""
step_flattener.py

Flattens a STEP assembly into a single-level file with all transforms baked in
and per-part colors preserved (compatible with Rhino and PTC Creo AP214IS).

See CLAUDE.md for key pythonocc API findings that drove the implementation.
"""

import os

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
from OCC.Core.TopoDS import TopoDS_Shell
from OCC.Core.BRep import BRep_Builder

# XCAFDoc_ColorType integer values — label-based GetColor is broken in this
# pythonocc build; shape-based GetColor with plain int works fine. See CLAUDE.md.
_CTYPE_SURF = 1   # XCAFDoc_ColorSurf
_CTYPE_GEN  = 0   # XCAFDoc_ColorGen
_CTYPE_CURV = 2   # XCAFDoc_ColorCurv


class StepFlattener:
    """
    Reads a STEP assembly, flattens all nested transforms into world-space geometry,
    and writes a new STEP file (AP214IS) with colors preserved.

    Usage:
        flattener = StepFlattener(input_path, output_path)
        flattener.flatten()
    """

    def __init__(self, input_path: str, output_path: str):
        self.input_path  = input_path
        self.output_path = output_path

        self._doc        = None
        self._shape_tool = None
        self._color_tool = None
        self._leaves     = []   # list of (unlocated_shape, accumulated_loc, color)
        self._baked      = []   # list of (baked_shape, color)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def flatten(self) -> int:
        """Run the full pipeline. Returns number of geometry items written."""
        print(f"Input : {self.input_path}")
        print(f"Output: {self.output_path}")

        print("\n[1/4] Reading STEP file (XDE / color-aware)...")
        self._read()
        print("  Done.")

        print("\n[2/4] Walking XDE label tree...")
        self._collect_all_leaves()
        colored = sum(1 for _, _, c in self._leaves if c is not None)
        print(f"  Leaf shapes collected: {len(self._leaves)}")
        print(f"  Leaves with color: {colored} / {len(self._leaves)}")

        if not self._leaves:
            print("WARNING: No leaf shapes found.")
            return 0

        print("\n[3/4] Baking transforms into geometry...")
        self._bake_all()
        print(f"  Geometry items: {len(self._baked)}")

        if not self._baked:
            print("WARNING: No geometry collected — output will be empty.")
            return 0

        print("\n[4/4] Writing flat colored STEP...")
        os.makedirs(os.path.dirname(os.path.abspath(self.output_path)), exist_ok=True)
        self._write()
        print(f"Done. Output: {self.output_path}")
        return len(self._baked)

    # ------------------------------------------------------------------
    # Step 1: Read
    # ------------------------------------------------------------------

    def _read(self):
        app = XCAFApp_Application.GetApplication()
        self._doc = TDocStd_Document("MDTV-XCAF")
        app.NewDocument("MDTV-XCAF", self._doc)

        reader = STEPCAFControl_Reader()
        reader.SetColorMode(True)
        reader.SetNameMode(True)

        status = reader.ReadFile(self.input_path)
        if status != IFSelect_RetDone:
            raise RuntimeError(
                f"Failed to read STEP file: {self.input_path!r} (status={status})"
            )

        reader.Transfer(self._doc)
        self._shape_tool = XCAFDoc_DocumentTool.ShapeTool(self._doc.Main())
        self._color_tool = XCAFDoc_DocumentTool.ColorTool(self._doc.Main())

    # ------------------------------------------------------------------
    # Step 2: Collect leaves
    # ------------------------------------------------------------------

    def _collect_all_leaves(self):
        self._leaves = []
        free_labels = TDF_LabelSequence()
        self._shape_tool.GetFreeShapes(free_labels)
        print(f"  Top-level free shapes: {free_labels.Length()}")
        for i in range(1, free_labels.Length() + 1):
            self._collect_leaves(
                free_labels.Value(i), TopLoc_Location(), None
            )

    def _get_canonical_color(self, label):
        """
        Return Quantity_Color for label, or None.
        Uses shape-based GetColor — the only working overload in this pythonocc build.
        The shape from GetShape(label) is the unlocated canonical shape that the XDE
        color table is keyed against. See CLAUDE.md for details.
        """
        shape = self._shape_tool.GetShape(label)
        color = Quantity_Color()
        for ctype in (_CTYPE_SURF, _CTYPE_GEN, _CTYPE_CURV):
            if self._color_tool.GetColor(shape, ctype, color):
                return color
        return None

    def _collect_leaves(self, label, parent_loc, parent_color):
        """
        Recursively walk the XDE label tree, accumulating placement transforms
        and inheriting colors downward. Appends to self._leaves.

        XDE structure:
          Assembly label
            └── Component ref label  (has placement, references a shape label)
                  └── → Referred label  (assembly or simple shape)
        """
        own_color = self._get_canonical_color(label)
        color = own_color or parent_color

        if self._shape_tool.IsAssembly(label):
            components = TDF_LabelSequence()
            self._shape_tool.GetComponents(label, components, False)
            for i in range(1, components.Length() + 1):
                ref_label = components.Value(i)

                # Component ref shape carries the placement as its location
                ref_shape = self._shape_tool.GetShape(ref_label)
                ref_loc   = ref_shape.Location()
                combined  = parent_loc.Multiplied(ref_loc)

                ref_color = self._get_canonical_color(ref_label) or color

                referred = TDF_Label()
                self._shape_tool.GetReferredShape(ref_label, referred)
                self._collect_leaves(referred, combined, ref_color)
        else:
            shape = self._shape_tool.GetShape(label)
            shape.Location(TopLoc_Location())   # strip residual location
            self._leaves.append((shape, parent_loc, color))

    # ------------------------------------------------------------------
    # Step 3: Bake transforms
    # ------------------------------------------------------------------

    def _bake_all(self):
        self._baked = []
        for shape, loc, color in self._leaves:
            trsf = loc.Transformation() if not loc.IsIdentity() else None

            for shape_type in (TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE):
                exp = TopExp_Explorer(shape, shape_type)
                found = False
                while exp.More():
                    sub = exp.Current()
                    if trsf is not None:
                        sub = BRepBuilderAPI_Transform(sub, trsf, True).Shape()
                    sub.Location(TopLoc_Location())  # clear residual location
                    self._baked.append((sub, color))
                    found = True
                    exp.Next()
                if found:
                    break  # don't double-add as both solid and face

    # ------------------------------------------------------------------
    # Step 4: Write
    # ------------------------------------------------------------------

    def _write(self):
        """
        Write baked shapes as flat AP214IS STEP with colors.

        Each solid/shell is decomposed into individual face-level OPEN_SHELL
        entities (SHELL_BASED_SURFACE_MODEL), matching Rhino's "explode" output.
        Creo requires this representation — thin solid features (traces, pads)
        that are valid MANIFOLD_SOLID_BREP are often rejected by Creo as
        degenerate solids but display correctly as open surface bodies.
        """
        app = XCAFApp_Application.GetApplication()
        out_doc = TDocStd_Document("MDTV-XCAF")
        app.NewDocument("MDTV-XCAF", out_doc)

        shape_tool = XCAFDoc_DocumentTool.ShapeTool(out_doc.Main())
        color_tool  = XCAFDoc_DocumentTool.ColorTool(out_doc.Main())

        root_label = shape_tool.NewShape()
        identity   = TopLoc_Location()
        builder    = BRep_Builder()
        colored    = 0
        face_count = 0

        for shape, color in self._baked:
            exp = TopExp_Explorer(shape, TopAbs_FACE)
            while exp.More():
                face = exp.Current()

                # Wrap each face in its own open shell → SHELL_BASED_SURFACE_MODEL
                shell = TopoDS_Shell()
                builder.MakeShell(shell)
                builder.Add(shell, face)

                part_label = shape_tool.AddShape(shell)
                shape_tool.AddComponent(root_label, part_label, identity)

                if color is not None:
                    try:
                        color_tool.SetColor(part_label, color, _CTYPE_SURF)
                    except TypeError:
                        pass
                    color_tool.SetColor(face, color, _CTYPE_SURF)
                    colored += 1

                face_count += 1
                exp.Next()

        shape_tool.UpdateAssemblies()
        print(f"  Faces written: {face_count}, with color: {colored}")

        # AP214IS = "AP214AutomotiveDesignCC2" — required for Creo color import
        Interface_Static.SetCVal("write.step.schema", "AP214IS")

        writer = STEPCAFControl_Writer()
        writer.SetColorMode(True)
        writer.Transfer(out_doc)

        status = writer.Write(self.output_path)
        if status != IFSelect_RetDone:
            raise RuntimeError(
                f"Failed to write STEP file: {self.output_path!r} (status={status})"
            )


# ------------------------------------------------------------------
# Standalone entry point for testing
# ------------------------------------------------------------------

def main():
    import sys
    if len(sys.argv) < 2:
        print(f"Usage: python {sys.argv[0]} <input.step>")
        sys.exit(1)

    input_step  = sys.argv[1]
    repo_root   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output_step = os.path.join(repo_root, "output", "output.step")

    flattener = StepFlattener(input_step, output_step)
    flattener.flatten()


if __name__ == "__main__":
    main()
