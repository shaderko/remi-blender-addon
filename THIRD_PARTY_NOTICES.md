# Third-party notices

Remi is distributed under GPL-3.0-or-later. Its bundled integrations incorporate the
components below under their respective licenses. Those upstream files retain
their original copyright and license terms; this notice does not relicense
them.

The release includes the corresponding retained source code and license texts,
including the source used to build the platform-specific native binaries.

## Remi mesh texture baker

The GPL-3.0-or-later [remi-bake](https://github.com/shaderko/remi-bake)
Rust extension transfers mesh materials and surface detail to UV textures.
The repository includes its source, dependency lockfile and license.
The installed commit is recorded in `integrations/bake/_native/revision.txt`.

## Remi Gaussian texture baker

The Board bundles a GPL-3.0-or-later Python extension from
[remi-splat-texture](https://github.com/shaderko/remi-splat-texture).
The matching commit is recorded in `integrations/splat_texture/_native/revision.txt`.
The source repository includes the Rust dependency lockfile and license.

## TripoSplat inference and local NCM flow transplant

- Project: [VAST-AI-Research/TripoSplat](https://github.com/VAST-AI-Research/TripoSplat)
- License: MIT; retained at `integrations/triposplat/vendor/LICENSE`
- Snapshot: `model.py`, `triposplat.py`, and the local fork's
  `flow_transplant/faithful_model.py`; exact SHA-256 hashes are recorded in
  `integrations/triposplat/vendor/provenance.json`.

The upstream sources are retained without modification and execute only in an
external Python process. Remi's process client, Blender data adapter, preview,
and UI are separate code. Large model weights are not bundled. Local setup
copies the selected research checkpoint and frozen components; it does not
grant additional redistribution rights for image encoders or other weights.
The optional upstream TripoSplat flow weights are released under the same MIT
license and are downloaded separately; the default Remi NCM checkpoint is a
locally trained derivative. The TripoSplat Gaussian decoder
(`triposplat_vae_decoder_fp16.safetensors`) is part of the MIT-licensed
TripoSplat release.

The MIT grant above covers only VAST-AI's TripoSplat code and weights. The
shared image encoder, FLUX.2 VAE, and background-removal checkpoint distributed
in the same model folder are separate third-party works under their own
licenses, set out below. A TripoSplat notice does not relicense them.

## DINOv3 image encoder (shared TripoSplat weights)

- Project: [facebookresearch/dinov3](https://github.com/facebookresearch/dinov3)
- Model file: `ckpts/clip_vision/dino_v3_vit_h.safetensors`
- License: [DINOv3 License](https://ai.meta.com/resources/models-and-libraries/dinov3-license/);
  retained at `licenses/DINOV3-LICENSE.txt`
- Not bundled in the extension archive; downloaded separately with the model
  bundle.

The DINOv3 License permits commercial use and redistribution under its terms.
It requires providing a copy of the agreement with the weights and prominently
displaying **Built with DINOv3** in related product documentation or UI. Remi
credits DINOv3 in `README.md` and the image-generation guide, and prepared
local model bundles copy the license text into their own `licenses/` folder.
Any published model release must include the same texts.

## FLUX.2 VAE (shared TripoSplat weights)

- Project: [black-forest-labs/flux2](https://github.com/black-forest-labs/flux2)
- Model file: `ckpts/vae/flux2-vae.safetensors`
- License: Apache-2.0; retained at `licenses/APACHE-2.0.txt`
- Not bundled in the extension archive; downloaded separately with the model
  bundle.

The FLUX.2 VAE is published by Black Forest Labs under Apache-2.0. Keep the
distributed file on that release; do not substitute a VAE extracted from the
non-commercial FLUX.2 `[dev]` model weights.

## BiRefNet background removal (shared TripoSplat weights)

- Project: [ZhengPeng7/BiRefNet](https://github.com/ZhengPeng7/BiRefNet)
- Model file: `ckpts/background_removal/birefnet.safetensors`
- License: MIT; retained at `licenses/BIREFNET-MIT.txt`
- Not bundled in the extension archive; downloaded separately with the model
  bundle.

## Iris-3B local image generation

- Project: [speridlabs/iris-3b](https://github.com/speridlabs/iris-3b)
- Snapshot: `adc05b909fb05d4276d26aae5a52b36406b2ef26`
- License: Apache-2.0; retained at `integrations/iris3b/vendor/LICENSE`
- Vendored inference subset: `integrations/iris3b/vendor/iris3b/`
  (config, models under the local `net` package name, flow, text encoder, and
  sampling). The config loader uses PyYAML instead of the training stack's
  OmegaConf dependency; the rest keeps the upstream inference behavior.
- Weights: `speridlabs/iris-3b` on Hugging Face, Apache-2.0. Not bundled; the
  add-on downloads them explicitly.
- Text encoder: [Qwen/Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct),
  revision `ebb281ec70b05090aa6165b016eac8ec08e71b17`, Apache-2.0. Downloaded
  separately and not bundled.
- External runtime dependencies: CUDA PyTorch, transformers, safetensors,
  huggingface_hub, Pillow, numpy, and PyYAML. They are not bundled.

The external worker runs only in the user's configured CUDA/Python environment.
It writes generated images and JSON metadata to the chosen output folder; no
prompts or images are uploaded.

## Spirula Studio (optional external surface tool)

- Project: [harry7557558/spirula-studio](https://github.com/harry7557558/spirula-studio)
- Supported release: `v2026.10.16`, Windows Vulkan x86_64
- License: GPL-3.0
- Corresponding source/license: <https://github.com/harry7557558/spirula-studio/tree/v2026.10.16>
- Official archive SHA-256: `9b83ba6d78a4ace562d2ad2f964d2e3eb15aaa7a78918eab54e44d8a98a649d0`
- Executable SHA-256: `eb57050c90fc046f079d2b788eb62f0cf9639afbe50941ecb4f945d52876bd14`

The executable is **not bundled or redistributed in Remi's extension archive**.
An explicit, online-access-gated installer retrieves the official GitHub release
directly and checks both hashes. The installation retains source/license links
and checksums in `provenance.json`. Remi invokes the tool as a local subprocess;
no scene images are uploaded. Rendering uses Blender; the separate Python worker
uses external numpy, scipy, Pillow, trimesh, and torch (not bundled).

## Splat texture projection

- Files: `integrations/splat_project/` and `blender/splat_projection.py`
- Runtime dependencies: `numpy`, `scipy`, and `Pillow` in the external Python
  environment configured for generation. They are external and not bundled.
- Optional CPU acceleration: `numba` (BSD-2-Clause) and its `llvmlite` dependency
  in that external environment. Neither package, LLVM runtime, nor generated
  machine-code cache is bundled. Source: <https://github.com/numba/numba>.
- Algorithm: UV-space evaluation and optional sparse-octree first-hit ray baking
  of the Gaussian field, normal estimation from
  covariance/density, confidence masking, and texture-space filling. No
  third-party rasterizer or reconstruction implementation is vendored.

## PyMeshLab and MeshLab

- Project: [cnr-isti-vclab/PyMeshLab](https://github.com/cnr-isti-vclab/PyMeshLab)
- Version: `2025.7.post1`
- macOS wheel: `pymeshlab-2025.7.post1-cp313-cp313-macosx_11_0_arm64.whl`
- macOS wheel SHA-256: `841b1fa15fc76ab73e594f4bbfcbe339782b36be67d9387ff5aa5f4ca422e180`
- Windows wheel: `pymeshlab-2025.7.post1-cp313-cp313-win_amd64.whl`
- Windows wheel SHA-256: `25eb2578dd6c4d1b2e0253fb3b4f8f7895e8bb4f3f1236832db0ab58e6a44998`
- License: GPL-3.0
- Corresponding source: <https://github.com/cnr-isti-vclab/PyMeshLab/tree/v2025.7.post1>

Remi distributes the matching unmodified platform wheel from PyPI. Blender installs it into the
extension-managed Python environment; Remi does not download or install Python
packages at runtime. The wheel includes the MeshLab filters and runtime
libraries supplied by the upstream PyMeshLab release. Remi uses it for Alpha
Wrap repair. Its license is retained inside the wheel.

## Remi Remesh

The GPL-3.0-or-later [remi-remesh library](https://github.com/shaderko/remi-remesh)
provides the default voxel remesher, adaptive decimation and LOD generation.
The build records its commit in `integrations/remesh/_native/revision.txt`.
The pybind11 license is included in `licenses/REMI-UV-PYBIND11.txt`.

## Remi UV

The GPL-3.0-or-later [remi-uv library](https://github.com/shaderko/remi-uv)
provides the UV engine. The exact commit is recorded in
`features/uv/engine/_native/revision.txt`. It builds with Eigen 3.4.1
using EIGEN_MPL2_ONLY and pybind11. The corresponding license texts are in
`licenses/REMI-UV-MPL-2.0.txt` and `licenses/REMI-UV-PYBIND11.txt`.

## Instant Meshes core

- Project: [wjakob/instant-meshes](https://github.com/wjakob/instant-meshes)
- Revision: `7b3160864a2e1025af498c84cfed91cbfb613698`
- License: BSD 3-Clause-style terms with the upstream enhancements paragraph
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/LICENSE.txt`

Remi retains only the headless field solver, mesh extraction, topology, BVH,
serialization, and RPly-backed mesh I/O sources needed by the native module.
The standalone application, NanoGUI, GLFW, OpenGL renderer, shaders, resources,
and command-line frontend are not included. Remi's Blender session and pybind11
bridge are separate files outside the vendored source directory. The retained
`src/common.h` replaces TBB's umbrella include with the specific TBB facilities
used by the solver; the field and extraction algorithms are otherwise
unchanged.

## Eigen

- Project: Eigen 3.2.9, from the Instant Meshes/NanoGUI-pinned
  [libigl/eigen](https://github.com/libigl/eigen) fork
- Revision: `c34a9130bc585b288703bd9716d7efae194974e2`
- License: MPL-2.0 and BSD-licensed portions
- License texts: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/eigen/COPYING.MPL2`,
  `COPYING.BSD`, and `COPYING.README`

The retained dense linear algebra and geometry headers include the Apple
Silicon and x86 SSE backends from the same pinned revision. The native target defines `EIGEN_MPL2_ONLY`; a clean build fails if an
LGPL-only Eigen header is introduced. The retained Eigen source is provided
under MPL-2.0 and, as part of the GPL larger work, is additionally distributed
under GPL-3.0-or-later as permitted by MPL-2.0 section 3.3.

## Intel Threading Building Blocks

- Project: Intel Threading Building Blocks 2017.0 via
  [wjakob/tbb](https://github.com/wjakob/tbb)
- Revision: `550c18b1132ae1b06285b2488f0344617c46f0ed`
- License: Apache-2.0
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/tbb/LICENSE`

Remi retains the classic task scheduler source and its header closure, including
the Windows x64 machine headers and MASM routines, and the Linux x64
`linux_intel64.h`, `linux_common.h`, `gcc_ia32_common.h`, and `gcc_itsx.h` headers from the
same pinned revision. The standalone TBB build system, tests, allocator, allocator proxy,
documentation payload, packaging, and unused platform code are omitted. The
retained upstream TBB source files are unmodified and are built by Remi's CMake
target. The upstream snapshot contains no `NOTICE` file.

## Disjoint set

- Project: [wjakob/dset](https://github.com/wjakob/dset)
- Revision: `7967ef0e6041cd9d73b9c7f614ab8ae92e9e587a`
- License: zlib-style permissive license
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/dset/LICENSE.txt`

## Parallel stable sort

- Project: [wjakob/pss](https://github.com/wjakob/pss)
- Revision: `a91da33ea2e22f90d1babfb99c4882c485467af4`
- License: BSD 3-Clause
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/pss/LICENSE.txt`

## PCG32

- Project: [wjakob/pcg32](https://github.com/wjakob/pcg32), based on Melissa
  O'Neill's PCG random number generator
- Revision: `0ef13e68ca0be5506e1cfc0db76831e6f916e9e9`
- License: Apache-2.0
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/pcg32/LICENSE`

## RPly

- Project: RPly 1.1.3 by Diego Nehab
- License: MIT
- License text: `features/retopology/instant_meshes/native/vendor/instant_meshes/ext/rply/LICENSE`

## pybind11

- Project: [pybind/pybind11](https://github.com/pybind/pybind11)
- Version used for the bundled binary: 3.0.1
- License: BSD 3-Clause
- License text: `features/retopology/instant_meshes/native/licenses/pybind11-LICENSE.txt`

pybind11 is a build dependency rather than a vendored source tree, but its
headers are incorporated into the compiled extension, so its binary
redistribution notice is included here.


## IDOL SDK

The local IDOL runtime vendors speridlabs/idol-sdk at commit
`8db700349a5570aac390e4780fa32e3eed6b587a`, matching the pinned Remi Cloud IDOL
source. Licensed under Apache-2.0; the original license and full source integrity
record are in `integrations/idol/vendor/LICENSE` and `integrations/idol/source-lock.json`.
Model weights are separately downloaded from their pinned upstream revisions;
no weights are included in the Blender extension.
