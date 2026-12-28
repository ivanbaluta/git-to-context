# git-to-context (gtc)

`gtc` turns a project or a set of Git changes into one HTML page. Browse the code, then copy it into [Google AI Studio](https://aistudio.google.com/) or another chat for a second opinion. You can review local changes before you commit or push them.

## Installation

Requires Python 3.10+ and Git.

```bash
git clone https://github.com/ivanbaluta/git-to-context.git
cd git-to-context
python -m pip install -e .
```

## Use with Google AI Studio

From your project directory, choose how much context to share.

```bash
gtc .               # Browse the whole project
gtc . --diff HEAD   # Review staged, unstaged, and new files since the last commit
```

1. In **Human** view, check the patch, the full files, and the list of skipped items. Use Ctrl+F to search across the page.
2. Switch to **LLM** view. The page selects the structured text (CXML) for you. Copy it with Ctrl+C or Cmd+C.
3. Paste it into a new chat in Google AI Studio and ask a specific question. For example, "Which behavior changed, and what regression test would catch a mistake here?"

`gtc` builds the report locally. Pasting the text into a chat shares it with that service. Check for secrets and private data first. The report can include new files and deleted lines.

## Browse a project

```bash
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

## Run the tests

After installation, run the CLI tests from the project root.

```bash
python -m unittest discover -s tests -v
```

## Credits & License

Based on the original [rendergit](https://github.com/karpathy/rendergit) by Andrej Karpathy.

Licensed under [0BSD](https://spdx.org/licenses/0BSD.html).
