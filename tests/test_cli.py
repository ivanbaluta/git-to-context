import html
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "git_to_context.py"


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.report = root / "review.html"
        # A Git hook can export GIT_DIR or GIT_INDEX_FILE for the real checkout.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            PYTHONUTF8="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            TMPDIR=str(root),
        )
        self.git("init", "-q")
        self.tracked = self.repo / "пример кода.txt"
        self.tracked.write_text("original\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("private.txt\n", encoding="utf-8")
        self.commit()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True)

    def commit(self):
        self.git("add", ".")
        self.git(
            "-c", "user.name=CLI tests",
            "-c", "user.email=tests@example.org",
            "commit", "-qm", "Test fixture",
        )

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, CLI, ".", "--no-open", "-o", self.report, *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            encoding="utf-8",
        )

    def render(self, *args):
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.context(self.report.read_text(encoding="utf-8"))

    def context(self, page):
        match = re.search(r"<textarea\b[^>]*>(.*?)</textarea>", page, re.DOTALL)
        self.assertIsNotNone(match)
        return html.unescape(match[1])

    def test_full_export_and_diff_respect_ignore_rules(self):
        (self.repo / "new.txt").write_text("new content\n", encoding="utf-8")
        (self.repo / "private.txt").write_text("private content\n", encoding="utf-8")
        full = self.render()
        diff = self.render("--diff", "HEAD")
        self.assertIn("original", full)
        self.assertNotIn("original", diff)
        for context in (full, diff):
            self.assertIn("<source>new.txt</source>", context)
            self.assertIn("new content", context)
            self.assertNotIn("private content", context)

    def test_diff_never_reads_an_ignored_copy_of_a_deleted_file(self):
        self.git("rm", "--cached", "-q", self.tracked.name)
        (self.repo / ".gitignore").write_text(self.tracked.name + "\n", encoding="utf-8")
        self.tracked.write_text("local-only-content\n", encoding="utf-8")
        context = self.render("--diff", "HEAD")
        self.assertIn("-original", context)
        self.assertNotIn(f"<source>{self.tracked.name}</source>", context)
        self.assertNotIn("local-only-content", self.report.read_text(encoding="utf-8"))

    def test_case_only_rename_includes_only_the_new_file(self):
        new_name = self.tracked.name.capitalize()
        self.git("mv", "-f", self.tracked.name, new_name)
        context = self.render("--diff", "HEAD")
        self.assertIn(f"<source>{new_name}</source>", context)
        self.assertNotIn(f"<source>{self.tracked.name}</source>", context)

    def test_diff_includes_staged_and_unstaged_changes(self):
        (self.repo / "staged.txt").write_text("staged line\n", encoding="utf-8")
        self.git("add", "staged.txt")
        self.tracked.write_text("изменение\n", encoding="utf-8")
        context = self.render("--diff", "HEAD")
        self.assertIn("<source>git_diff.patch</source>", context)
        self.assertIn("+staged line", context)
        self.assertIn("+изменение", context)
        self.assertIn("<source>staged.txt</source>", context)
        self.assertIn("<source>пример кода.txt</source>", context)

    def test_utf8_character_split_at_binary_sample_boundary(self):
        text = "a" * 8191 + "я"
        self.tracked.write_text(text, encoding="utf-8")
        self.assertIn(text, self.render())

    def test_diff_can_read_a_patch_after_conversion_to_utf8(self):
        legacy = self.repo / "legacy.txt"
        legacy.write_bytes("старый текст\n".encode("cp1251"))
        self.commit()
        legacy.write_text("новый текст\n", encoding="utf-8")
        self.tracked.write_text("other change\n", encoding="utf-8")
        result = self.cli("--diff", "HEAD")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("non-UTF-8", result.stderr)
        context = self.context(self.report.read_text(encoding="utf-8"))
        self.assertIn(r"-\xf1\xf2", context)
        self.assertIn("+новый текст", context)
        self.assertIn("+other change", context)

    def test_crlf_patch_has_no_extra_blank_lines(self):
        self.tracked.write_bytes(b"first\r\nbefore\r\n")
        self.commit()
        self.tracked.write_bytes(b"first\r\nafter\r\n")
        context = self.render("--diff", "HEAD")
        self.assertIn(" first\n-before\n+after\n", context)

    def test_diff_does_not_include_its_previous_output(self):
        self.report = self.repo / "report.html"
        self.report.write_text("old report", encoding="utf-8")
        context = self.render("--diff", "HEAD")
        self.assertNotIn("old report", context)
        self.assertNotIn("report.html", context)

    def test_diff_filters_modified_and_deleted_files(self):
        excluded = ("uv.lock", "yarn.lock", "large.txt", "deleted.txt", "image.png")
        for name in excluded:
            content = "x" * 40 if name.endswith(".txt") else "old content"
            (self.repo / name).write_text(content, encoding="utf-8")
        self.commit()
        (self.repo / "uv.lock").write_text("lock update", encoding="utf-8")
        (self.repo / "image.png").write_bytes(b"image")
        (self.repo / "large.txt").write_text("y" * 50, encoding="utf-8")
        (self.repo / "yarn.lock").unlink()
        (self.repo / "deleted.txt").unlink()
        self.tracked.unlink()
        context = self.render("--diff", "HEAD", "--max-bytes", "32")
        self.assertIn("-original", context)
        self.assertNotIn("<source>пример кода.txt</source>", context)
        for name in excluded:
            self.assertNotIn(name, context)

    def test_diff_handles_long_lists_of_included_and_excluded_paths(self):
        # Either list alone would exceed the Windows command line limit.
        folder = self.repo / "assets" / "application" / "images" / "sprites"
        folder.mkdir(parents=True)
        for i in range(450):
            name = f"example-icon-with-a-long-descriptive-name-{i:04}"
            (folder / f"{name}.png").write_bytes(b"image")
            (folder / f"{name}.txt").write_text(f"item-{i}\n", encoding="utf-8")
        self.git("add", "assets")
        context = self.render("--diff", "HEAD")
        self.assertNotIn(".png", context)
        lines = re.findall(r"^\+item-(\d+)$", context, re.MULTILINE)
        self.assertCountEqual(map(int, lines), range(450))

    def test_file_directory_swaps_do_not_bypass_patch_filters(self):
        folder = self.repo / "folder"
        folder.mkdir()
        (folder / "uv.lock").write_text("old lock", encoding="utf-8")
        self.commit()
        (folder / "uv.lock").unlink()
        folder.rmdir()
        folder.write_text("new file", encoding="utf-8")
        self.tracked.unlink()
        self.tracked.mkdir()
        (self.tracked / "uv.lock").write_text("new lock", encoding="utf-8")
        (self.tracked / "code.txt").write_text("new code", encoding="utf-8")
        self.git("add", ".")
        context = self.render("--diff", "HEAD")
        self.assertNotIn("uv.lock", context)
        self.assertIn("-original", context)
        self.assertIn("+new file", context)
        self.assertEqual(context.count("+new code"), 1)

    def test_filtered_deletion_is_reported_as_skipped(self):
        lock = self.repo / "uv.lock"
        lock.write_text("old lock\n", encoding="utf-8")
        self.commit()
        lock.unlink()
        result = self.cli("--diff", "HEAD")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("No changes", result.stderr)
        self.assertIn("1 skipped", result.stderr)
        page = self.report.read_text(encoding="utf-8")
        self.assertIn("uv.lock", page)
        self.assertNotIn("uv.lock", self.context(page))

    def test_truncated_file_keeps_new_content_but_skips_oversized_patch(self):
        self.tracked.write_text("large old content" * 5, encoding="utf-8")
        self.commit()
        self.tracked.write_text("small", encoding="utf-8")
        context = self.render("--diff", "HEAD", "--max-bytes", "32")
        self.assertIn("small", context)
        self.assertNotIn("large old content", context)
        self.assertNotIn("git_diff.patch", context)

    def test_ref_diff_uses_only_committed_changes(self):
        self.tracked.write_text("committed\n", encoding="utf-8")
        self.commit()
        self.tracked.write_text("local edit", encoding="utf-8")
        context = self.render("--ref", "HEAD", "--diff", "HEAD~1")
        self.assertIn("-original", context)
        self.assertIn("+committed", context)
        self.assertNotIn("local edit", context)
        self.assertEqual(self.tracked.read_text(encoding="utf-8"), "local edit")

    def test_ref_checkout_is_isolated_from_git_hook_environment(self):
        self.tracked.write_text("current\n", encoding="utf-8")
        self.commit()
        self.git("branch", "-M", "main")
        git_dir = self.repo / ".git"
        self.env.update(
            GIT_DIR=str(git_dir),
            GIT_WORK_TREE=str(self.repo),
            GIT_INDEX_FILE=str(git_dir / "index"),
        )
        context = self.render("--ref", "HEAD~1")
        self.assertEqual((git_dir / "HEAD").read_text().strip(), "ref: refs/heads/main")
        self.assertEqual(self.tracked.read_text(encoding="utf-8"), "current\n")
        self.git("diff", "--cached", "--quiet", "HEAD")
        self.assertIn("original", context)

    def test_diff_base_can_be_another_local_branch_in_a_temporary_clone(self):
        self.git("branch", "review-base")
        self.tracked.write_text("committed\n", encoding="utf-8")
        self.commit()
        context = self.render("--ref", "HEAD", "--diff", "review-base")
        self.assertIn("-original", context)
        self.assertIn("+committed", context)

    def test_local_clone_preserves_remote_tracking_refs_for_target_and_base(self):
        self.git("branch", "-M", "main")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.tracked.write_text("local commit\n", encoding="utf-8")
        self.commit()
        snapshot = self.render("--ref", "origin/main")
        self.assertIn("original", snapshot)
        self.assertNotIn("local commit", snapshot)
        context = self.render("--ref", "HEAD", "--diff", "origin/main")
        self.assertIn("-original", context)
        self.assertIn("+local commit", context)

    def test_missing_parent_of_selected_ref_does_not_fall_back_to_origin_head(self):
        self.tracked.write_text("second commit", encoding="utf-8")
        self.commit()
        result = self.cli("--ref", "HEAD~1", "--diff", "HEAD~1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.report.exists())

    def test_clean_diff_succeeds(self):
        self.assertNotIn("<source>", self.render("--diff", "HEAD"))

    def test_diff_rejects_ranges_instead_of_mixing_working_files_with_commits(self):
        for diff_range in ("HEAD..HEAD", "HEAD...HEAD"):
            with self.subTest(diff_range=diff_range):
                result = self.cli("--diff", diff_range)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--ref", result.stderr)
                self.assertFalse(self.report.exists())

    def test_invalid_base_does_not_write_report(self):
        result = self.cli("--diff", "missing-ref")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing-ref", result.stderr)
        self.assertNotIn("No changes", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.report.exists())
        self.report.write_text("previous report", encoding="utf-8")
        self.assertNotEqual(self.cli("--diff", "missing-ref").returncode, 0)
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous report")
