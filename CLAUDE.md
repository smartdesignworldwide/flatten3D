# flatten3d

Web service that flattens STEP assembly files into single-body AP214IS geometry
with per-part colors preserved (compatible with Rhino and PTC Creo).

## Project layout

```
flatten3d/
├── app/
│   ├── server.py           # Flask web server (upload → process → download)
│   ├── step_flattener.py   # Core STEP processing — StepFlattener class
│   └── templates/
│       └── index.html      # Single-page UI (upload form + download button)
├── source/
│   └── app.py              # Legacy PyQt5 desktop viewer (not used by the server)
├── data/                   # Sample .step files for local testing
├── Dockerfile              # miniconda3 + conda-forge pythonocc-core + flask
├── docker-compose.yml      # Synology DS1621 Container Manager compatible
└── .dockerignore
```

## Running locally (without Docker)

```bash
conda create -n flatten3d -c conda-forge pythonocc-core flask -y
conda activate flatten3d
cd app
python server.py        # http://localhost:5000
```

## Running via Docker

```bash
docker compose up -d --build
# → http://localhost:8080
```

## Synology DS1621 deployment

1. Copy the repo (or just `app/`, `Dockerfile`, `docker-compose.yml`) to the NAS.
2. Open **Container Manager → Project → Create**.
3. Point it at the directory containing `docker-compose.yml`.
4. Build and start. The service will be available on port **8080** of the NAS.

## Request lifecycle

1. `GET /` — serves the upload form.
2. `POST /process` — saves the upload to a UUID job dir under `/tmp/flatten3d_jobs/`,
   runs `StepFlattener`, then renders the page with a download link.
3. `GET /download/<job_id>/<filename>` — streams the processed file as an attachment;
   after the response is sent a background thread deletes the job directory.

---

## pythonocc Color API — Known Issues (pythonocc-core 7.7.x)

### Broken: all label-based `GetColor` overloads
```python
color_tool.GetColor(label, color)           # TypeError — SWIG can't resolve TDF_Label overload
color_tool.GetColor(label, ctype, color)    # TypeError — same issue
```
These fail even though the prototypes are listed. Root cause unknown (SWIG binding mismatch).

### Working: shape-based `GetColor` with integer color type
```python
color = Quantity_Color()
color_tool.GetColor(shape, 1, color)  # works — int accepted for XCAFDoc_ColorType enum
```
Integer values for `XCAFDoc_ColorType`:
- `0` = `XCAFDoc_ColorGen` (generic)
- `1` = `XCAFDoc_ColorSurf` (surface) ← most useful
- `2` = `XCAFDoc_ColorCurv` (curve)

### Working: label-based `SetColor`
```python
color_tool.SetColor(label, color, 1)  # works fine
```

### Color lookup strategy
Colors in XDE are keyed against **unlocated canonical shapes** from `shape_tool.GetShape(label)`.
Shapes from `TopoDS_Iterator` traversal have component placement locations applied, so their
hashes don't match the color table. Always use `shape_tool.GetShape(simple_shape_label)` for
color lookup, not shapes obtained during TopoDS tree traversal.

## XDE Label Tree Traversal

`shape_tool.GetComponents(asm_label, seq)` returns **component reference labels**, not simple shape labels.
`shape_tool.IsAssembly(ref_label)` returns `False` for reference labels — you must call
`shape_tool.GetReferredShape(ref_label, referred)` to get the actual shape/assembly label.

Correct traversal pattern:
```python
if shape_tool.IsAssembly(label):
    components = TDF_LabelSequence()
    shape_tool.GetComponents(label, components, False)
    for i in range(1, components.Length() + 1):
        ref_label = components.Value(i)
        ref_loc = shape_tool.GetShape(ref_label).Location()   # component placement
        combined = parent_loc.Multiplied(ref_loc)
        referred = TDF_Label()
        shape_tool.GetReferredShape(ref_label, referred)
        recurse(referred, combined, ...)
else:
    # simple shape leaf
    shape = shape_tool.GetShape(label)
    shape.Location(TopLoc_Location())  # strip location — tracked separately
```

## STEP Color Writing — Creo / AP214 Compatibility

### Schema
```python
Interface_Static.SetCVal("write.step.schema", "AP214IS")
```
- `"AP214IS"` = AP214 International Standard = "AP214AutomotiveDesignCC2" in Rhino export
- Plain `"AP214"` works in Rhino but Creo imports as all-grey
- `Interface_Static_SetCVal` is deprecated in 7.7.1+; use `Interface_Static.SetCVal`

### Color must be set at face level for Creo
Shape-level color alone (`SetColor(part_label, color, type)`) is read by Rhino but not Creo.
Creo reads `SURFACE_STYLE_FILL_AREA` entities on individual `ADVANCED_FACE` items.
Set color on every face of each solid:
```python
color_tool.SetColor(part_label, color, 1)          # shape level (Rhino)
exp = TopExp_Explorer(shape, TopAbs_FACE)
while exp.More():
    color_tool.SetColor(exp.Current(), color, 1)   # face level (Creo)
    exp.Next()
```

### Assembly structure required for color linking
Adding shapes as bare free shapes (`shape_tool.AddShape`) and calling `SetColor` produces
orphaned `COLOUR_RGB` entities not linked to geometry. Colors must be set on shapes that are
reachable as component labels within an XDE assembly:
```python
root_label = shape_tool.NewShape()          # root assembly
part_label = shape_tool.AddShape(shape)     # part definition
shape_tool.AddComponent(root_label, part_label, TopLoc_Location())  # link it
color_tool.SetColor(part_label, color, 1)   # now color will be wired up by writer
```

## Output Representation — SHELL_BASED_SURFACE_MODEL vs MANIFOLD_SOLID_BREP

### Why we write open shells, not closed solids
Creo rejects thin solid features (PCB traces, pads, silkscreen) as degenerate
`MANIFOLD_SOLID_BREP` entities and silently drops them from the model. Rhino's
"explode all + export" workflow produces `SHELL_BASED_SURFACE_MODEL` with one
`OPEN_SHELL` per face, which Creo accepts as surface bodies.

Our `_write()` method therefore decomposes every baked solid/shell down to
individual faces and wraps each in its own `TopoDS_Shell`:
```python
from OCC.Core.TopoDS import TopoDS_Shell
from OCC.Core.BRep import BRep_Builder

builder = BRep_Builder()
exp = TopExp_Explorer(shape, TopAbs_FACE)
while exp.More():
    face = exp.Current()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    builder.Add(shell, face)
    part_label = shape_tool.AddShape(shell)
    shape_tool.AddComponent(root_label, part_label, identity)
    color_tool.SetColor(part_label, color, _CTYPE_SURF)
    color_tool.SetColor(face, color, _CTYPE_SURF)
    exp.Next()
```

### Face count difference between input and Rhino export
When comparing input STEP (MANIFOLD_SOLID_BREP) to a Rhino "explode" export
(SHELL_BASED_SURFACE_MODEL), Rhino may report more faces because it re-trims or
splits some surfaces during its geometry kernel's import/export. This is expected
and not a sign of missing geometry in the original file.
