# flatten3d

---

## Part 1 — The Problem: STEP Files That Break in Creo 

Electrical engineering CAD tools export PCB boards as  "Assemblies." These assemblies can contain hundreds and sometimes thousands of parts. Having a model tree with this many components can become really difficult to manage. A much more preferred workflow is to have all the 3D data for a single PCB board to go into one part file. However If the STEP data was not exported properly, the process for getting all the data into one part file becomes very tedious as all compoent placements on the board become scrambled. If engineering teams have to go through many design iterations, dealing with these imports become overwhelming.

The single page application here can help process incoming step files to eliminate this problem. 


### PCB Assembly STEP data imported into creo part file.

![Model with missing geometry](readme-assets/bad.png)

Thin features — PCB copper traces, solder pads, silkscreen outlines — are frequently lost. This happens because those features are stored in the STEP file as `MANIFOLD_SOLID_BREP` (closed solid bodies). Creo silently rejects thin or near-degenerate solids and simply does not render them.

Colors fail for a different reason: they must be attached to geometry at the **face level** as `SURFACE_STYLE_FILL_AREA` entities. If color data is only linked at the shape or product level, Creo ignores it.

### After processing, STEP data can is imported properly.

![Model with all geometry and colors intact](readme-assets/corrected.png)

flatten3d processes the STEP file so that:

- Every face is written as its own `SHELL_BASED_SURFACE_MODEL` (open surface body) — the same structure Rhino produces when you "Explode All" and re-export. Creo reliably imports open surface bodies regardless of thickness.
- Colors are applied at both the shape label level and the individual face level, satisfying Creo's `SURFACE_STYLE_FILL_AREA` requirements.
- All assembly placement transforms are baked into world-space coordinates, producing a flat single-level file with no nested hierarchy.

---

## Part 2 — STEP Format and What We Change

### What STEP is

STEP (Standard for the Exchange of Product model data) is an ISO standard (ISO 10303) for exchanging 3D geometry and product data between CAD systems. A STEP file is a plain-text `.step` or `.stp` file containing numbered entities:

```
#15 = MANIFOLD_SOLID_BREP('',#16);
#16 = CLOSED_SHELL('',(#17,#57,#88,...));
#17 = ADVANCED_FACE('',(#18),#52,.F.);
```

### The relevant standards

| Schema | Full name | Notes |
|--------|-----------|-------|
| AP203 | Configuration Controlled 3D Design | Geometry only, no color |
| AP214 | Automotive Design | Adds color, layers, materials |
| AP214IS | AP214 International Standard | The variant Creo requires for color import |
| AP242 | Managed Model Based 3D Engineering | Modern successor to AP214 |

flatten3d writes **AP214IS** (`AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }`), which is also referred to as `AP214AutomotiveDesignCC2` in Rhino's export dialog.

### The data structures we modify

**Geometry representation — what we change and why**

| Input (from source CAD) | Our output | Reason |
|-------------------------|------------|--------|
| `MANIFOLD_SOLID_BREP` with `CLOSED_SHELL` | `SHELL_BASED_SURFACE_MODEL` with `OPEN_SHELL`, one per face | Creo drops thin closed solids; open shells always import |
| Nested assembly with `NEXT_ASSEMBLY_USAGE_OCCURRENCE` | Flat single-level file, transforms baked in | Simplifies downstream use; required for single-file delivery |

**Color entities**

Colors in AP214 are stored as `COLOUR_RGB` entities linked to geometry via a chain:
```
STYLED_ITEM → PRESENTATION_STYLE_ASSIGNMENT →
SURFACE_STYLE_USAGE → SURFACE_SIDE_STYLE →
SURFACE_STYLE_FILL_AREA → FILL_AREA_STYLE →
FILL_AREA_STYLE_COLOUR → COLOUR_RGB
```

This chain must be anchored to an `ADVANCED_FACE` entity. Shape-level color (on a `PRODUCT` or `MANIFOLD_SOLID_BREP`) is read by Rhino but not Creo. We set color on every individual face.

**What we do NOT change**

- Geometry coordinates — face vertex positions are left as-is from the source file
- Surface types — `PLANE`, `CYLINDRICAL_SURFACE`, `B_SPLINE_SURFACE_WITH_KNOTS`, etc. are preserved unchanged
- Tolerances and units

---

## Part 3 — Setup and Running

### 1. Running locally

Create the conda environment and run the script from the repo root:

```bash
conda env create -f development/env-win64.yml
conda activate flatten3d
python app/step_flattener.py path/to/your/file.step
```

Output is written to `output/output.step`.

---

### 2. Using Docker

```bash
docker compose up -d --build
```

Navigate to `http://localhost:8080`, upload a `.step` or `.stp` file, and download the processed result.

Deploy on a cloud platform of your choosing.
