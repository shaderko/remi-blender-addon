"""Feature-owned Blender scene setting declarations."""

from bpy.props import BoolProperty, FloatProperty, IntProperty


SCENE_SETTINGS = {
    "bake_ao_samples": IntProperty(
        name="AO Samples", description="Visibility rays per texel for mesh baking",
        default=16, min=1, max=1024, soft_max=128,
    ),
    "bake_include_metallic": BoolProperty(
        name="Include Metallic",
        description="Include the source metallic factor/map when baking all maps",
        default=False,
    ),
    "bake_texture_size": IntProperty(
        name="Texture Size",
        description="Resolution of baked textures (px, square)",
        default=2048,
        min=256,
        max=8192,
        subtype="PIXEL",
    ),
    "bake_auto_unwrap": BoolProperty(
        name="Auto Unwrap",
        description="Generate UVs on the bake target when it has no UV map. Disable to use UVs prepared externally",
        default=True,
    ),
    "bake_recalc_normals": BoolProperty(
        name="Recalculate Normals",
        description="Recalculate normals on the target mesh before baking. Leave disabled when the target was already unwrapped and its normals must be preserved",
        default=False,
    ),
    "bake_cage_extrusion": FloatProperty(
        name="Cage Extrusion",
        description="Offset the ray origin along the target normal in world units",
        default=0.1,
        min=0.0,
        max=10.0,
        precision=3,
        subtype="DISTANCE",
    ),
    "bake_auto_cage": BoolProperty(
        name="Auto Cage && Ray",
        description="Match identical surfaces directly or estimate the search radius from the mesh gap",
        default=True,
    ),
    "bake_max_ray_distance": FloatProperty(
        name="Max Ray Distance",
        description="Maximum distance to trace inward from the cage in world units",
        default=0.1,
        min=0.001,
        max=100.0,
        precision=3,
        subtype="DISTANCE",
    ),
}
