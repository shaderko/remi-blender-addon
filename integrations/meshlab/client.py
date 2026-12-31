"""Bundled PyMeshLab integration for Remi."""

def pymeshlab_unavailable_message() -> str:
    """Explain a damaged or platform-incompatible Remi installation."""
    return (
        "Remi's bundled PyMeshLab component is unavailable. Reinstall the Remi "
        "package built for this Blender version and platform."
    )


def ensure_pymeshlab() -> bool:
    """Return whether the extension-managed PyMeshLab wheel is importable."""
    try:
        import pymeshlab  # noqa: F401
        return True
    except Exception:
        return False
