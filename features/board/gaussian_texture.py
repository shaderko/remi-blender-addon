"""Board-only Gaussian bake, running inside the disposable Blender worker."""

import time

from ...blender.splat_projection import import_projection_result, projection_mesh
from ...integrations.splat_texture import bake
from ..uv.engine import ensure_remi_uv
from ..uv.engine.blender_bridge import validate_existing_uv


def prepare_uv(obj, size, status, options=None):
    options = options or {}
    status("Checking texture UVs", 0.10)
    stats = validate_existing_uv(obj)
    # Some imported meshes have a tiny island per triangle. At 1K these
    # can average less than a single texel each despite passing validation.
    if stats is not None and stats.valid and stats.packing_occupancy >= 0.05:
        solver = "EXISTING"
    else:
        status("Creating texture UVs", 0.15)
        result = ensure_remi_uv(
            obj, profile_id=options.get("uv_profile", "NORMAL_BAKE"), texture_size=size,
            margin_px=options.get("uv_margin_px", 4), replace_existing=True,
            preserve_existing_seams=options.get("uv_preserve_seams", True),
        )
        if not result.success:
            raise RuntimeError(result.error or "Could not create texture UVs")
        solver = result.solver
    # Blender's shader and glTF exporter must sample the same map we traced.
    obj.data.uv_layers.active.active_render = True
    return solver


def apply(context, obj, request, directory, status):
    options = request["texture"]
    size = int(options["texture_size"])
    if size not in (1024, 2048, 4096):
        raise ValueError("Choose a 1K, 2K or 4K Board texture")
    uv_start = time.monotonic()
    solver = prepare_uv(obj, size, status, options)
    uv_seconds = time.monotonic() - uv_start
    status("Collecting Gaussian texture inputs", 0.22)
    mesh = projection_mesh(context, obj)
    started = time.monotonic()

    def progress(phase, fraction):
        status(f"{phase} · {fraction:.0%}", 0.25 + 0.60 * fraction)

    result = bake(mesh, request["gaussian_source"], options, progress)
    report = dict(result["report"], schema=1, uv_solver=solver, uv_seconds=uv_seconds,
                  bake_seconds=time.monotonic() - started, settings=options)
    if solver != "EXISTING":
        report["uv_classification"] = obj.get("remi_uv_classification", "")
        report["uv_part_count"] = obj.get("remi_uv_part_count", 0)
        report["uv_stats"] = validate_existing_uv(obj).to_dict()
    status("Packing texture maps", 0.86)
    paths = {"report": directory / "report.json"}
    for name in ("albedo", "normal", "confidence"):
        paths[name] = directory / f"{name}.png"
        paths[name].write_bytes(result[name])
    import_projection_result(obj, paths, source_label_value="Remi Board", pack_images=True)
    return report
