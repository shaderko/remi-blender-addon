# Gaussian texturing on the Remi Board

Drag a **3D source** card onto a **Mesh** card. If the mesh already has a linked
source, select the mesh and click **Texture Mesh**. Right-click the tool for
settings. You can select several linked meshes at once.

Each bake makes a new **Textured Mesh** card. The source cards and active
Blender scene stay unchanged. Choose **Cancel Job** to stop a pending bake.
Re-bake after changing geometry or UVs.

## What the baker uses

The mesh and Gaussians must align in world space. A mesh derived from the
source normally does. Manual translations, rotations or changes of scale can
break alignment. Check these before increasing the search distance.

The worker accepts local Remi NPZ and Cloud REMIGAUS archives. The bundled
[CPU baker](https://github.com/shaderko/remi-splat-texture) runs in background
Blender without an external Python environment, GPU, downloads or model files.
The Board is the only Gaussian texturing interface. Existing image materials
can still render. The viewport lasso and view-layer editor have been retired.

| Setting | Effect |
| --- | --- |
| Texture | Sets the output size to 1K, 2K or 4K. |
| Maximum Source Gap | Rejects source layers too far from the surface. The default is 2% of the Gaussian support bounds diagonal. |
| Layer Width | Blends contributions up to twice this distance from the closest reliable layer. The default is 0.5% of the diagonal. Reduce it to limit bleed through thin parts. |
| Normal Smoothing | Controls the neighborhood for local depth fitting, with a minimum radius of one pixel. |

Right-click **Texture Mesh** to set **UV Profile**, **UV Gap** and
**Preserve Marked Seams**. The Board saves these settings with each queued job.
The [remi-uv](https://github.com/shaderko/remi-uv) module creates a single tile.
For generated UVs, `report.json` includes the solver version, time, chart count,
stretch, occupancy, overlap count and measured clearance.
`uv_classification` is `SHEET` when the solver kept broad sides of a
thin mesh together. This can trade some local stretch for fewer seams.
Select the original mesh card to generate a fresh layout if the textured
card already has a valid map.

On complex closed meshes, `PARTS` means the solver found surface regions
using visibility and recessed joins. `uv_part_count` counts those regions
before unwrapping. One part may need several UV islands. Thin features,
internal surfaces and tight folds can still generate small islands.

The worker reuses a validated active UV map. It generates an atlas on the
temporary mesh if UVs are missing, invalid or occupy less than 5% of the map.
The exported GLB embeds appearance and tangent-space normals. The editable
Blender asset packs the same maps.

## Reading the result

The job folder contains `albedo.png`, `normal.png`, `confidence.png` and
`report.json`. Color includes any lighting baked into the Gaussians.
Confidence measures local opacity and agreement with the mesh. Black indicates
no evidence, including texture padding. Small holes can borrow color within
two pixels on the same UV island. Larger gaps stay neutral. Normals fall back
to the mesh geometry when source depth is unreliable.

When no source layer matches, check the selected source and alignment.
Mesh-to-mesh drops and **Bake Mesh Materials** use the separate
[remi-bake](https://github.com/shaderko/remi-bake) Rust module.
