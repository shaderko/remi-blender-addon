"""Board texture settings, stored on the owning scene."""
from bpy.props import EnumProperty, FloatProperty, IntProperty
from bpy.types import PropertyGroup


class RemiTextureSettings(PropertyGroup):
    texture_size: EnumProperty(
        name="Texture",
        description="Projected texture resolution",
        items=[
            ("1024", "1K", "1024 × 1024"),
            ("2048", "2K", "2048 × 2048"),
            ("4096", "4K", "4096 × 4096"),
        ],
        default="2048",
    )
    match_distance: FloatProperty(
        name="Maximum Source Gap", default=0.02, min=0.0001, max=0.25, subtype="PERCENTAGE",
        description="Maximum distance between target and its local Gaussian layer, as a fraction of source bounds diagonal; larger gaps can match the wrong part",
    )
    layer_width: FloatProperty(
        name="Layer Width", default=0.005, min=0.0001, max=0.05, subtype="PERCENTAGE",
        description="Depth bandwidth for the matched local Gaussian layer; unrelated foreground/background layers outside it cannot paint this texel",
    )
    normal_smoothing: IntProperty(
        name="Normal Smoothing",
        description="Source-depth plane-fit radius in pixels (minimum one)",
        default=2,
        min=0,
        max=8,
        subtype="PIXEL",
    )
