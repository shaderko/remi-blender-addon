"""Results and diagnostics for the native UV validator."""

from dataclasses import asdict, dataclass, field


@dataclass
class UVStats:
    valid: bool
    triangle_count: int
    chart_count: int
    collapsed_triangles: int
    degenerate_3d_triangles: int
    flipped_triangles: int
    overlap_pairs: int
    overlaps_checked: bool
    overlap_pairs_complete: bool
    non_finite_uvs: int
    conformal_median: float
    conformal_p95: float
    conformal_max: float
    packing_occupancy: float
    minimum_gap_px: float | None
    gap_valid: bool
    density_p05: float
    density_p50: float
    density_p95: float
    uv_bounds: tuple[float, float, float, float]
    flipped_faces: list[int] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def find_uv_overlaps(mesh, max_pairs=None):
    """Report intersecting triangle pairs with the original Blender indices."""
    from .blender_bridge import _inputs, _uv_values, backend

    if mesh.uv_layers.active is None:
        return []
    positions, triangles, loops, polygons = _inputs(mesh)
    corners = _uv_values(mesh)[loops]
    result = backend().validate(positions, triangles, corners, polygons=polygons,
                                max_pairs=4096 if max_pairs is None else max_pairs)
    details = []
    for pair in result["overlaps"]:
        item = {}
        for suffix, index in zip(("a", "b"), pair):
            item["triangle_" + suffix] = int(index)
            item["polygon_" + suffix] = int(polygons[index])
            item["vertices_" + suffix] = tuple(triangles[index].tolist())
            item["loops_" + suffix] = tuple(loops[index].tolist())
            item["uvs_" + suffix] = tuple(map(tuple, corners[index].tolist()))
        details.append(item)
    return details
