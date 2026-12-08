"""Portable Create Mesh settings shared by UI, queue snapshots and the Rust CLI."""
from dataclasses import asdict, dataclass
import math


MESH_FIELDS = (
    "resolution", "level", "target_vertices", "size_normalize",
    "min_component_faces", "taubin_iterations",
)
MAX_TARGET_VERTICES = 2_000_000


@dataclass(frozen=True)
class MeshSettings:
    resolution: int = 192
    level: float = 0.05
    size_normalize: bool = True
    min_component_faces: int = 500
    taubin_iterations: int = 6
    target_vertices: int = 150_000

    def __post_init__(self):
        options = (
            ("resolution", self.resolution, 32, 512),
            ("minimum component faces", self.min_component_faces, 0, 100000),
            ("smoothing iterations", self.taubin_iterations, 0, 30),
            ("target vertices", self.target_vertices, 0, MAX_TARGET_VERTICES),
        )
        for name, value, minimum, maximum in options:
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"Mesh {name} must be an integer from {minimum} to {maximum}")
        if (type(self.level) not in (int, float) or not math.isfinite(self.level)
                or not 0.001 <= self.level <= 0.999):
            raise ValueError("Mesh surface threshold must be between 0.001 and 0.999")
        if type(self.size_normalize) is not bool:
            raise ValueError("Mesh size normalization must be on or off")

    @classmethod
    def from_blender(cls, values):
        options = {name: getattr(values, f"mesh_{name}") for name in MESH_FIELDS}
        # Blender stores floats at single precision; normalize the displayed value.
        options["level"] = round(options["level"], 6)
        return cls(**options)

    def snapshot(self):
        return asdict(self)

    def cli_args(self):
        return [
            "--resolution", str(self.resolution),
            "--level", str(self.level),
            "--size-normalize" if self.size_normalize else "--no-size-normalize",
            "--min-component-faces", str(self.min_component_faces),
            "--taubin", str(self.taubin_iterations),
            "--target-vertices", str(self.target_vertices),
        ]
