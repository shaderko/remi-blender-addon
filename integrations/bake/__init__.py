"""Load the platform-specific Rust baker on demand."""


def engine():
    try:
        from ._native import remi_bake
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "The native mesh baker is unavailable. Reinstall Remi for this platform "
            "or run python3.13 scripts/release.py bake."
        ) from exc
    return remi_bake
