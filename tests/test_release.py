"""The image, the files beside it and the entry in the MCP Registry belong to one release."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ReleaseTest(unittest.TestCase):
    def test_one_version_everywhere(self):
        compose = (ROOT / "compose.yaml").read_text()
        version = json.loads((ROOT / "server.json").read_text())["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(re.findall(r"image: ghcr\.io/fluloeo/blacklodge:(\S+)", compose), [version])
        self.assertEqual(re.findall(r"_VERSION: ([\d.]+)\+local", compose), [version])


if __name__ == "__main__":
    unittest.main()
