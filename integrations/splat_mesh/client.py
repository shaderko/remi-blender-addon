"""Non-blocking local Gaussian-to-mesh client for the bundled Rust executable."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import uuid

from .runtime import sha256, terminate_tree, write_json
from .settings import MeshSettings

UPSTREAM = "https://github.com/shaderko/remi-splat-mesh"
UPSTREAM_REVISION = "3b41b65049e23101f2514c5fa429893bbf1016aa"
ROOT = Path(__file__).resolve().parent
PARTIAL_MESH = "mesh.partial.ply"
PARTIAL_REPORT = "report.partial.json"


def executable_path(target=None):
    if target is None:
        system, machine = platform.system(), platform.machine().lower()
        target = {
            ("Darwin", "arm64"): "macos-arm64",
            ("Windows", "amd64"): "windows-x64",
            ("Windows", "x86_64"): "windows-x64",
            ("Linux", "x86_64"): "linux-x64",
        }.get((system, machine))
    if target not in {"macos-arm64", "windows-x64", "linux-x64"}:
        raise ValueError("Create Mesh is not available on this platform")
    return ROOT / "bin" / target / ("splat-mesh.exe" if target == "windows-x64" else "splat-mesh")


def _tail(path):
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 4096))
            return stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


class MeshJob:
    def __init__(self, process, directory, settings):
        self.process, self.directory, self.settings = process, directory, settings
        self._result = None

    @classmethod
    def start(cls, *, archive, output, settings=None, source=None):
        options = MeshSettings() if settings is None else settings
        if not isinstance(options, MeshSettings):
            raise TypeError("Expected MeshSettings")
        archive = Path(archive).resolve()
        if not archive.is_file():
            raise ValueError(f"Gaussian archive not found: {archive}")
        executable = executable_path()
        if not executable.is_file():
            raise ValueError("The bundled Rust mesher is missing. Reinstall the Remi package for your platform.")
        if os.name != "nt" and not os.access(executable, os.X_OK):
            # Some archive extractors discard executable permission bits.
            try:
                executable.chmod(executable.stat().st_mode | 0o100)
            except OSError as exc:
                raise ValueError("The bundled Rust mesher is not executable. Reinstall Remi.") from exc

        directory = Path(output).resolve() / (datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8])
        directory.mkdir(parents=True, exist_ok=False)
        write_json(directory / "request.json", {
            "archive": str(archive), "source": str(source or ""),
            "settings": options.snapshot(), "revision": UPSTREAM_REVISION,
        })
        with (directory / PARTIAL_REPORT).open("wb") as report, (directory / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [str(executable), str(archive), "-o", str(directory / PARTIAL_MESH),
                 *options.cli_args(), "--json", "--progress"],
                cwd=directory, stdin=subprocess.DEVNULL, stdout=report, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=os.name != "nt",
            )
        return cls(process, directory, options)

    def status(self):
        values = re.findall(r"(?:^|[\r\n])\s*(\d{1,3})%", _tail(self.directory / "worker.log"))
        if values:
            percent = min(100, int(values[-1]))
            return {"phase": f"Building surface · {percent}%", "percent": percent}
        return {"phase": "Starting mesher"}

    def poll(self):
        return self.process.poll()

    def result(self):
        if self._result is not None:
            return self._result
        code = self.poll()
        if code is None:
            raise RuntimeError("Mesh conversion has not finished")
        if code:
            log = _tail(self.directory / "worker.log")
            detail = next((line for line in reversed(log.splitlines()) if line.startswith("splat-mesh: ")), "")
            raise RuntimeError(f"{detail or f'Mesher exited with code {code}'}. See {self.directory / 'worker.log'}")

        partial_mesh = self.directory / PARTIAL_MESH
        partial_report = self.directory / PARTIAL_REPORT
        try:
            if partial_report.stat().st_size > 64 * 1024:
                raise ValueError("Oversized mesher report")
            report = json.loads(partial_report.read_text(encoding="utf-8"))
            with partial_mesh.open("rb") as stream:
                header, remainder = stream.read(4096).split(b"end_header\n", 1)
            vertices = int(re.search(rb"(?m)^element vertex (\d+)$", header)[1])
            triangles = int(re.search(rb"(?m)^element face (\d+)$", header)[1])
            if (not header.startswith(b"ply\nformat binary_little_endian 1.0\n")
                    or not vertices > 0 or not triangles > 0 or not remainder
                    or report.get("vertices") != vertices
                    or report.get("target_vertices") != self.settings.target_vertices
                    or report.get("triangles") != triangles
                    or report.get("resolution") != self.settings.resolution
                    or report.get("level") != self.settings.level
                    or partial_mesh.stat().st_size != len(header) + len(b"end_header\n") + vertices * 12 + triangles * 13):
                raise ValueError("No matching non-empty surface")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise RuntimeError(f"Mesher did not produce a valid surface. See {self.directory / 'worker.log'}") from exc

        mesh = self.directory / "mesh.ply"
        report.update(schema=3, mesher="remi-rust-cpu-v1", revision=UPSTREAM_REVISION,
                      settings=self.settings.snapshot(), vertices=vertices, mesh_sha256=sha256(partial_mesh))
        write_json(self.directory / "report.json", report)
        partial_mesh.replace(mesh)
        partial_report.unlink()
        self._result = mesh
        return mesh

    def cancel(self):
        if self.process.poll() is None:
            terminate_tree(self.process, group=True)
