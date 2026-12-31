"""Copy Blender buffers to remi-uv and commit only verified native results."""

from dataclasses import dataclass, field
import hashlib
import json

import bpy
import numpy as np

from .metrics import UVStats


def backend():
    try:
        from ._native import remi_uv
    except ImportError as exc:
        raise RuntimeError("The native UV library could not load. Reinstall Remi for this platform.") from exc
    return remi_uv


@dataclass
class UVResult:
    success: bool
    created: bool = False
    profile: str = ""
    classification: str = ""
    solver: str = ""
    chart_count: int = 0
    stats: UVStats | None = None
    warnings: list[str] = field(default_factory=list)
    error: str = ""


def _read(collection, name, width=1, dtype=np.int32):
    data = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(name, data)
    return data.reshape(-1, width) if width > 1 else data


class _ContextSnapshot:
    """Standalone operators may swap a mesh or temporarily leave Edit Mode."""

    def __init__(self, context, obj):
        self.context, self.obj = context, obj
        self.mode = context.mode
        self.active = context.view_layer.objects.active
        self.selected = list(context.selected_objects)
        self.hidden = obj.hide_get()
        self.select_mode = tuple(context.tool_settings.mesh_select_mode)
        self.selection = {}
        if self.mode == "EDIT_MESH":
            obj.update_from_editmode()
            self.selection = {key: _read(getattr(obj.data, key), "select", dtype=np.bool_)
                              for key in ("vertices", "edges", "polygons")}

    def prepare(self):
        if self.mode == "EDIT_MESH":
            bpy.ops.object.mode_set(mode="OBJECT")
        elif self.mode != "OBJECT":
            raise RuntimeError("Remi UV needs Object or Mesh Edit mode")
        bpy.ops.object.select_all(action="DESELECT")
        self.obj.hide_set(False)
        self.obj.select_set(True)
        self.context.view_layer.objects.active = self.obj

    def restore(self):
        for key, selected in self.selection.items():
            elements = getattr(self.obj.data, key)
            if len(elements) == len(selected):
                elements.foreach_set("select", selected)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in self.selected:
            if bpy.data.objects.get(obj.name) is not None:
                obj.select_set(True)
        self.context.view_layer.objects.active = self.active
        self.context.tool_settings.mesh_select_mode = self.select_mode
        if self.mode == "EDIT_MESH" and self.active:
            bpy.ops.object.mode_set(mode="EDIT")
        self.obj.hide_set(self.hidden)


def _inputs(mesh):
    mesh.calc_loop_triangles()
    return (
        _read(mesh.vertices, "co", 3, np.float32),
        _read(mesh.loop_triangles, "vertices", 3),
        _read(mesh.loop_triangles, "loops", 3),
        _read(mesh.loop_triangles, "polygon_index"),
    )


def _uv_values(mesh):
    return _read(mesh.uv_layers.active.data, "uv", 2, np.float32)


def _uv_fingerprint(obj):
    mesh = obj.data
    digest = hashlib.sha256(b"remi-uv-native-v1")
    for arr in (_read(mesh.vertices, "co", 3, np.float32), _read(mesh.loops, "vertex_index"),
                _read(mesh.polygons, "loop_total"), _read(mesh.polygons, "material_index"),
                _read(mesh.edges, "use_seam", dtype=np.bool_), _uv_values(mesh)):
        digest.update(arr)
    digest.update(mesh.uv_layers.active.name.encode("utf-8"))
    return digest.hexdigest()


def validate_existing_uv(obj):
    """Revalidate edits even when the vertex and loop counts haven't changed."""
    mesh = obj.data
    if bpy.context.mode == "EDIT_MESH":
        obj.update_from_editmode()
    if mesh.uv_layers.active is None:
        return None
    if obj.get("remi_uv_fingerprint") == _uv_fingerprint(obj):
        try:
            stats = UVStats(**json.loads(obj.get("remi_uv_validation", "{}")))
            if stats.valid:
                return stats
        except (ValueError, TypeError):
            pass
    positions, triangles, loops, polygons = _inputs(mesh)
    return UVStats(**backend().validate(positions, triangles, _uv_values(mesh)[loops],
                                        polygons=polygons)["stats"])


def _edge_keys(edges):
    low, high = np.sort(edges.astype(np.uint64), axis=1).T
    return (low << 32) | high


def _generate(obj, profile, size, gap, preserve, warnings):
    mesh = obj.data
    positions, triangles, loops, polygons = _inputs(mesh)
    materials = _read(mesh.polygons, "material_index")[polygons]
    edges = _read(mesh.edges, "vertices", 2)
    old_seams = _read(mesh.edges, "use_seam", dtype=np.bool_)
    artist = old_seams.copy() if preserve else np.zeros_like(old_seams)
    # Generated edge indices only describe the topology they were saved on.
    topology = hashlib.sha256(edges).hexdigest()
    if obj.get("remi_uv_edge_fingerprint") == topology:
        generated = np.asarray(obj.get("remi_uv_generated_seams", []), dtype=np.int64)
        artist[generated[(generated >= 0) & (generated < len(edges))]] = False
    sharp = _read(mesh.edges, "use_edge_sharp", dtype=np.bool_)
    native = backend()
    data = native.unwrap(positions, triangles, polygons=polygons, materials=materials,
                         cuts=edges[artist | sharp], profile=profile, resolution=size, gap=gap)
    stats = UVStats(**data["stats"])
    if not stats.valid:
        raise RuntimeError("Native UV validation failed")
    seams = np.isin(_edge_keys(edges), _edge_keys(data["seams"])) | artist
    values = np.empty((len(mesh.loops), 2), np.float32)
    values[loops] = data["uvs"]
    if not np.array_equal(values[loops], data["uvs"]):
        raise RuntimeError("UV result splits an internal polygon diagonal")
    solver = "remi-uv " + native.__version__
    old = mesh.uv_layers.active
    old_uvs = _uv_values(mesh) if old else None
    old_name = old.name if old else ""
    render_index = next((i for i, uv in enumerate(mesh.uv_layers) if uv.active_render), None)
    layer = old or mesh.uv_layers.new(name="RemiUV", do_init=False)
    if layer is None:
        raise RuntimeError("Could not allocate a mesh UV layer")
    # Copy Blender ID arrays before replacing them. Their original storage
    # becomes invalid when the property is overwritten.
    previous = {}
    for key in obj.keys():
        if key.startswith("remi_uv_"):
            value = obj[key]
            previous[key] = value.to_list() if hasattr(value, "to_list") else value
    try:
        layer.data.foreach_set("uv", values.ravel())
        layer.name = "RemiUV"
        layer.active_render = True
        mesh.edges.foreach_set("use_seam", seams)
        mesh.update()
        obj["remi_uv_profile"] = profile
        obj["remi_uv_solver"] = solver
        obj["remi_uv_classification"] = data["classification"]
        obj["remi_uv_part_count"] = int(data["part_ids"].max()) if "part_ids" in data else 0
        obj["remi_uv_chart_count"] = stats.chart_count
        obj["remi_uv_stretch_p95"] = stats.conformal_p95
        obj["remi_uv_occupancy"] = stats.packing_occupancy
        obj["remi_uv_overlap_pairs"] = stats.overlap_pairs
        obj["remi_uv_bounds"] = list(stats.uv_bounds)
        obj["remi_uv_triangle_count"] = len(triangles)
        obj["remi_uv_loop_count"] = len(mesh.loops)
        obj["remi_uv_polygon_count"] = len(mesh.polygons)
        obj["remi_uv_layer_name"] = layer.name
        obj["remi_uv_texture_size"] = size
        obj["remi_uv_margin_px"] = gap
        obj["remi_uv_edge_fingerprint"] = topology
        obj["remi_uv_generated_seams"] = np.flatnonzero(seams & ~artist).tolist()
        obj["remi_uv_validation"] = json.dumps(stats.to_dict(), allow_nan=False)
        obj["remi_uv_fingerprint"] = _uv_fingerprint(obj)
    except Exception:
        mesh.edges.foreach_set("use_seam", old_seams)
        if old is None:
            mesh.uv_layers.remove(layer)
        else:
            layer.data.foreach_set("uv", old_uvs.ravel())
            layer.name = old_name
            if render_index is not None:
                mesh.uv_layers[render_index].active_render = True
        for key in tuple(obj.keys()):
            if key.startswith("remi_uv_"):
                del obj[key]
        for key, value in previous.items():
            obj[key] = value
        mesh.update()
        raise
    return UVResult(True, True, profile, data["classification"], solver, stats.chart_count, stats, warnings)


def ensure_remi_uv(obj, profile_id="NORMAL_BAKE", texture_size=2048, margin_px=4,
                   preserve_existing_seams=True, replace_existing=False, trust_stored_result=False):
    if obj is None or obj.type != "MESH" or not obj.data.polygons:
        return UVResult(False, error="Remi UV needs a mesh with faces")
    snapshot = None
    warnings = []
    try:
        if bpy.context.mode == "EDIT_MESH":
            snapshot = _ContextSnapshot(bpy.context, obj)
            snapshot.prepare()
        if not replace_existing and obj.data.uv_layers.active:
            stats = validate_existing_uv(obj)
            if stats.valid:
                cached = trust_stored_result and obj.get("remi_uv_fingerprint") == _uv_fingerprint(obj)
                return UVResult(True, profile=profile_id, stats=stats, chart_count=stats.chart_count,
                                solver=obj.get("remi_uv_solver", "EXISTING") if cached else "EXISTING",
                                warnings=["Reused the verified UV map" if cached else "Kept the existing validated UV map"])
            warnings.append("Existing UV map failed validation and was regenerated")
        return _generate(obj, profile_id, int(texture_size), int(margin_px), preserve_existing_seams, warnings)
    except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
        return UVResult(False, error=str(exc))
    finally:
        if snapshot:
            snapshot.restore()
