#!/usr/bin/env python3
"""Build and verify host-specific Remi extensions (Python 3.11+)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integrations.splat_mesh.client import UPSTREAM, UPSTREAM_REVISION, executable_path as mesher_path

MESHER_TARGETS = {
    "macos-arm64": "aarch64-apple-darwin",
    "windows-x64": "x86_64-pc-windows-msvc",
    "linux-x64": "x86_64-unknown-linux-gnu",
}

NATIVE_MODULES = {
    "features/retopology/instant_meshes": "_remi_instant_meshes",
    "features/uv/engine": "_remi_uv_packer",
}

TESTS = (
    "blender_architecture_regression.py",
    "blender_release_regression.py",
    "blender_session_regression.py",
    "blender_flow_regression.py",
    "blender_edit_tools_regression.py",
    "blender_instant_meshes_smoke.py",
    "blender_instant_meshes_topology_regression.py",
    "blender_instant_meshes_guides_regression.py",
    "blender_instant_meshes_adaptive_regression.py",
    "blender_surface_adaptive_regression.py",
    "blender_surface_field_regression.py",
    "blender_uv_regression.py",
    "blender_bake_material_slots_regression.py",
    "blender_target_decimation_regression.py",
    "blender_shared_lod_regression.py",
    "blender_board_lods_regression.py",
    "blender_uv_small_faces_regression.py",
    "blender_voxel_surface_regression.py",
    "blender_generation_regression.py",
    "blender_idol_generation_regression.py",
    "blender_image_generation_regression.py",
    "blender_codex_image_regression.py",
    "blender_cloud_generation_regression.py",
    "blender_board_cloud_delta_regression.py",
    "blender_board_generation_reopen_regression.py",
    "blender_integrated_api_generation_regression.py",
    "blender_cloud_auth_regression.py",
    "blender_cloud_sync_responsiveness.py",
    "blender_mesh_conversion_regression.py",
    "blender_workspace_ui_regression.py",
    "blender_board_assets_regression.py",
    "blender_board_splat_edit_regression.py",
    "blender_board_add_object_regression.py",
    "blender_board_duplicate_regression.py",
    "blender_board_group_actions_regression.py",
    "blender_board_organization_regression.py",
    "blender_board_layers_regression.py",
    "blender_board_group_drop_regression.py",
    "blender_board_mesh_bake_regression.py",
    "blender_board_texture_lod_regression.py",
    "blender_board_native_topology_regression.py",
    "blender_texture_projection_regression.py",
)


def host_platform():
    system, machine = platform.system(), platform.machine().lower()
    if system == "Darwin" and machine == "arm64":
        return "macos-arm64"
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        return "windows-x64"
    if system == "Linux" and machine == "x86_64":
        return "linux-x64"
    raise RuntimeError(f"Unsupported release host: {system} {machine}")


def blender_candidates():
    """Find normal desktop installations, newest versioned directory first."""
    if platform.system() == "Darwin":
        for directory in (Path("/Applications"), Path.home() / "Applications"):
            yield directory / "Blender.app/Contents/MacOS/Blender"
            yield from sorted(directory.glob("Blender*.app/Contents/MacOS/Blender"),
                              key=lambda path: tuple(map(int, re.findall(r"\d+", str(path)))),
                              reverse=True)
    elif platform.system() == "Windows":
        for variable, subdirectory in (("ProgramFiles", "Blender Foundation"),
                                       ("LOCALAPPDATA", "Programs/Blender Foundation")):
            if directory := os.environ.get(variable):
                yield from sorted((Path(directory) / subdirectory).glob("Blender*/blender.exe"),
                                  key=lambda path: tuple(map(int, re.findall(r"\d+", str(path)))),
                                  reverse=True)


def find_blender(executable=None):
    if executable:
        found = shutil.which(executable)
        if found:
            return found
        if Path(executable).is_file():
            return str(Path(executable).resolve())
        raise RuntimeError(f"Blender executable not found: {executable}")
    if found := shutil.which("blender"):
        return found
    for candidate in blender_candidates():
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError("Blender was not found. Set BLENDER=/path/to/blender with Make "
                       "or pass --blender /path/to/blender.")


def manifest():
    return tomllib.loads((ROOT / "blender_manifest.toml").read_text(encoding="utf-8"))


def wheel_spec(target):
    lock = json.loads((ROOT / "wheels" / "lock.json").read_text(encoding="utf-8"))
    spec = lock[target]
    if f'./wheels/{spec["filename"]}' not in manifest()["wheels"]:
        raise RuntimeError("Wheel lock and extension manifest disagree")
    return spec


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch_wheel(target):
    spec = wheel_spec(target)
    destination = ROOT / "wheels" / spec["filename"]
    if destination.is_file() and digest(destination) == spec["sha256"]:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".pymeshlab-", dir=destination.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        with urllib.request.urlopen(spec["url"], timeout=120) as response:
            with temporary.open("wb") as output:
                shutil.copyfileobj(response, output)
        if digest(temporary) != spec["sha256"]:
            raise RuntimeError(f"PyMeshLab checksum mismatch: {destination.name}")
        temporary.chmod(0o644)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def run(*command, **kwargs):
    print("Running:", " ".join(map(str, command)), flush=True)
    subprocess.run([str(arg) for arg in command], check=True, **kwargs)


def build_splat_mesher(target):
    """Build only the pinned Rust core; no Python wheel or adaptive fallback."""
    triple = MESHER_TARGETS[target]
    destination = mesher_path(target)
    with tempfile.TemporaryDirectory(prefix="remi-splat-mesh-") as directory:
        checkout = Path(directory) / "source"
        run("git", "init", "-q", checkout)
        run("git", "-C", checkout, "fetch", "--depth=1", UPSTREAM, UPSTREAM_REVISION)
        run("git", "-C", checkout, "checkout", "--detach", UPSTREAM_REVISION)
        target_dir = Path(directory) / "target"
        environment = os.environ.copy()
        if target == "macos-arm64":
            environment["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        run("cargo", "build", "--release", "--locked", "--bin", "splat-mesh", "--target", triple,
            "--target-dir", target_dir, cwd=checkout / "rust", env=environment)
        destination.parent.mkdir(parents=True, exist_ok=True)
        replacement = destination.with_name(destination.stem + ".new" + destination.suffix)
        shutil.copy2(target_dir / triple / "release" / destination.name, replacement)
        if target != "windows-x64":
            replacement.chmod(0o755)
        if target == "macos-arm64":
            run("codesign", "--force", "--sign", "-", replacement)
        run(replacement, "--version")
        replacement.replace(destination)
        shutil.copy2(checkout / "LICENSE", destination.with_name("LICENSE.txt"))
        destination.with_name("revision.txt").write_text(UPSTREAM_REVISION + "\n", encoding="utf-8")
    return destination


def packaged_mesher(target):
    binary = mesher_path(target)
    license_file, revision = binary.with_name("LICENSE.txt"), binary.with_name("revision.txt")
    if not binary.is_file() or not license_file.is_file() or not revision.is_file() \
            or revision.read_text(encoding="utf-8").strip() != UPSTREAM_REVISION:
        raise RuntimeError(f"Missing pinned Rust mesher for {target}. Run the native or mesher command first.")
    return binary, license_file, revision


def build_native(target):
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Build native modules with CPython 3.13 (Blender's Python ABI)")
    import pybind11

    # Build in a fresh directory so a previous compiler/architecture cannot leak in.
    with tempfile.TemporaryDirectory(prefix="remi-native-") as temporary:
        temporary = Path(temporary)
        install = temporary / "install"
        for directory, module in NATIVE_MODULES.items():
            build = temporary / module
            options = ["-A", "x64"] if target == "windows-x64" else []
            run("cmake", "-S", ROOT / directory / "native", "-B", build,
                f"-DPython_EXECUTABLE={sys.executable}",
                f"-Dpybind11_DIR={pybind11.get_cmake_dir()}",
                "-DCMAKE_BUILD_TYPE=Release", *options)
            jobs = int(os.environ.get("REMI_BUILD_JOBS", "4"))
            if not 1 <= jobs <= 64:
                raise RuntimeError("REMI_BUILD_JOBS must be between 1 and 64")
            run("cmake", "--build", build, "--config", "Release", "--parallel", str(jobs))
            run("cmake", "--install", build, "--config", "Release", "--prefix", install)
        for directory, module in NATIVE_MODULES.items():
            source = native_file(install, directory, module, target)
            destination = ROOT / directory / "_native" / source.name
            replacement = destination.with_name(destination.name + ".new")
            shutil.copy2(source, replacement)
            if target == "macos-arm64":
                run("codesign", "--force", "--sign", "-", replacement)
            replacement.replace(destination)
    build_splat_mesher(target)


def native_file(root, directory, module, target):
    suffix = {"windows-x64": ".cp313-win_amd64.pyd",
              "macos-arm64": ".cpython-313-darwin.so",
              "linux-x64": ".cpython-313-x86_64-linux-gnu.so"}[target]
    path = root / directory / "_native" / (module + suffix)
    if not path.is_file():
        raise RuntimeError(f"Missing {target} native module: {path}. Run the native command first.")
    return path


def stage_extension(stage, target, wheel):
    native = [native_file(ROOT, directory, module, target)
              for directory, module in NATIVE_MODULES.items()]
    # Never include another platform's binary, build caches, tests, or developer files.
    excluded = shutil.ignore_patterns(
        ".*", "__pycache__", "*.pyc", "*.so", "*.pyd", "*.dll", "*.dylib", "*.whl", "*.zip",
        "dist", "scripts", "tests", "native", "Makefile", "weppy-project-sync", "models", "generations")
    def ignored(directory, names):
        result = set(excluded(directory, names))
        if Path(directory) == ROOT / "integrations/splat_mesh":
            result.add("bin")
        # These are pinned Python model definitions, not downloaded weights.
        if Path(directory) == ROOT / "integrations/idol/vendor/idol":
            result.discard("models")
        return result
    shutil.copytree(ROOT, stage, ignore=ignored)
    for source in native:
        shutil.copy2(source, stage / source.relative_to(ROOT))
    for source in packaged_mesher(target):
        destination = stage / source.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    shutil.copy2(wheel, stage / "wheels" / wheel.name)
    content = (ROOT / "blender_manifest.toml").read_text(encoding="utf-8")
    content = re.sub(r"(?m)^platforms = \[[^]]*\]", f'platforms = ["{target}"]', content)
    content = re.sub(r"(?m)^wheels = \[[^]]*\]", f'wheels = ["./wheels/{wheel.name}"]', content)
    (stage / "blender_manifest.toml").write_text(content, encoding="utf-8")


def verify_archive(artifact, target):
    expected_native = {
        native_file(ROOT, directory, module, target).relative_to(ROOT).as_posix()
        for directory, module in NATIVE_MODULES.items()
    }
    with zipfile.ZipFile(artifact) as archive:
        data = tomllib.loads(archive.read("blender_manifest.toml").decode("utf-8"))
        expected_wheel = "wheels/" + wheel_spec(target)["filename"]
        if data["platforms"] != [target] or data["wheels"] != ["./" + expected_wheel]:
            raise RuntimeError("Archive manifest does not match target platform")
        native = {name for name in archive.namelist() if name.endswith((".so", ".pyd", ".dll", ".dylib"))}
        wheels = {name for name in archive.namelist() if name.endswith(".whl")}
        if native != expected_native or wheels != {expected_wheel}:
            raise RuntimeError("Archive contains missing or foreign platform binaries")
        if any(name.startswith("models/") or name.endswith((".pt", ".safetensors", ".onnx"))
               for name in archive.namelist()):
            raise RuntimeError("Model weights must be downloaded, not shipped in the extension")
        mesher_files = {p.relative_to(ROOT).as_posix() for p in packaged_mesher(target)}
        entries = set(archive.namelist())
        binaries = {name for name in entries if name.startswith("integrations/splat_mesh/bin/") and not name.endswith("/")}
        if binaries != mesher_files or not {"integrations/splat_mesh/client.py",
                "integrations/splat_mesh/runtime.py", "integrations/splat_mesh/settings.py"}.issubset(entries):
            raise RuntimeError("Archive is missing the pinned Rust mesher or contains foreign mesher binaries")
        if not {"features/remesh/lods.py", "features/remesh/textured_exchange.py",
                "features/board/lods.py"}.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing in-Blender shared-texture LOD generation")
        if not {"integrations/splat_project/octree.py", "integrations/splat_project/octree_native.py",
                "integrations/splat_project/local_gaussian.py", "integrations/splat_project/local_gaussian_native.py"}.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the whole-mesh octree ray baker")
        if not {f"features/retopology/instant_meshes/{name}.py" for name in
                ("guides", "detection", "rounded", "quality", "adaptive", "surface_adaptive",
                 "surface_topology", "surface_organic")}.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing retopology geometry, guide or field modules")
        iris_required = {
            "integrations/iris3b/client.py",
            "integrations/iris3b/constants.py",
            "integrations/iris3b/download.py",
            "integrations/iris3b/worker.py",
            "integrations/iris3b/vendor/LICENSE",
            "integrations/iris3b/vendor/NOTICE",
            "integrations/iris3b/vendor/iris3b/config.py",
            "integrations/iris3b/vendor/iris3b/net/dit.py",
            "integrations/iris3b/vendor/iris3b/text/qwen3_vl.py",
            "features/images/panel.py",
            "features/images/gallery.py",
        }
        if not iris_required.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the Iris image-generation integration")
        codex_required = {"features/images/references.py", "features/images/login.py",
                          "integrations/credentials/vault.py", "integrations/remi_cloud/credentials.py",
                          *{f"integrations/codex_images/{name}.py" for name in ("__init__", "auth", "client", "worker")}}
        if not codex_required.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the local Codex image/context integration")
        if not {f"features/board/{name}.py" for name in
                ("__init__", "canvas", "workspace", "assets", "jobs", "local_worker", "splat_preview", "editing", "texture_effects", "toolbar", "native_assets", "organization", "organizing", "layers")}.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the docked generation workspace")
        idol_required = {"integrations/idol/runtime.py", "integrations/idol/download.py",
                         "integrations/idol/model-lock.json", "integrations/idol/encoder-lock.json",
                         "integrations/idol/source-lock.json", "integrations/idol/vendor/LICENSE"}
        if not idol_required.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the pinned local IDOL runtime")
        idol_source = json.loads(archive.read("integrations/idol/source-lock.json"))
        for name, metadata in idol_source["files"].items():
            data = archive.read("integrations/idol/vendor/"+name)
            if hashlib.sha256(data).hexdigest() != metadata["sha256"]:
                raise RuntimeError("Pinned IDOL source hash mismatch")
        cloud_required={"features/cloud/__init__.py","features/cloud/jobs.py","features/cloud/projects.py","features/cloud/board_sync.py",
            *{f"integrations/remi_cloud/{name}.py" for name in ("protocol","client","worker","workspace_worker","jobs")},
            *{f"integrations/remi_cloud/contract/{name}" for name in ("__init__.py","models.py","errors.py","provenance.json")},
            *{f"integrations/remi_cloud/sdk/{name}" for name in ("__init__.py","_version.py","models.py","errors.py","embedded.py","workflow.py","realtime.py","workspace.py","provenance.json")}}
        if not cloud_required.issubset(archive.namelist()):
            raise RuntimeError("Archive is missing the authenticated Cloud client")
        cloud_source=json.loads(archive.read("integrations/remi_cloud/contract/provenance.json"))
        for name,expected in cloud_source["files"].items():
            if hashlib.sha256(archive.read("integrations/remi_cloud/contract/"+name)).hexdigest()!=expected:
                raise RuntimeError("Cloud response-validator source hash mismatch")
        sdk_source=json.loads(archive.read("integrations/remi_cloud/sdk/provenance.json"))
        for name,expected in sdk_source["files"].items():
            if hashlib.sha256(archive.read("integrations/remi_cloud/sdk/"+name)).hexdigest()!=expected:
                raise RuntimeError("Bundled Remi SDK source hash mismatch")
        if any(name.startswith("scripts/") or name.lower().endswith("spirula.exe") for name in archive.namelist()):
            raise RuntimeError("Developer scripts and external surface executables must not be bundled")
        if any(name.endswith((".nbc", ".nbi")) for name in archive.namelist()):
            raise RuntimeError("Machine-local Numba caches must not be bundled")
        if hashlib.sha256(archive.read(expected_wheel)).hexdigest() != wheel_spec(target)["sha256"]:
            raise RuntimeError("Archive wheel checksum mismatch")


def build_extension(blender, output, target):
    wheel = fetch_wheel(target)
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / f'remi-{manifest()["version"]}-{target}.zip'
    with tempfile.TemporaryDirectory(prefix="remi-package-") as temporary:
        stage = Path(temporary) / "remi"
        stage_extension(stage, target, wheel)
        built = Path(temporary) / artifact.name
        run(blender, "--command", "extension", "build", "--source-dir", stage,
            "--output-filepath", built)
        run(blender, "--command", "extension", "validate", built)
        verify_archive(built, target)
        shutil.copy2(built, artifact)
    print(artifact, flush=True)
    return artifact


def installed_smoke(blender, artifact):
    with zipfile.ZipFile(artifact) as archive:
        version = tomllib.loads(archive.read("blender_manifest.toml").decode("utf-8"))["version"]
    with tempfile.TemporaryDirectory(prefix="remi-extension-smoke-") as temporary:
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment.update(
            BLENDER_USER_CONFIG=str(Path(temporary) / "config"),
            BLENDER_USER_EXTENSIONS=str(Path(temporary) / "extensions"),
            PYTHONNOUSERSITE="1", REMI_EXPECTED_VERSION=version,
        )
        for key in ("BLENDER_USER_CONFIG", "BLENDER_USER_EXTENSIONS"):
            Path(environment[key]).mkdir()
        run(blender, "--command", "extension", "install-file", "-r", "user_default", artifact,
            env=environment)
        run(blender, "--background", "--factory-startup", "--python-exit-code", "1",
            "--python", ROOT / "tests" / "blender_installed_extension_smoke.py", env=environment)
        run(blender, "--background", "--factory-startup", "--python-exit-code", "1",
            "--python", ROOT / "tests" / "blender_cloud_auth_regression.py",
            env=dict(environment, REMI_AUTH_INSTALLED_MODULE="bl_ext.user_default.remi"))
        environment["REMI_MESH_BAKE_INSTALLED"] = "1"
        run(blender, "--background", "--factory-startup", "--python-exit-code", "1",
            "--python", ROOT / "tests" / "blender_board_mesh_bake_regression.py", env=environment)


def installed_ui_smoke(blender, artifact, output):
    """Exercise normal saved add-on enablement, not the development launcher."""
    output.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="installed-board-ui-", dir=output))
    script = ROOT / "tests" / "blender_installed_board_ui_smoke.py"
    with tempfile.TemporaryDirectory(prefix="profile-", dir=output) as temporary:
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith("REMI_") and key not in {"PYTHONPATH", "PYTHONHOME"}}
        environment.update(
            BLENDER_USER_CONFIG=str(Path(temporary) / "config"),
            BLENDER_USER_EXTENSIONS=str(Path(temporary) / "extensions"),
            BLENDER_USER_DATAFILES=str(Path(temporary) / "datafiles"),
            PYTHONNOUSERSITE="1", REMI_INSTALLED_UI_OUTPUT=str(output),
        )
        for key in ("BLENDER_USER_CONFIG", "BLENDER_USER_EXTENSIONS", "BLENDER_USER_DATAFILES"):
            Path(environment[key]).mkdir()
        run(blender, "--command", "extension", "install-file", "-r", "user_default", artifact,
            env=environment)
        run(blender, "--background", "--factory-startup", "--python-exit-code", "1",
            "--python", script, "--", "--prepare", env=environment)
        run(blender, "--enable-event-simulate", "--python-exit-code", "1",
            "--python", script, "--", "--first-run", env=environment)
        run(blender, output / "installed-board.blend", "--enable-event-simulate", "--python-exit-code", "1",
             "--python", script, "--", "--restart", env=environment)
        for name, flag in (("blender_board_layers_smoke.py", "REMI_LAYERS_INSTALLED"),
                           ("blender_board_naming_menu_smoke.py", "REMI_NAMING_MENU_INSTALLED"),
                           ("blender_board_group_drop_smoke.py", "REMI_GROUP_DROP_INSTALLED"),
                           ("blender_board_render_smoke.py", "REMI_RENDER_INSTALLED")):
            run(blender, "--factory-startup", "--enable-event-simulate", "--python-exit-code", "1",
                "--python", ROOT / "tests" / name, env=dict(environment, **{flag: "1"}))
    print(f"Installed board UI checks: {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fetch", "native", "mesher", "build", "build-install", "smoke", "smoke-ui", "check"))
    parser.add_argument("--blender", help="Blender executable (default: discover local installation)")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--artifact", type=Path)
    args = parser.parse_args()
    target = host_platform()
    if args.command not in {"fetch", "native", "mesher"}:
        args.blender = find_blender(args.blender)
        print(f"Using Blender: {args.blender}", flush=True)
    if args.command == "fetch":
        print(fetch_wheel(target))
    elif args.command == "native":
        build_native(target)
    elif args.command == "mesher":
        print(build_splat_mesher(target))
    elif args.command == "smoke":
        if args.artifact is None:
            parser.error("smoke requires --artifact")
        installed_smoke(args.blender, args.artifact.resolve())
    elif args.command == "smoke-ui":
        if args.artifact is None:
            parser.error("smoke-ui requires --artifact")
        installed_ui_smoke(args.blender, args.artifact.resolve(), args.output_dir.resolve())
    else:
        if args.command == "check":
            for pattern in ("test_platform_support.py", "test_model_download.py", "test_iris_setup.py",
                            "test_instant_meshes_adaptive.py", "test_surface_adaptive.py",
                            "test_surface_topology.py", "test_board_organization.py", "test_board_layers.py",
                            "test_splat_worker_formats.py", "test_splat_projection.py", "test_cloud_auth.py", "test_cloud_generation.py", "test_cloud_projects.py", "test_cloud_downloads.py", "test_codex_images.py", "test_idol_generation.py", "test_persistent_login.py"):
                run(sys.executable, "-m", "unittest", "discover", "-s", ROOT / "tests",
                    "-p", pattern)
            for test in TESTS:
                if test == "blender_target_decimation_regression.py":
                    # Exercise the actual target reducer with the same pinned
                    # dependency shipped to users, without a runtime pip install.
                    with tempfile.TemporaryDirectory(prefix="remi-test-wheel-") as temporary:
                        with zipfile.ZipFile(fetch_wheel(target)) as archive:
                            archive.extractall(temporary)
                        environment = os.environ.copy()
                        environment["REMI_TEST_DEPENDENCIES"] = temporary
                        run(args.blender, "--background", "--factory-startup", "--python-exit-code", "1",
                             "--python", ROOT / "tests" / "blender_checkout_bootstrap.py",
                             "--python", ROOT / "tests" / test, env=environment)
                else:
                    run(args.blender, "--background", "--factory-startup", "--python-exit-code", "1",
                        "--python", ROOT / "tests" / "blender_checkout_bootstrap.py",
                        "--python", ROOT / "tests" / test)
        artifact = build_extension(args.blender, args.output_dir.resolve(), target)
        if args.command == "build-install":
            run(args.blender, "--command", "extension", "install-file",
                "--repo", "user_default", "--enable", artifact)
            print("Remi installed and enabled. Restart any open Blender windows to load the update.", flush=True)
        if args.command == "check":
            installed_smoke(args.blender, artifact)


if __name__ == "__main__":
    main()
