"""Tests for the Markdown relative-link, case and anchor checker."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.check_docs_links import check


class DocsLinksTest(unittest.TestCase):
    def make_repo(self, files):
        root = Path(tempfile.mkdtemp(prefix="docs-links-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        return root

    def test_valid_links_anchors_and_directories_pass(self):
        root = self.make_repo({
            "docs/README.md": "# 地图\n\n[架构](architecture/README.md#请求链路) [目录](architecture/)\n",
            "docs/architecture/README.md": "# 请求链路\n\n[返回](../README.md) [外部](https://example.invalid/)\n",
        })
        errors, count = check(root)
        self.assertEqual(errors, [])
        self.assertEqual(count, 3)

    def test_broken_link_and_wrong_case_are_reported(self):
        root = self.make_repo({
            "docs/README.md": "[缺失](missing.md) [大小写](Architecture/README.md)\n",
            "docs/architecture/README.md": "# 架构\n",
        })
        errors, _ = check(root)
        self.assertEqual(len(errors), 2)
        self.assertIn("目标不存在或大小写不符", errors[0])

    def test_missing_anchor_is_reported_and_code_is_ignored(self):
        root = self.make_repo({
            "docs/README.md": "[坏锚点](architecture/README.md#不存在) `[示例](missing.md)`\n\n```\n[x](missing.md)\n```\n",
            "docs/architecture/README.md": "# 架构\n",
        })
        errors, _ = check(root)
        self.assertEqual(len(errors), 1)
        self.assertIn("锚点不存在", errors[0])


if __name__ == "__main__":
    unittest.main()
