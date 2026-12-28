import html
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DemoTests(unittest.TestCase):
    def test_demo_contains_only_the_shipping_example(self):
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "site" / "index.html"
            excludes = Path(tmp) / "git" / "ignore"
            excludes.parent.mkdir()
            excludes.write_text("tests/\nuv.lock\n", encoding="utf-8")
            config = Path(tmp) / "gitconfig"
            config.write_text(f'[core]\nexcludesFile = "{excludes.as_posix()}"\n', encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "docs.build_demo", output],
                cwd=project,
                env={
                    **os.environ,
                    "GIT_CONFIG_GLOBAL": str(config),
                    "XDG_CONFIG_HOME": tmp,
                    "TMPDIR": tmp,
                },
                check=True,
            )
            self.assertEqual(list(output.parent.iterdir()), [output])
            page = output.read_text(encoding="utf-8")

        self.assertNotIn(Path(tmp).name, page)
        self.assertIn("uv.lock", page)
        match = re.search(r"<textarea\b[^>]*>(.*?)</textarea>", page, re.DOTALL)
        self.assertIsNotNone(match)
        context = html.unescape(match[1])
        self.assertNotIn(str(project), context)
        self.assertEqual(
            re.findall(r"<source>(.*?)</source>", context),
            ["git_diff.patch", "shipping.py", "tests/test_shipping.py"],
        )
        self.assertIn("-    return 0 if subtotal > 50 else 5", context)
        self.assertIn("+    return 0 if subtotal >= 50 else 5", context)
        self.assertIn("assert shipping_fee(50) == 0", context)
        self.assertNotIn("uv.lock", context)
