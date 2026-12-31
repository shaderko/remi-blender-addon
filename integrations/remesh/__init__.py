"""Load the bundled, Blender-independent remi-remesh extension on demand."""


def engine():
    try:
        from ._native import remi_remesh
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "Remi's native remesher is unavailable. Reinstall Remi for this platform "
            "or build it with python3.13 scripts/release.py remesh."
        ) from exc
    return remi_remesh
