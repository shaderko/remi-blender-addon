"""Cloud/local worker format compatibility; untrusted pickle stays disabled."""
import json
from pathlib import Path
import pickle
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integrations.triposplat.splat_data import save, save_native
from integrations.splat_texture import load_splats as texture_load
from integrations.splat_mesh.client import MeshJob, executable_path
from integrations.splat_mesh.settings import MeshSettings


def arrays():
    xyz = np.stack(np.meshgrid(*([[-.2, 0, .2]] * 3)), axis=-1).reshape(-1, 3)
    return {"positions": xyz.astype(np.float32),
            "scales": np.full((27, 3), .025, np.float32),
            "rotations": np.tile(np.array([1, 0, 0, 0], np.float32), (27, 1)),
            "opacities": np.ones(27, np.float32),
            "sh_dc": np.full((27, 3), -.7, np.float32)}


class WorkerFormatTests(unittest.TestCase):
    def test_texture_accepts_cloud_and_local_formats_by_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            for name, writer in (("local.npz", save), ("legacy.npz", lambda p, a: np.savez(p, **a)), ("cloud.splat", save_native),
                                 ("cloud-cache.npz", save_native)):
                with self.subTest(name=name):
                    path = Path(temporary) / name
                    writer(path, arrays())
                    for key, value in texture_load(path).items():
                        self.assertTrue(value.flags.c_contiguous)
                        np.testing.assert_array_equal(value, arrays()[key])

    def test_invalid_and_pickled_files_never_invoke_pickle(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "untrusted.npz"
            with patch("pickle.load", side_effect=AssertionError("pickle executed")), \
                 patch("pickle.loads", side_effect=AssertionError("pickle executed")):
                for body in (pickle.dumps({"object": "data"}), b"glTF" + b"0" * 32,
                             b"<html>Download failed</html>", b""):
                    path.write_bytes(body)
                    with self.assertRaisesRegex(ValueError, "REMIGAUS"):
                        texture_load(path)
                np.savez(path, schema=1, **{**arrays(), "positions": np.array([object()])})
                with self.assertRaises(ValueError):
                    texture_load(path)
                save_native(path, arrays())
                path.write_bytes(path.read_bytes()[:-1])
                with self.assertRaisesRegex(ValueError, "byte length"):
                    texture_load(path)

    def test_mesh_settings_are_bounded_and_snapshotted(self):
        for invalid in (
            {"resolution": 513}, {"resolution": 31}, {"resolution": True},
            {"level": float("nan")}, {"level": 1.0}, {"size_normalize": 1},
            {"min_component_faces": -1}, {"taubin_iterations": 31},
            {"target_vertices": -1}, {"target_vertices": 2_000_001}, {"target_vertices": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                MeshSettings(**invalid)
        settings = MeshSettings(resolution=64, taubin_iterations=0, size_normalize=False, target_vertices=0)
        snapshot = settings.snapshot()
        snapshot["resolution"] = 192
        self.assertIn("--no-size-normalize", settings.cli_args())
        self.assertEqual(MeshSettings().target_vertices, 150_000)
        self.assertEqual(settings.cli_args()[-2:], ["--target-vertices", "0"])
        self.assertEqual(settings.resolution, 64)

    @unittest.skipUnless(executable_path().is_file(), "build the pinned Rust executable first")
    def test_native_mesher_reads_both_formats_and_publishes_verified_outputs(self):
        settings = MeshSettings(resolution=64, min_component_faces=0, taubin_iterations=2)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            meshes = []
            for name, writer in (("local.npz", save), ("legacy.npz", lambda p, a: np.savez(p, **a)),
                                 ("cloud.splat", save_native), ("cloud-cache.npz", save_native)):
                with self.subTest(name=name):
                    path = root / name
                    writer(path, arrays())
                    job = MeshJob.start(archive=path, output=root, settings=settings)
                    try:
                        self.assertEqual(job.process.wait(timeout=45), 0)
                        mesh = job.result()
                        meshes.append(mesh.read_bytes())
                        report = json.loads((job.directory / "report.json").read_text())
                        self.assertEqual(report["splats"], 27)
                        self.assertEqual(report["mesher"], "remi-rust-cpu-v1")
                        self.assertEqual(report["settings"], settings.snapshot())
                        self.assertGreater(report["triangles"], 0)
                        self.assertTrue(meshes[-1].startswith(b"ply\n"))
                        self.assertEqual(job.result(), mesh)
                    finally:
                        job.cancel()
            self.assertTrue(all(mesh == meshes[0] for mesh in meshes))

    @unittest.skipUnless(executable_path().is_file(), "build the pinned Rust executable first")
    def test_native_mesher_rejects_pickled_arrays_without_publishing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "bad.npz"
            np.savez(path, **{**arrays(), "positions": np.array([object()])})
            job = MeshJob.start(archive=path, output=root)
            try:
                self.assertNotEqual(job.process.wait(timeout=45), 0)
                with self.assertRaisesRegex(RuntimeError, r"worker\.log"):
                    job.result()
                self.assertFalse((job.directory / "mesh.ply").exists())
            finally:
                job.cancel()


    @unittest.skipUnless(executable_path().is_file(), "build the pinned Rust executable first")
    def test_native_mesher_cancel_never_publishes_partial_geometry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "cloud.splat"
            save_native(path, arrays())
            settings = MeshSettings(resolution=512, min_component_faces=0)
            job = MeshJob.start(archive=path, output=root, settings=settings)
            job.cancel()
            self.assertIsNotNone(job.poll())
            self.assertFalse((job.directory / "mesh.ply").exists())
            self.assertFalse((job.directory / "report.json").exists())


if __name__ == "__main__":
    unittest.main()
