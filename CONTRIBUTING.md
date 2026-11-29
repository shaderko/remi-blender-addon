# Contributing to Remi

Remi is organized around one rule: a workflow feature may build a candidate
mesh, but only the session may replace the locked scene object or modify its
recovery history. Preserving that boundary keeps large meshes recoverable and
prevents the duplicate-object workflow that Remi Mode replaced.

Read [the architecture guide](docs/session_architecture.md) before changing a
workflow action.

## Find the right owner

| Change | Primary location |
| --- | --- |
| Feature name, actions, UI, validation, progress copy | `features/<feature>/feature.py` |
| Feature settings | `features/<feature>/settings.py` |
| Candidate-building use case | `features/<feature>/service.py` |
| Standalone Blender operator adapter | `features/<feature>/operators.py` |
| Repair algorithm | `features/repair/{boundary,manual,alpha_wrap,volume,guided}.py` |
| SDF Geometry Nodes mechanism | `features/remesh/geometry_nodes.py` |
| Bake images, materials, or Cycles execution | `features/bake/engine.py` |
| Back, Redo, Reset, checkpoint promotion | `workflow/history.py` |
| Automatic plan execution and preset persistence | `workflow/automatic.py`, `workflow/presets.py` |
| Default flow recipe, preset editor, automatic run operator | `app/flow.py` |
| Session action and interactive transactions | `workflow/session.py` |
| Temporary files and crash cleanup | `workflow/disk.py` |
| Blender object copying/loading/cleanup | `blender/session_objects.py` |
| Mesh file import/export | `blender/mesh_exchange.py` |
| Packaged and external tool integrations | `integrations/<tool>/` |
| Application assembly and registration | `app/` |
| Generic panel shell | `app/ui/` |
| Interactive Instant Meshes implementation | `features/retopology/instant_meshes/` |
| Local image generation UI, gallery, and Iris worker | `features/images/`, `integrations/iris3b/` |
| UV algorithms and native xatlas bridge | `features/uv/engine/` |
| Bridge and inner-shell edit tools | `features/edit_tools/` |

The repository root is the Blender extension boundary. Keep Python
implementation inside an owner package; root `__init__.py` should only delegate
registration to `app/`.

## Feature contract

A feature owns its descriptor, controls, messages, and action orchestration.
Its processing dependency is passed through the constructor using one of the
protocols in `features/contracts.py`. Concrete services are assembled explicitly
in `features.create_default_registry()`; Remi deliberately does not scan the
filesystem or mutate the session class at runtime.

For an atomic action:

1. The session writes `pending` and creates an independent working mesh.
2. The feature calls its injected service with that mesh.
3. The service returns a `StageResult` candidate and report; it does not commit.
4. The session validates and swaps the candidate, then promotes `pending` to
   `previous`.
5. Any exception removes transient data and keeps the locked mesh unchanged.

Interactive actions use the same boundary and must finish through
`commit_interactive_step` or `abandon_interactive_step`.

To expose an action to full-flow presets, mark it `automatic=True` and provide
feature-owned `preflight_automatic` and `draw_automatic_settings` methods. It
must be atomic and runnable without gesture payloads. Automatic execution calls
the same feature service through the same session transaction as manual use.

## Adding a workflow feature

1. Create `features/<name>/feature.py`, `service.py`, `settings.py`, and any
   focused mechanisms the feature needs.
2. Add a narrow service protocol to `features/contracts.py` and inject its
   implementation into the feature constructor.
3. Register one explicitly constructed feature in `features/__init__.py`.
4. Return candidates; never replace the session object, write checkpoints, or
   implement Back/Redo inside the feature.
5. Add architecture and Blender regressions for the action, failure cleanup,
   object count, and recovery behavior.

## Stable external contracts

Preserve scene properties, session recovery, and saved-file behavior when
moving implementation. Internal Python module paths are not a public API and
should not be preserved with root forwarding modules.

## Validation

Run the architecture regression while iterating:

```bash
/Applications/Blender.app/Contents/MacOS/Blender \
  --background --factory-startup \
  --python tests/blender_architecture_regression.py
```

Run the complete release gate before handing off a change:

```bash
make test
```

`make build` packages and validates the current host's extension in `dist/`.
`make build-install` also installs and enables the ZIP in your Blender profile.
These targets discover Blender on PATH or in standard macOS/Windows installation
folders, and accept `BLENDER`, `PYTHON`, and `OUT_DIR` overrides. On macOS,
Python defaults to `python3`. Run `make native` after native source changes; it uses
`python3.13` by default (override with `NATIVE_PYTHON`).

The release gate exercises registration, transactions, manual repair,
Back/Redo, UV, baking, edit tools, Instant Meshes, archive construction, and a
real extension installation. A passing build proves those automated paths; it
does not replace interactive viewport testing for UX changes.

For the installed board's normal Blender lifecycle, run:

```powershell
python scripts/release.py smoke-ui --blender "C:\Blender\blender.exe" --artifact "dist\remi-<version>-windows-x64.zip"
```

This installs the ZIP in temporary preferences, saves enablement, launches
Blender normally (without `--factory-startup` or the `.bat` launcher), opens the
board through native F3 search, tests in-card orbit and isolated mesh editing,
then restarts Blender with the saved project and checks disable/re-enable.
The test driver never registers the checkout. Screenshots and reports are kept
under the output directory; the user's ordinary Blender profile is unchanged.

The installed-extension regression executes real voxel remeshing, bundled
MeshLab decimation, UV generation, and all-map baking with user site-packages
disabled. Missing or damaged packaged dependencies are tested separately as an
expected preflight failure before any scene changes.


## Windows builds

Build on Windows x64 with CPython 3.13 x64, CMake, and Visual Studio 2022
Build Tools with **Desktop development with C++** (including the Windows SDK).
Use the official Blender 5.3 Windows x64 ZIP. Python is needed only on
the build machine; users install the finished extension ZIP in Blender.

From the repository root in PowerShell:

```powershell
py -3.13 -m pip install pybind11==2.13.6
py -3.13 scripts/release.py native
py -3.13 scripts/release.py check --blender "C:\Blender\blender.exe"
```

With GNU Make installed, the equivalent commands are:

```powershell
make native NATIVE_PYTHON="C:/path/to/Python313/python.exe"
make test PYTHON="C:/path/to/Python313/python.exe" BLENDER="C:/Blender/blender.exe"
make build PYTHON="C:/path/to/Python313/python.exe" BLENDER="C:/Blender/blender.exe"
make build-install PYTHON="C:/path/to/Python313/python.exe" BLENDER="C:/Blender/blender.exe"
```

Use native Windows Python from PowerShell or Git Bash, not WSL. The default
Windows interpreter is `python`; Blender is discovered automatically.

The release gate runs the source regressions, fetches the checksum-pinned
Windows PyMeshLab wheel, builds `dist/remi-<version>-windows-x64.zip`, validates
its contents, and installs it into a temporary Blender profile with user
site-packages disabled. It then exercises Alpha Wrap, the full remesh-to-bake
flow, textured decimation, and the packaged native modules. No runtime pip
installation is required. Windows ARM64 is not a build target.

The existing **Release check** GitHub Actions matrix still targets Blender
5.1/5.2 for the older branches; those jobs do **not** validate the Blender 5.3
board beta. The board beta is gated locally with Blender 5.3, including the
clean-installed GUI lifecycle test, and currently ships Windows x64 only. Do
not publish legacy CI artifacts as Blender 5.3 builds. CI does not publish or
overwrite GitHub Releases.

The Python release tool also runs on macOS; existing shell commands delegate
to it and require Python 3.11+. Use Python 3.13 for `native`. Builds stage only
the selected platform's native modules and wheel, leaving the source manifest
and other platform binaries intact. Native compiler output is installed into
the corresponding `_native` directories. Missing native modules stop packaging.

## Linux worker builds

Linux x86-64 packaging uses a CPython 3.13 development installation with headers,
CMake, a C++ compiler, and the pinned manylinux_2_35 PyMeshLab wheel. Linux
ARM64 is not a target. Blender's bundled Python lacks development headers;
use a separate ABI-compatible CPython 3.13 to compile the modules. Install
`pybind11==2.13.6` in that isolated build environment. `REMI_BUILD_JOBS=2`
bounds compiler parallelism on small workers (default: four).

```bash
REMI_BUILD_JOBS=2 python3.13 scripts/release.py native
python3 scripts/release.py check --blender /opt/blender/blender
```

The host must provide Blender's Linux system libraries, including X11/GL
loader dependencies even for background mode. The sibling Remi Cloud project
owns its Linux container recipe and provider adapters. A Linux worker test
does not publish a new add-on release or establish support for every desktop.
