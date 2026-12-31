"""Feature-owned Blender scene setting declarations."""

from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)


SCENE_SETTINGS = {
    "lod_levels": IntProperty(name="Reduced LODs", default=3, min=1, max=6,
        description="Number of reduced scene meshes; the original mesh serves as LOD0"),
    "lod_ratio": FloatProperty(name="Keep per Level", default=0.5, min=0.05, max=0.95,
        subtype="FACTOR", description="Triangle fraction per LOD, relative to LOD0 (50%, 25%, 12.5%)"),
    "remesh_backend": EnumProperty(
            name="Remesh Method",
            description="Choose a surface reconstruction method",
            items=[
                ("VOXEL", "Blender SDF", "Optional Geometry Nodes remesh for SDF smoothing, fillet and hybrid closing"),
                ("VOLUME", "Closing Volume", "Slower high-resolution volume reconstruction that closes holes and fits back to source surfaces and sharp features"),
                ("NATIVE", "Remi Voxel", "Rebuild a triangle surface with the native CPU remesher"),
            ],
            default="NATIVE",
        ),
    "use_sdf_remesh": BoolProperty(
            name="Repair / Remesh",
            description="Enable the SDF remesh stage and its optional hole-preparation step",
            default=True,
        ),
    "voxel_surface_offset": FloatProperty(
            name="Surface Offset",
            description="Outward surface offset in voxels; zero follows the original surface, one thickens thin/open meshes",
            default=1.0,
            min=0.0,
            max=1.0,
        ),
    "voxel_size": FloatProperty(
            name="Voxel Size",
            description="SDF sampling resolution. Smaller values preserve more surface detail",
            default=0.01,
            min=0.00001,
            max=0.1,
            precision=4,
            subtype="DISTANCE",
        ),
    "use_sdf_fillet": BoolProperty(
            name="Fillet",
            description="Apply SDF Grid Fillet before Grid to Mesh",
            default=False,
        ),
    "fillet_radius": FloatProperty(
            name="Fillet Radius",
            description="Radius for SDF Grid Fillet (in voxels)",
            default=1.0,
            min=0.0,
            max=10.0,
            precision=2,
        ),
    "use_sdf_smoothing": BoolProperty(
            name="Smooth",
            description="Apply SDF Grid Laplacian smoothing",
            default=False,
        ),
    "smoothing_iterations": IntProperty(
            name="Smoothing Iterations",
            description="Number of SDF Laplacian smoothing iterations",
            default=1,
            min=0,
            max=10,
        ),
    "use_decimation": BoolProperty(
            name="Decimation",
            description="Enable adaptive surface reduction",
            default=True,
        ),
    "decimation_target_vertices": IntProperty(
            name="Target Vertices",
            description="Global vertex budget. Zero uses the triangle or percentage target",
            default=0, min=0, max=2000000000,
        ),
    "decimation_distance_power": FloatProperty(
            name="Camera Weight",
            description="Favor detail near the scene camera. Zero makes reduction view independent",
            default=0.0, min=0.0, max=2.0,
        ),
    "decimation_detail": FloatProperty(
            name="Detail Weight",
            description="Extra priority for high curvature and creases",
            default=1.0, min=0.0, max=10.0,
        ),
    "decimation_target_faces": IntProperty(
            name="Target Triangles",
            description="Absolute triangle target; zero uses the per-pass percentage",
            default=0, min=0, max=2000000000,
        ),
    "decimation_passes": IntProperty(
            name="Decimation Passes",
            description="Compound the keep fraction this many times for one global reduction",
            default=6,
            min=1,
            max=20,
        ),
    "target_percentage": FloatProperty(
            name="Target % (per pass)",
            description="Percentage of faces to keep in each decimation pass (0.0-1.0)",
            default=0.5,
            min=0.01,
            max=0.99,
            precision=3,
        ),
    "decimation_preserve_detail": BoolProperty(
            name="Preserve Detail",
            description="Give more of the vertex budget to curved surfaces and sharp features",
            default=True,
        ),
    "decimation_with_texture": BoolProperty(
            name="Keep Texture",
            description=(
                "Preserve all UV channels and original material graphs during adaptive reduction"
            ),
            default=False,
        ),
    "output_name_suffix": StringProperty(
            name="Output Suffix",
            description="Suffix appended to output object name",
            default="_optimized",
        ),
}
