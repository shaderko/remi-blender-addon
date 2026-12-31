"""Blender labels for the profiles implemented in remi-uv."""

PROFILE_ITEMS = (
    ("BALANCED", "Game Asset — Balanced", "Balance seam length, stretch and packing density"),
    ("TEXTURE_PAINT", "Texture Painting", "Favor larger continuous paint regions"),
    ("NORMAL_BAKE", "Normal Bake", "Limit distortion for tangent-space baking"),
    ("LIGHTMAP", "Lightmap", "Use tighter curvature and stretch limits"),
    ("HARD_SURFACE", "Hard Surface", "Follow hard creases and planar panel boundaries"),
    ("ORGANIC", "Organic", "Allow smooth curvature across larger regions"),
    ("SCAN", "Scan / AI Mesh", "Tolerate noisy normals on reconstructed surfaces"),
)
