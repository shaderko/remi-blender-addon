"""Packaging and process-liveness checks, runnable without Blender."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load_module("remi_release", ROOT / "scripts" / "release.py")
from integrations.splat_mesh import client as splat_mesh_client
with mock.patch.dict(sys.modules, {"bpy": types.ModuleType("bpy")}):
    disk = load_module("remi_disk", ROOT / "workflow" / "disk.py")


class ProcessTests(unittest.TestCase):
    def test_child_survives_liveness_probe(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertTrue(disk.SessionDiskService._pid_is_alive(child.pid))
            self.assertIsNone(child.poll())
        finally:
            child.terminate()
            child.wait(timeout=10)
        self.assertFalse(disk.SessionDiskService._pid_is_alive(child.pid))

    def test_windows_query_closes_handle_and_preserves_uncertain_owners(self):
        import ctypes
        kernel = mock.Mock()
        kernel.OpenProcess.return_value = 123
        with mock.patch.object(disk.os, "name", "nt"), \
             mock.patch.object(ctypes, "WinDLL", return_value=kernel, create=True), \
             mock.patch.object(ctypes, "get_last_error", create=True) as error, \
             mock.patch.object(disk.os, "kill") as kill:
            for status, alive in ((258, True), (0, False), (0xFFFFFFFF, True)):
                kernel.WaitForSingleObject.return_value = status
                self.assertEqual(disk.SessionDiskService._pid_is_alive(456), alive)
            self.assertEqual(kernel.CloseHandle.call_count, 3)
            kernel.OpenProcess.assert_called_with(0x00100000, False, 456)
            kernel.OpenProcess.return_value = None
            for code, alive in ((87, False), (5, True), (8, True)):
                error.return_value = code
                self.assertEqual(disk.SessionDiskService._pid_is_alive(456), alive)
            self.assertEqual(kernel.CloseHandle.call_count, 3)
            kill.assert_not_called()


class BlenderDiscoveryTests(unittest.TestCase):
    def test_explicit_path_with_spaces_takes_priority(self):
        with tempfile.TemporaryDirectory(prefix="blender install ") as temporary:
            executable = Path(temporary) / "blender.exe"
            executable.touch()
            with mock.patch.object(release.shutil, "which", return_value=None):
                self.assertEqual(release.find_blender(str(executable)), str(executable.resolve()))

    def test_path_takes_priority_over_applications(self):
        with mock.patch.object(release.shutil, "which", return_value="/custom/blender"), \
             mock.patch.object(release, "blender_candidates") as candidates:
            self.assertEqual(release.find_blender(), "/custom/blender")
            candidates.assert_not_called()

    def test_missing_blender_explains_override(self):
        with mock.patch.object(release.shutil, "which", return_value=None), \
             mock.patch.object(release, "blender_candidates", return_value=iter(())):
            with self.assertRaisesRegex(RuntimeError, "Set BLENDER="):
                release.find_blender()

    def test_macos_user_applications_are_searched(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            executable = home / "Applications/Blender 5.3.app/Contents/MacOS/Blender"
            executable.parent.mkdir(parents=True)
            executable.touch()
            with mock.patch.object(release.platform, "system", return_value="Darwin"), \
                 mock.patch.object(release.Path, "home", return_value=home):
                self.assertIn(executable, list(release.blender_candidates()))

    def test_windows_finds_newest_version_in_program_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for version in ("5.3", "5.10"):
                executable = root / f"Blender Foundation/Blender {version}/blender.exe"
                executable.parent.mkdir(parents=True)
                executable.touch()
            with mock.patch.object(release.platform, "system", return_value="Windows"), \
                 mock.patch.dict(os.environ, {"ProgramFiles": str(root)}, clear=True), \
                 mock.patch.object(release.shutil, "which", return_value=None):
                self.assertEqual(release.find_blender(),
                                 str(root / "Blender Foundation/Blender 5.10/blender.exe"))


class PackagingTests(unittest.TestCase):
    def test_permission_descriptions_fit_blender_manifest_limits(self):
        for name, description in release.manifest().get("permissions", {}).items():
            with self.subTest(permission=name):
                self.assertLessEqual(len(description), 64)

    def test_each_archive_stages_only_its_platform(self):
        for target, suffix in (("windows-x64", ".cp313-win_amd64.pyd"),
                               ("macos-arm64", ".cpython-313-darwin.so"),
                               ("linux-x64", ".cpython-313-x86_64-linux-gnu.so")):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary) / "source"
                root.mkdir()
                (root / "blender_manifest.toml").write_bytes((ROOT / "blender_manifest.toml").read_bytes())
                (root / "Makefile").write_text("# developer commands\n")
                (root / "wheels").mkdir()
                (root / "wheels" / "lock.json").write_bytes((ROOT / "wheels" / "lock.json").read_bytes())
                for directory, module in release.NATIVE_MODULES.items():
                    native = root / directory / "_native"
                    native.mkdir(parents=True)
                    (native / (module + suffix)).write_bytes(b"test target binary")
                    if directory in release.PINNED_MODULES:
                        (native / "revision.txt").write_text(release.PINNED_MODULES[directory][0])
                    if directory == release.TEXTURE_DIR:
                        (native / "foreign.dylib").write_bytes(b"foreign")
                    (native / "foreign.so").write_bytes(b"foreign")
                    (native / "foreign.pyd").write_bytes(b"foreign")
                    (root / directory / "native").mkdir()
                    (root / directory / "native" / "build-cache").write_text("excluded")
                wheel = root / "wheels" / release.wheel_spec(target)["filename"]
                wheel.write_bytes(b"test target wheel")
                (root / "wheels" / "foreign.whl").write_bytes(b"foreign")
                for directory in ("models", "generations"):
                    (root / directory).mkdir()
                    (root / directory / "large-local-data.pt").write_bytes(b"never package local assets")
                vendor = root / "integrations" / "triposplat" / "vendor"
                vendor.mkdir(parents=True)
                (vendor / "model.py").write_text("# retained inference source\n")
                stage = Path(temporary) / "stage"
                mesher_root = root / "integrations" / "splat_mesh"
                with mock.patch.object(release, "ROOT", root), \
                     mock.patch.object(splat_mesh_client, "ROOT", mesher_root):
                    for platform_target in release.MESHER_TARGETS:
                        executable = splat_mesh_client.executable_path(platform_target)
                        executable.parent.mkdir(parents=True)
                        executable.write_bytes(platform_target.encode("ascii"))
                        executable.with_name("LICENSE.txt").write_text("test license", encoding="utf-8")
                        executable.with_name("revision.txt").write_text(
                            release.UPSTREAM_REVISION + "\n", encoding="utf-8",
                        )
                    selected = splat_mesh_client.executable_path(target)
                    release.stage_extension(stage, target, wheel)
                    for directory, (revision, command) in release.PINNED_MODULES.items():
                        pin = root / directory / "_native" / "revision.txt"
                        pin.write_text("stale")
                        with self.assertRaisesRegex(RuntimeError, f"Missing pinned {command}"):
                            release.stage_extension(Path(temporary) / f"wrong-{command}", target, wheel)
                        pin.write_text(revision)
                    selected.with_name("revision.txt").write_text("wrong revision\n", encoding="utf-8")
                    with self.assertRaisesRegex(RuntimeError, "Missing pinned Rust mesher"):
                        release.stage_extension(Path(temporary) / "wrong-revision", target, wheel)
                staged_bin = stage / "integrations" / "splat_mesh" / "bin"
                self.assertEqual(
                    {path.relative_to(staged_bin).as_posix()
                     for path in staged_bin.rglob("*") if path.is_file()},
                    {f"{target}/{selected.name}", f"{target}/LICENSE.txt", f"{target}/revision.txt"},
                )
                self.assertEqual((stage / selected.relative_to(root)).read_bytes(), target.encode("ascii"))
                data = tomllib.loads((stage / "blender_manifest.toml").read_text())
                self.assertEqual(data["platforms"], [target])
                self.assertEqual(data["wheels"], ["./wheels/" + wheel.name])
                self.assertEqual(list((stage / "wheels").glob("*.whl")), [stage / "wheels" / wheel.name])
                self.assertEqual(len(list(stage.rglob("*" + suffix))), len(release.NATIVE_MODULES))
                self.assertFalse(list(stage.rglob("foreign.*")))
                self.assertFalse(list(stage.rglob("build-cache")))
                self.assertFalse((stage / "models").exists())
                self.assertFalse((stage / "generations").exists())
                self.assertFalse((stage / "Makefile").exists())
                self.assertTrue((stage / "integrations" / "triposplat" / "vendor" / "model.py").is_file())
                missing = root / next(iter(release.NATIVE_MODULES)) / "_native"
                next(missing.glob("*" + suffix)).unlink()
                with mock.patch.object(release, "ROOT", root):
                    with self.assertRaisesRegex(RuntimeError, "Missing"):
                        release.stage_extension(Path(temporary) / "missing", target, wheel)

    def test_unsupported_hosts_fail(self):
        with mock.patch.object(release.platform, "system", return_value="Windows"), \
             mock.patch.object(release.platform, "machine", return_value="ARM64"):
            with self.assertRaisesRegex(RuntimeError, "Unsupported"):
                release.host_platform()

    def test_linux_architecture_is_explicit(self):
        with mock.patch.object(release.platform, "system", return_value="Linux"):
            with mock.patch.object(release.platform, "machine", return_value="x86_64"):
                self.assertEqual(release.host_platform(), "linux-x64")
            with mock.patch.object(release.platform, "machine", return_value="aarch64"):
                with self.assertRaisesRegex(RuntimeError, "Unsupported"):
                    release.host_platform()


if __name__ == "__main__":
    unittest.main()
