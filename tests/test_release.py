"""The image, the files beside it and the entry in the MCP Registry belong to one release."""

import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from nextstack import text_vector

ROOT = Path(__file__).resolve().parent.parent


class ReleaseTest(unittest.TestCase):
    def test_one_version_everywhere(self):
        compose = (ROOT / "compose.yaml").read_text()
        version = json.loads((ROOT / "server.json").read_text())["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(re.findall(r"image: ghcr\.io/fluloeo/blacklodge:(\S+)", compose), [version])
        self.assertEqual(re.findall(r"_VERSION: ([\d.]+)\+local", compose), [version])

    def test_the_search_model_reports_nothing(self):
        seen = []
        runtime = MagicMock()
        runtime.InferenceSession.side_effect = lambda *_, **__: seen.append(os.environ.get("ORT_DISABLE_TELEMETRY"))
        modules = {"onnxruntime": runtime, "tokenizers": MagicMock(), "numpy": MagicMock()}
        with (
            patch.dict(os.environ),
            patch.dict("sys.modules", modules),
            patch.object(text_vector, "ARTIFACTS", {}),
        ):
            os.environ.pop("ORT_DISABLE_TELEMETRY", None)
            text_vector.load(ROOT)
        self.assertEqual(seen, ["1"])


if __name__ == "__main__":
    unittest.main()
