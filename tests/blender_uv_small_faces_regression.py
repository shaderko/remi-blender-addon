"""Small valid faces survive native unwrapping across object units."""
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from remi.features.uv.engine.blender_bridge import backend

uv = np.array([[0, 0], [1, 0], [0, 1], [2, 0], [2.0001, 0], [2, .0001]], dtype=np.float32)
tri = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.uint32)
for units in (1e-4, 1, 1e4):
    positions = np.column_stack((uv * units, np.zeros(len(uv)))).astype(np.float32)
    original = positions.copy()
    result = backend().unwrap(positions, tri, resolution=512, gap=4)
    assert np.array_equal(positions, original)
    assert result["stats"]["valid"] and result["stats"]["chart_count"] == 2
    assert result["stats"]["collapsed_triangles"] == 0
    assert backend().validate(positions, tri, result["uvs"], resolution=512, gap=4)["stats"]["valid"]
    ratios = np.linalg.norm(result["uvs"][:, 1] - result["uvs"][:, 0], axis=1)
    np.testing.assert_allclose(ratios[1] / ratios[0], 1e-4, rtol=0.005)
print("REMI_SMALL_FACE_UV_REGRESSION_OK")
