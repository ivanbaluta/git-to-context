# git-to-context (gtc)

[![Latest release](https://img.shields.io/github/v/release/ivanbaluta/git-to-context)](https://github.com/ivanbaluta/git-to-context/releases/latest)
[![CLI tests](https://github.com/ivanbaluta/git-to-context/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ivanbaluta/git-to-context/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License 0BSD](https://img.shields.io/badge/license-0BSD-blue)](LICENSE)

`gtc` turns a project or a set of Git changes into one HTML page. Browse the code, then copy it into [Google AI Studio](https://aistudio.google.com/) or another chat for a second opinion. You can review local changes before you commit or push them.

**[Live demo](https://ivanbaluta.github.io/git-to-context/)** - Review a sample patch in Human view, then switch to LLM view to see what you would copy into a chat.

## Quick start

With Python 3.10+ and Git installed, run these commands from the repository you want to review.

```bash
python -m pip install "git+https://github.com/ivanbaluta/git-to-context.git@v0.1.1"
gtc . --diff HEAD
```

Your browser opens a local report with staged changes, unstaged changes, and new files. If you have no local changes, try `gtc .` to browse the whole project.

In this example, orders of exactly $50 now qualify for free shipping. The report includes the new test before you run `git add` and skips `uv.lock`.

![Human view showing the project tree, the skipped lock file, and the change from > 50 to >= 50 in shipping.py](docs/screenshots/human-view.png)

## Use with Google AI Studio

Pasting the report into a chat shares it with that service. Check for secrets and private data first, including in new files and deleted lines.

1. In **Human** view, check the patch, the full files, and the list of skipped items. Use Ctrl+F to search across the page.
2. Switch to **LLM** view. The page selects the structured text (CXML) for you. Copy it with Ctrl+C or Cmd+C.
3. Paste it into a new chat in Google AI Studio and ask a specific question. For the example above, try "Would the new test fail with the old shipping rule? What other boundary cases should I test?"

<details>
<summary>See the same change in LLM view</summary>

<img src="docs/screenshots/llm-view.png" alt="LLM view with the Git patch, shipping.py, and the new test for a $50 order selected for copying as CXML">

</details>

## Browse a project

```bash
gtc .                                     # Whole project
gtc . --ref main                          # Local branch
gtc https://github.com/karpathy/nanoGPT   # GitHub repository
```

By default, `gtc` writes `<project>.html` to the system temporary directory and opens it in your browser. Use `-o` (`--out`) to choose a path and `--no-open` to skip the browser.

Use `-r` (`--ref`) to inspect a snapshot in a temporary clone without switching branches or including local edits. Local repositories accept a branch, tag, or commit. For GitHub URLs, use a branch or tag.

## Compare revisions

`-d` (`--diff`) takes a single base revision. By default, it compares that revision with the working tree. Use `--ref TARGET --diff BASE` to compare two snapshots without local edits.

The report starts with the patch for tracked files, followed by the full contents of changed and new files that pass the filters. Untracked files appear only as full files. Deleted files appear only in the patch.

```bash
# Compare with the tip of main, including local edits
gtc . --diff main

# Save a review of the latest commit without local edits
gtc . --ref HEAD --diff HEAD~1 -o ../review.html --no-open

# Compare committed changes with the last fetched origin/main
gtc . --ref HEAD --diff origin/main
```

For local repositories, `--ref` and `--diff` use the refs already on disk. Run `git fetch` first if you need the latest remote state.

If the base revision is invalid, `gtc` exits with an error and leaves any previous report untouched. A valid comparison with no changes produces an empty report.

## What gets included

- In a Git repository, `gtc .` includes tracked files and untracked files that Git does not ignore. Outside Git, it scans the directory recursively without applying `.gitignore`.
- By default, `gtc` skips symlinks, binary files, common lock files, and files larger than 50 KiB. Use `--max-bytes` to change the per-file size limit.
- The patch also excludes common lock files and changes where either version exceeds the size limit.
- If a patch contains invalid UTF-8, `gtc` warns you and displays undecodable bytes as `\xNN`. This can happen when a file was converted to UTF-8.

## Development

Clone the repository, install `gtc` in editable mode, and run the CLI tests.

```bash
git clone https://github.com/ivanbaluta/git-to-context.git
cd git-to-context
python -m pip install -e .
python -m unittest discover -s tests -v
```

To preview the demo locally, run `python -m docs.build_demo ../gtc-demo/index.html` from the project root and open the resulting HTML file. The demo uses a temporary Git repository with the shipping example above.

## Related projects

[AI Studio Chat Visualizer](https://github.com/ivanbaluta/aistudio-chat-visualizer) shows your Google AI Studio conversations as a tree. Follow the branches of a code review and tag the chats you want to revisit.

## Credits & License

Based on the original [rendergit](https://github.com/karpathy/rendergit) by Andrej Karpathy.

Licensed under [0BSD](LICENSE).
