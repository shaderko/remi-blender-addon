"""Generation is a source creator, separate from mesh-session settings."""
import os
import json
from pathlib import Path
import shutil

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup

from ...integrations.triposplat.download import DEFAULT_MODEL_BASE
from ...integrations.splat_mesh.settings import MAX_TARGET_VERTICES, MeshSettings


def _configuration_defaults():
    """Optional per-Blender-profile paths, without changing startup.blend."""
    path = Path(bpy.utils.user_resource("CONFIG")) / "remi-generation.json"
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(values, dict):
        return {}
    return {key: value for key, value in values.items()
            if key in {"python", "models", "output", "mesh_output", "download_url", "model"}
            and isinstance(value, str) and value.strip()}


_LOCAL_DEFAULTS = _configuration_defaults()


def default_python():
    return _LOCAL_DEFAULTS.get("python") or shutil.which("python") or ""


def _models_default():
    local = Path(__file__).resolve().parents[2] / "models" / "triposplat"
    return os.environ.get("REMI_TRIPOSPLAT_MODELS") or _LOCAL_DEFAULTS.get("models") or str(
        local if local.is_dir() else Path(bpy.utils.user_resource("DATAFILES")) / "remi" / "models" / "triposplat"
    )


def _model_default():
    value = os.environ.get("REMI_TRIPOSPLAT_MODEL") or _LOCAL_DEFAULTS.get("model")
    return value if value in {"idol", "rand6_100_ncm", "triposplat"} else "idol"


def _cache_changed(self, context):
    if self.model_cache_minutes == 0:
        try:
            from ...integrations.triposplat.client import shutdown_generation_server

            shutdown_generation_server()
        except Exception as exc:
            print(f"Remi: could not release the generation cache: {exc}")
    if context is not None and context.area is not None:
        context.area.tag_redraw()


def execution_backend(settings):
    value = settings.three_d_backend
    return settings.backend if value == "INHERIT" else value


def execution_model(settings):
    return "idol" if execution_backend(settings) == "API" else settings.model


def _get_engine(self):
    if execution_backend(self) == "API":
        return 1
    return 2 if self.model == "rand6_100_ncm" else 3 if self.model == "triposplat" else 0


def _set_cloud(self, value):
    self.backend = "API" if value else "LOCAL"


def _set_engine(self, value):
    self.three_d_backend = "API" if value == 1 else "LOCAL"
    self.model = "rand6_100_ncm" if value == 2 else "triposplat" if value == 3 else "idol"


class RemiGenerationSettings(PropertyGroup):
    three_d_backend: EnumProperty(items=[("INHERIT", "Default", "Use the existing generation backend"),
        ("LOCAL", "Local", "Run 3D locally"), ("API", "Cloud", "Run 3D in Cloud")], default="INHERIT", options={"HIDDEN"})
    engine: EnumProperty(name="3D engine", items=[
        ("IDOL_LOCAL", "IDOL · Local", "Generate with IDOL on this computer", 0),
        ("IDOL_CLOUD", "IDOL · Cloud", "Generate with IDOL through Remi Cloud", 1),
        ("NCM_LOCAL", "NCM · Local", "Generate with Remi NCM on this computer", 2),
        ("TRIPOSPLAT_LOCAL", "TripoSplat · Local", "Original local TripoSplat compatibility option", 3),
    ], get=_get_engine, set=_set_engine)
    idol_steps: IntProperty(name="IDOL Steps", default=20, min=1, max=100)
    backend: EnumProperty(name="Run Generation", items=[
        ("LOCAL", "Local", "Run the selected model on this computer"),
        ("API", "API", "Run the same model through your signed-in Remi Cloud account"),
    ], default="LOCAL")
    use_cloud: BoolProperty(
        name="Use Remi Cloud",
        description="Generate with your Remi Cloud account; uncheck to run on this computer",
        get=lambda self: self.backend == "API",
        set=_set_cloud,
    )
    image: StringProperty(name="Image", subtype="FILE_PATH")
    python: StringProperty(
        name="Python", subtype="FILE_PATH", default=default_python(),
        description="Detected automatically; leave empty to use the local default, or choose a CUDA/PyTorch Python environment",
    )
    models: StringProperty(name="Model Folder", subtype="DIR_PATH", default=_models_default())
    model: EnumProperty(
        name="Model",
        items=[
            ("idol", "IDOL", "Pinned IDOL image-to-Gaussian model"),
            ("rand6_100_ncm", "Remi NCM · Fast",
             "Remi NCM flow transplant; eight-level single-pass generation"),
            ("triposplat", "TripoSplat · Upstream",
             "Original TripoSplat flow model; Euler sampling with classifier-free guidance, slower"),
        ],
        default=_model_default(),
    )
    triposplat_steps: IntProperty(
        name="TripoSplat Steps", default=20, min=10, max=50,
        description="Euler sampler steps for the upstream TripoSplat model; more is slower",
    )
    triposplat_guidance: FloatProperty(
        name="TripoSplat Guidance", default=3.0, min=1.0, max=10.0,
        description="Classifier-free guidance scale for the upstream model; 1 disables CFG",
    )
    triposplat_shift: FloatProperty(
        name="TripoSplat Shift", default=3.0, min=1.0, max=10.0,
        description="Timestep schedule shift for the upstream model",
    )
    download_url: StringProperty(
        name="Model Download URL",
        description="Public HTTPS directory containing bundle.json on Hetzner Object Storage; no credentials",
        default=os.environ.get("REMI_TRIPOSPLAT_DOWNLOAD_URL") or _LOCAL_DEFAULTS.get("download_url", DEFAULT_MODEL_BASE),
    )
    output: StringProperty(
        name="Output Folder", subtype="DIR_PATH",
        default=_LOCAL_DEFAULTS.get("output", str(Path(bpy.utils.user_resource("DATAFILES")) / "remi" / "generations")),
    )
    mesh_output: StringProperty(
        name="Mesh Output", subtype="DIR_PATH",
        default=_LOCAL_DEFAULTS.get("mesh_output", str(Path(bpy.utils.user_resource("DATAFILES")) / "remi" / "meshes")),
    )
    model_cache_minutes: IntProperty(
        name="Keep Model Loaded",
        description="Minutes to keep the loaded generation model warm between runs; 0 disables the warm worker",
        default=5,
        min=0,
        max=120,
        update=_cache_changed,
    )
    mesh_resolution: IntProperty(
        name="Resolution", default=MeshSettings.resolution, min=32, max=512,
        description="Grid samples along the longest axis; higher values need more time and memory")
    mesh_level: FloatProperty(
        name="Surface Threshold", default=MeshSettings.level, min=0.001, max=0.999, precision=3,
        description="Opacity at which to extract a surface; lower values can include more fragments")
    mesh_size_normalize: BoolProperty(
        name="Normalize Splat Sizes", default=MeshSettings.size_normalize,
        description="Normalize Gaussian sizes during extraction")
    mesh_min_component_faces: IntProperty(
        name="Minimum Component Faces", default=MeshSettings.min_component_faces, min=0, max=100000,
        description="Remove disconnected pieces smaller than this triangle count; zero keeps them")
    mesh_target_vertices: IntProperty(
        name="Target Vertices", default=MeshSettings.target_vertices, min=0, max=MAX_TARGET_VERTICES,
        description="Best-effort output vertex target after extraction; zero disables simplification")
    mesh_taubin_iterations: IntProperty(
        name="Smoothing Iterations", default=MeshSettings.taubin_iterations, min=0, max=30,
        description="Smooth the surface without major shrinkage; zero keeps the extracted shape")
    gaussians: EnumProperty(name="Gaussians", items=[
        (str(n), f"{n:,}", "Number of native Gaussian splats") for n in (32768, 65536, 131072, 262144)
    ], default="65536")
    seed: IntProperty(name="Seed", default=20261023, min=0, max=2147483647)
    # Retained for older saved scenes; runtime controls now live in the gear popover.
    show_setup: BoolProperty(name="Local Runtime Setup", default=True, options={"HIDDEN"})


class RemiGenerationState(PropertyGroup):
    busy: BoolProperty(default=False, options={"SKIP_SAVE"})
    status: StringProperty(default="", options={"SKIP_SAVE"})
    status_kind: EnumProperty(items=[(key, key.title(), "") for key in
                                   ("IDLE", "PROGRESS", "SUCCESS", "ERROR", "CANCELLED")],
                              default="IDLE", options={"SKIP_SAVE"})
    progress: FloatProperty(default=0.0, min=0.0, max=1.0, options={"SKIP_SAVE"})
    source_image: StringProperty(default="", subtype="FILE_PATH", options={"SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    mesh_busy: BoolProperty(default=False, options={"SKIP_SAVE"})
    mesh_status: StringProperty(default="", options={"SKIP_SAVE"})
    mesh_status_kind: EnumProperty(items=[(key, key.title(), "") for key in
                                        ("IDLE", "PROGRESS", "SUCCESS", "ERROR", "CANCELLED")],
                                   default="IDLE", options={"SKIP_SAVE"})
    mesh_directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    mesh_source_object: StringProperty(default="", options={"SKIP_SAVE"})
