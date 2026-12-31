"""Adapter to the platform-specific Rust texture extension."""

import numpy as np

from ..triposplat.splat_data import load


def load_splats(archive):
    """Decode legacy NPZ and strided REMIGAUS fields into packed arrays."""
    data = load(archive, allow_legacy_npz=True)
    return {name: np.ascontiguousarray(value) for name, value in data.items()}


def bake(mesh, archive, options, progress):
    try:
        from ._native import remi_splat_texture
    except ImportError as exc:
        raise RuntimeError(
            "The native Gaussian baker could not load. Reinstall Remi for this platform."
        ) from exc
    return remi_splat_texture.bake(
        {key: np.ascontiguousarray(value) for key, value in mesh.items() if key != "orientation_sign"},
        load_splats(archive),
        orientation_sign=float(mesh["orientation_sign"]),
        texture_size=int(options["texture_size"]),
        match_distance=float(options["match_distance"]),
        layer_width=float(options["layer_width"]),
        normal_smoothing=int(options["normal_smoothing"]),
        progress=progress,
    )
