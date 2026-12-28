#!/usr/bin/env python3
"""
Flatten a GitHub repo into a single static HTML page for fast skimming and Ctrl+F.
"""

from __future__ import annotations
import argparse
import codecs
import errno
import html
import os
import pathlib
import subprocess
import sys
import tempfile
import webbrowser
from contextlib import nullcontext
from dataclasses import dataclass
from typing import List

# External deps
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_for_filename, TextLexer
import markdown

MAX_DEFAULT_BYTES = 50 * 1024
BINARY_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".svg",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
    ".mp3",
    ".mp4",
    ".mov",
    ".avi",
    ".mkv",
    ".wav",
    ".ogg",
    ".flac",
    ".ttf",
    ".otf",
    ".eot",
    ".woff",
    ".woff2",
    ".so",
    ".dll",
    ".dylib",
    ".class",
    ".jar",
    ".exe",
    ".bin",
}
MARKDOWN_EXTENSIONS = {".md", ".markdown", ".mdown", ".mkd", ".mkdn"}
# Common lock files that consume too many LLM tokens
LOCK_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lockb",
    "poetry.lock",
    "uv.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "Gemfile.lock",
    "composer.lock",
    "mix.lock",
    "flake.lock",
}


@dataclass
class FileInfo:
    path: pathlib.Path  # absolute path on disk
    rel: str  # path relative to repo root (slash-separated)
    size: int
    skip_reason: str | None


def run(
    cmd: List[str], cwd: str | None = None, input_text: str | None = None
) -> bytes:
    # A hook's repository settings would redirect even a temporary checkout
    # back to the caller's working tree or index.
    env = os.environ.copy()
    for key in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    ):
        env.pop(key, None)
    # Decode in the caller. On Windows a decoding error in a subprocess reader
    # thread can otherwise leave stdout as None.
    return subprocess.run(
        cmd, cwd=cwd, env=env, check=True, capture_output=True,
        input=input_text.encode("utf-8") if input_text is not None else None,
    ).stdout


def git_clone(
    url: str, dst: str, ref: str | None = None, full_history: bool = False
) -> None:
    """Clone a git repository, optionally at a specific branch or with full history for diffing."""
    cmd = ["git", "clone"]
    if not full_history:
        cmd.extend(["--depth", "1"])
    if ref:
        cmd.extend(["--branch", ref])
    cmd.extend([url, dst])
    run(cmd)


def git_head_commit(repo_dir: str) -> str:
    try:
        return run(["git", "rev-parse", "HEAD"], cwd=repo_dir).decode().strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "(unknown)"


def resolve_diff_base(repo_dir: pathlib.Path, ref: str, is_url: bool) -> str:
    """Pin both diff passes to the same commit, even if the branch moves."""
    commands = [
        ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"]
    ]
    if is_url:
        # Only fall back to an exact branch. HEAD~1 must refer to the checkout.
        commands.append(
            ["git", "show-ref", "--verify", "--hash", f"refs/remotes/origin/{ref}"]
        )
    for cmd in commands:
        try:
            return run(cmd, cwd=str(repo_dir)).decode().strip()
        except subprocess.CalledProcessError as exc:
            error = exc.stderr.decode(errors="replace").strip()
    raise ValueError(f"Cannot resolve --diff base '{ref}'. {error}")


def bytes_human(n: int) -> str:
    """Human-readable bytes: 1 decimal for KiB and above, integer for B."""
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    f = float(n)
    i = 0
    while f >= 1024.0 and i < len(units) - 1:
        f /= 1024.0
        i += 1
    if i == 0:
        return f"{int(f)} {units[i]}"
    else:
        return f"{f:.1f} {units[i]}"


def looks_binary(path: pathlib.Path) -> bool:
    try:
        with path.open("rb") as f:
            chunk = f.read(8192)
        # The sample can end in the middle of a multi-byte character.
        codecs.getincrementaldecoder("utf-8")().decode(chunk, final=len(chunk) < 8192)
        return b"\x00" in chunk
    except (OSError, UnicodeDecodeError):
        return True


def skip_reason(path: pathlib.Path, size: int, max_bytes: int) -> str | None:
    if path.name in LOCK_FILES:
        return "lock_file"
    if size > max_bytes:
        return "too_large"
    if path.suffix.lower() in BINARY_EXTENSIONS:
        return "binary"
    return None


def get_git_files(repo_root: pathlib.Path, *, untracked_only: bool = False) -> set[str]:
    cmd = ["git", "ls-files", "-z", "--others", "--exclude-standard"]
    if not untracked_only:
        cmd.append("--cached")
    try:
        return set(run(cmd, cwd=str(repo_root)).decode().split("\0")) - {""}
    except (FileNotFoundError, subprocess.CalledProcessError):
        if untracked_only or (repo_root / ".git").exists():
            raise
        return {
            p.relative_to(repo_root).as_posix()
            for p in repo_root.rglob("*") if p.is_file() and ".git" not in p.parts
        }


def collect_files(
    repo_root: pathlib.Path, max_bytes: int, paths: set[str], out_path: pathlib.Path
) -> List[FileInfo]:
    infos: List[FileInfo] = []
    for rel in sorted(paths):
        p = repo_root / rel
        if p == out_path or p.is_symlink() or not p.is_file():
            continue
        size = p.stat().st_size
        reason = skip_reason(p, size, max_bytes)
        if not reason and looks_binary(p):
            reason = "binary"
        infos.append(FileInfo(p, rel, size, reason))
    return infos


def read_patch(cmd: List[str], cwd: str, paths: List[str]) -> bytes:
    """Split literal paths only when the OS rejects the command line length."""
    if not paths:
        return b""
    try:
        return run(cmd + paths, cwd=cwd)
    except OSError as exc:
        too_long = exc.errno == errno.E2BIG or getattr(exc, "winerror", None) == 206
        if not too_long or len(paths) == 1:
            raise
    mid = len(paths) // 2
    return read_patch(cmd, cwd, paths[:mid]) + read_patch(cmd, cwd, paths[mid:])


def collect_diff(
    repo_root: pathlib.Path, diff_ref: str, max_bytes: int, out_path: pathlib.Path
) -> tuple[List[FileInfo], str]:
    """Collect working files and a patch scoped to the same directory and filters."""
    cwd = str(repo_root)
    diff = [
        "git", "--literal-pathspecs", "-c", "core.quotePath=false", "diff", "--relative",
        "--no-ext-diff", "--no-textconv", "--no-color",
    ]
    base = [diff_ref, "--"]
    # With renames split, each raw record has exactly one NUL-delimited path.
    raw = run(diff + ["--raw", "--no-abbrev", "--no-renames", "-z"] + base + ["."], cwd=cwd)
    fields = iter(raw.decode().split("\0")[:-1])
    patch_paths = set()
    directories = set()
    deleted = set()
    old_blobs = {}
    for header in fields:
        rel = next(fields)
        directories.update(pathlib.PurePosixPath(rel).parents)
        old_mode, new_mode, old_id, _, status = header[1:].split()
        if {old_mode, new_mode} & {"120000", "160000"}:
            continue  # Symlinks and submodules
        patch_paths.add(rel)
        if status == "D":
            deleted.add(rel)
        if status != "A":
            old_blobs[rel] = old_id

    # A deleted path can still exist as an ignored local file after git rm --cached.
    paths = (patch_paths - deleted) | get_git_files(repo_root, untracked_only=True)
    infos = collect_files(repo_root, max_bytes, paths, out_path)
    patch_paths.difference_update(i.rel for i in infos if i.skip_reason)
    if out_path.is_relative_to(repo_root):
        patch_paths.discard(out_path.relative_to(repo_root).as_posix())

    # Deleted and truncated files can still contribute their entire old contents.
    if old_blobs:
        sizes = run(
            ["git", "cat-file", "--batch-check=%(objectsize)"],
            cwd=cwd,
            input_text="\n".join(old_blobs.values()) + "\n",
        ).splitlines()
        for rel, size in zip(old_blobs, sizes, strict=True):
            reason = skip_reason(pathlib.Path(rel), int(size), max_bytes)
            if reason:
                patch_paths.discard(rel)
                if rel in deleted and rel not in paths:
                    infos.append(FileInfo(repo_root / rel, rel, int(size), reason))

    # Even literal Git paths match descendants. When a file becomes a directory
    # or vice versa, keep each side from pulling in filtered paths on the other.
    if any(str(d) in patch_paths for d in directories):
        diff.append("--no-renames")
        patch_bytes = read_patch(
            diff + ["--diff-filter=D"] + base, cwd, sorted(patch_paths & deleted)
        )
        patch_bytes += read_patch(
            diff + ["--diff-filter=d"] + base, cwd, sorted(patch_paths - deleted)
        )
    else:
        patch_bytes = read_patch(diff + base, cwd, sorted(patch_paths))
    try:
        patch = patch_bytes.decode("utf-8")
    except UnicodeDecodeError:
        print("Warning: Escaping non-UTF-8 bytes in the Git patch.", file=sys.stderr)
        patch = patch_bytes.decode("utf-8", errors="backslashreplace")
    return infos, patch.replace("\r\n", "\n")


def generate_tree_from_infos(infos: List[FileInfo], root_name: str) -> str:
    """
    Generate an ASCII directory tree based only on the files that passed filtering.
    """
    if not infos:
        return f"{root_name}\n└── (empty)"

    tree_dict = {}
    for info in infos:
        parts = info.rel.split("/")
        current = tree_dict
        for part in parts:
            current = current.setdefault(part, {})

    lines = [root_name]

    def walk(node: dict, prefix: str = ""):
        # Sort entries: directories (having children) first, then files alphabetically
        entries = sorted(node.items(), key=lambda x: (not bool(x[1]), x[0].lower()))
        for i, (name, children) in enumerate(entries):
            is_last = i == len(entries) - 1
            branch = "└── " if is_last else "├── "
            lines.append(prefix + branch + name)
            if children:
                extension = "    " if is_last else "│   "
                walk(children, prefix + extension)

    walk(tree_dict)
    return "\n".join(lines)


def read_text(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def render_markdown_text(md_text: str) -> str:
    return markdown.markdown(md_text, extensions=["fenced_code", "tables", "toc"])  # type: ignore


def highlight_code(text: str, filename: str, formatter: HtmlFormatter) -> str:
    try:
        lexer = get_lexer_for_filename(filename, stripall=False)
    except Exception:
        lexer = TextLexer(stripall=False)
    return highlight(text, lexer, formatter)


def slugify(path_str: str) -> str:
    # Simple slug: keep alnum, dash, underscore; replace others with '-'
    out = []
    for ch in path_str:
        if ch.isalnum() or ch in {"-", "_"}:
            out.append(ch)
        else:
            out.append("-")
    return "".join(out)


def generate_cxml_text(rendered: List[FileInfo], patch_text: str = "") -> str:
    """Generate CXML format text for LLM consumption, optionally including a git patch."""
    lines = ["<documents>"]

    if patch_text.strip():
        lines.append('<document index="0">')
        lines.append("<source>git_diff.patch</source>")
        lines.append("<document_content>")
        lines.append(patch_text)
        lines.append("</document_content>")
        lines.append("</document>")

    for index, i in enumerate(rendered, 1):
        lines.append(f'<document index="{index}">')
        lines.append(f"<source>{i.rel}</source>")
        lines.append("<document_content>")

        try:
            text = read_text(i.path)
            lines.append(text)
        except Exception as e:
            lines.append(f"Failed to read: {str(e)}")

        lines.append("</document_content>")
        lines.append("</document>")

    lines.append("</documents>")
    return "\n".join(lines)


def build_html(
    source_name: str,
    repo_dir: pathlib.Path,
    head_commit: str,
    infos: List[FileInfo],
    patch_text: str = "",
    diff_ref: str = "",
) -> str:
    source = html.escape(source_name)
    header = f"""
        <div><strong>Repository:</strong> <a href="{source}">{source}</a></div>
        <small><strong>HEAD commit:</strong> {html.escape(head_commit)}</small>
    """
    return render_report(
        repo_dir.name, infos, patch_text, diff_ref,
        title=f"Flattened repo – {source_name}", header_html=header,
    )


def render_report(
    root_name: str,
    infos: List[FileInfo],
    patch_text: str,
    diff_ref: str,
    *,
    title: str,
    header_html: str,
) -> str:
    """Render a report with a trusted header supplied by the caller."""
    formatter = HtmlFormatter(nowrap=False)
    pygments_css = formatter.get_style_defs(".highlight")

    # Stats
    rendered = [i for i in infos if not i.skip_reason]
    skipped_binary = [i for i in infos if i.skip_reason == "binary"]
    skipped_large = [i for i in infos if i.skip_reason == "too_large"]
    skipped_locks = [i for i in infos if i.skip_reason == "lock_file"]

    tree_text = generate_tree_from_infos(rendered, root_name)
    cxml_text = generate_cxml_text(rendered, patch_text)

    toc_items: List[str] = []
    sections: List[str] = []

    if patch_text.strip():
        try:
            lexer = get_lexer_for_filename("dummy.diff", stripall=False)
            code_html = highlight(patch_text, lexer, formatter)
            sections.append(f"""
<section class="file-section" id="file-git-patch">
  <h2>Git Patch <span class="muted">(Changes vs {html.escape(diff_ref)})</span></h2>
  <div class="file-body"><div class="highlight">{code_html}</div></div>
  <div class="back-top"><a href="#top">↑ Back to top</a></div>
</section>
""")
            toc_items.append(
                f'<li><a href="#file-git-patch"><strong>Git Patch</strong></a> <span class="muted">(vs {html.escape(diff_ref)})</span></li>'
            )
        except Exception:
            pass

    for i in rendered:
        anchor = slugify(i.rel)
        toc_items.append(
            f'<li><a href="#file-{anchor}">{html.escape(i.rel)}</a> '
            f'<span class="muted">({bytes_human(i.size)})</span></li>'
        )
    toc_html = "".join(toc_items)

    for i in rendered:
        anchor = slugify(i.rel)
        p = i.path
        ext = p.suffix.lower()
        try:
            text = read_text(p)
            if ext in MARKDOWN_EXTENSIONS:
                body_html = render_markdown_text(text)
            else:
                code_html = highlight_code(text, i.rel, formatter)
                body_html = f'<div class="highlight">{code_html}</div>'
        except Exception as e:
            body_html = (
                f'<pre class="error">Failed to render: {html.escape(str(e))}</pre>'
            )
        sections.append(f"""
<section class="file-section" id="file-{anchor}">
  <h2>{html.escape(i.rel)} <span class="muted">({bytes_human(i.size)})</span></h2>
  <div class="file-body">{body_html}</div>
  <div class="back-top"><a href="#top">↑ Back to top</a></div>
</section>
""")

    # Skips lists
    def render_skip_list(title: str, items: List[FileInfo]) -> str:
        if not items:
            return ""
        lis = [
            f"<li><code>{html.escape(i.rel)}</code> "
            f"<span class='muted'>({bytes_human(i.size)})</span></li>"
            for i in items
        ]
        return (
            f"<details open><summary>{html.escape(title)} ({len(items)})</summary>"
            f"<ul class='skip-list'>\n" + "\n".join(lis) + "\n</ul></details>"
        )

    skipped_html = (
        render_skip_list("Skipped binaries", skipped_binary)
        + render_skip_list("Skipped large files", skipped_large)
        + render_skip_list("Skipped lock files", skipped_locks)
    )

    # HTML with left sidebar TOC
    return f"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, 'Apple Color Emoji','Segoe UI Emoji';
    margin: 0; padding: 0; line-height: 1.45;
  }}
  main.container {{
    box-sizing: border-box;
    width: 100%;
    max-width: 1100px;
    margin: 0 auto;
    padding: 1rem 1rem 0;
    overflow-wrap: anywhere;
  }}
  .meta small {{ color: #666; }}
  .counts {{ margin-top: 0.25rem; color: #333; }}
  .muted {{ color: #777; font-weight: normal; font-size: 0.9em; }}

  /* Layout with sidebar */
  #sidebar {{
    display: none;
    position: sticky; top: 0; align-self: start;
    height: 100vh; overflow: auto;
    border-right: 1px solid #eee; background: #fafbfc;
  }}
  #sidebar .sidebar-inner {{ padding: 0.75rem; }}
  #sidebar h2 {{ margin: 0 0 0.5rem 0; font-size: 1rem; }}

  .toc {{ list-style: none; padding-left: 0; margin: 0; overflow-x: auto; }}
  .toc li {{ padding: 0.15rem 0; white-space: nowrap; }}
  .toc a {{ text-decoration: none; color: #0366d6; display: inline-block; text-decoration: none; }}
  .toc a:hover {{ text-decoration: underline; }}

  pre {{ background: #f6f8fa; padding: 0.75rem; overflow: auto; border-radius: 6px; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono','Courier New', monospace; }}
  .highlight {{ overflow-x: auto; }}
  .file-section {{ padding: 1rem; border-top: 1px solid #eee; }}
  .file-section h2 {{ margin: 0 0 0.5rem 0; font-size: 1.1rem; }}
  .file-body {{ margin-bottom: 0.5rem; }}
  .file-body img {{ max-width: 100%; height: auto; }}
  .back-top {{ font-size: 0.9rem; }}
  .skip-list code {{ background: #f6f8fa; padding: 0.1rem 0.3rem; border-radius: 4px; }}
  .error {{ color: #b00020; background: #fff3f3; }}

  @media (min-width: 1000px) {{
    .page {{ display: grid; grid-template-columns: 320px minmax(0, 1fr); }}
    #sidebar {{ display: block; }}
    .toc-top {{ display: none; }}
  }}

  :target {{ scroll-margin-top: 8px; }}

  /* View toggle */
  .view-toggle {{
    margin: 1rem 0;
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    align-items: center;
  }}
  .toggle-btn {{
    padding: 0.5rem 1rem;
    border: 1px solid #d1d9e0;
    background: white;
    cursor: pointer;
    border-radius: 6px;
    font-size: 0.9rem;
  }}
  .toggle-btn[aria-pressed="true"] {{
    background: #0366d6;
    color: white;
    border-color: #0366d6;
  }}
  .toggle-btn[aria-pressed="false"]:hover {{
    background: #f6f8fa;
  }}

  /* LLM view */
  textarea#llm-text {{
    box-sizing: border-box;
    width: 100%;
    height: 70vh;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 0.85em;
    border: 1px solid #d1d9e0;
    border-radius: 6px;
    padding: 1rem;
    resize: vertical;
  }}
  .copy-hint {{
    margin-top: 0.5rem;
    color: #666;
    font-size: 0.9em;
  }}

  /* Pygments */
  {pygments_css}
</style>
</head>
<body>
<a id="top"></a>

<div class="page">
  <nav id="sidebar"><div class="sidebar-inner">
      <h2>Contents ({len(rendered)})</h2>
      <ul class="toc toc-sidebar">
        <li><a href="#top">↑ Back to top</a></li>
        {toc_html}
      </ul>
  </div></nav>

  <main class="container">

    <section>
        <div class="meta">
        {header_html}
        <div class="counts">
            <strong>Total files:</strong> {len(infos)} · <strong>Rendered:</strong> {len(rendered)} · <strong>Skipped:</strong> {len(infos) - len(rendered)}
        </div>
        </div>
    </section>

    <div class="view-toggle">
      <strong>View:</strong>
      <button class="toggle-btn" aria-pressed="true" aria-controls="human-view">👤 Human</button>
      <button class="toggle-btn" aria-pressed="false" aria-controls="llm-view">🤖 LLM</button>
    </div>

    <div id="human-view">
      <section>
        <h2>Directory tree</h2>
        <pre>{html.escape(tree_text)}</pre>
      </section>

      <section class="toc-top">
        <h2>Table of contents ({len(rendered)})</h2>
        <ul class="toc">{toc_html}</ul>
      </section>

      <section>
        <h2>Skipped items</h2>
        {skipped_html}
      </section>

      {"".join(sections)}
    </div>

    <div id="llm-view" hidden>
      <section>
        <h2 id="llm-title">🤖 LLM View - CXML Format</h2>
        <p>Copy the text below and paste it to an LLM for analysis:</p>
        <textarea id="llm-text" readonly aria-labelledby="llm-title">{html.escape(cxml_text)}</textarea>
        <div class="copy-hint">
          💡 <strong>Tip:</strong> Click in the text area and press Ctrl+A (Cmd+A on Mac) to select all, then Ctrl+C (Cmd+C) to copy.
        </div>
      </section>
    </div>
  </main>
</div>

<script>
// Markdown can contain its own buttons and headings with matching IDs.
const report = document.querySelector('main.container');
const buttons = report.querySelectorAll(':scope > .view-toggle > button');
function showView(id) {{
  for (const button of buttons) {{
    const panel = report.querySelector(':scope > #' + button.getAttribute('aria-controls'));
    panel.hidden = panel.id !== id;
    button.setAttribute('aria-pressed', String(!panel.hidden));
  }}
  if (id === 'llm-view') {{
    const textArea = report.querySelector(':scope > #llm-view textarea');
    textArea.focus({{ preventScroll: true }});
    textArea.select();
  }}
}}
for (const button of buttons) {{
  button.addEventListener('click', () => showView(button.getAttribute('aria-controls')));
}}
// Reveal the target before the browser follows a file link from LLM view.
document.getElementById('sidebar').addEventListener('click', event => {{
  if (event.target.closest('a[href^="#file-"]')) showView('human-view');
}});
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Flatten a GitHub repo or local directory to a single HTML page"
    )
    ap.add_argument("source", help="GitHub repo URL or local directory path")
    ap.add_argument(
        "-r",
        "--ref",
        help="Render a branch or tag, or a commit in a local repository",
    )
    ap.add_argument(
        "-d",
        "--diff",
        help="Compare with a ref (e.g., HEAD or main), including non-ignored untracked files",
    )
    ap.add_argument(
        "-o", "--out", help="Output HTML file path (default: temporary file)"
    )
    ap.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_DEFAULT_BYTES,
        help="Maximum file size in bytes (default: %(default)s)",
    )
    ap.add_argument(
        "--no-open", action="store_true", help="Don't open the HTML file in browser"
    )
    args = ap.parse_args()

    is_url = args.source.startswith(("http://", "https://", "git@"))
    if not is_url and not pathlib.Path(args.source).is_dir():
        ap.error(f"Directory {args.source} does not exist")
    if args.diff == "" or args.ref == "":
        ap.error("Git references cannot be empty")
    if args.diff and ".." in args.diff:
        ap.error(
            "--diff takes one base revision. "
            "Use --ref TARGET --diff BASE to compare two revisions"
        )
    if args.max_bytes < 0:
        ap.error("--max-bytes must be non-negative")

    try:
        return render(args, is_url)
    except subprocess.CalledProcessError as exc:
        error = exc.stderr.decode(errors="replace").strip()
        print(f"Git error: {error or exc}", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
    return 1


def render(args: argparse.Namespace, is_url: bool) -> int:
    needs_clone = is_url or args.ref is not None
    source = args.source if is_url else str(pathlib.Path(args.source).resolve())
    repo_name = pathlib.Path(source).name
    if is_url:
        repo_name = repo_name.removesuffix(".git")
    default_out = pathlib.Path(tempfile.gettempdir()) / f"{repo_name}.html"
    out_path = pathlib.Path(args.out or default_out).resolve()
    temp = (
        tempfile.TemporaryDirectory(prefix="gtc-review-") if needs_clone else nullcontext()
    )
    with temp as tmpdir:
        repo_dir = pathlib.Path(tmpdir, "repo") if tmpdir else pathlib.Path(source)
        if is_url:
            print(
                f"📁 Cloning {args.source} (ref: {args.ref or 'HEAD'}) to temporary directory...",
                file=sys.stderr,
            )
            git_clone(
                args.source, str(repo_dir), args.ref, full_history=bool(args.diff)
            )
        elif args.ref:
            print(
                f"📁 Cloning local repo to temporary directory to checkout ref '{args.ref}'...",
                file=sys.stderr,
            )
            # Mirror refs so origin/main still names the source's remote-tracking
            # branch. Only the temporary clone gets a detached working tree.
            run(["git", "clone", "--mirror", source, str(repo_dir / ".git")])
            run(["git", "config", "--local", "core.bare", "false"], cwd=str(repo_dir))
            run(["git", "checkout", "--detach", args.ref, "--"], cwd=str(repo_dir))
        else:
            print(f"📁 Using local directory: {repo_dir}", file=sys.stderr)

        head = git_head_commit(str(repo_dir))
        status_msg = (
            f"✓ Ready (HEAD: {head[:8]})"
            if head != "(unknown)"
            else "✓ Ready (Not a git repo or no commits)"
        )
        print(status_msg, file=sys.stderr)

        print(f"📊 Scanning files in {repo_dir}...", file=sys.stderr)
        if args.diff:
            print(f"🔍 Calculating diff against '{args.diff}'...", file=sys.stderr)
            base = resolve_diff_base(repo_dir, args.diff, is_url)
            infos, patch_text = collect_diff(repo_dir, base, args.max_bytes, out_path)
            if not infos and not patch_text.strip():
                print(
                    f"ℹ️  No changes to display compared to '{args.diff}'.", file=sys.stderr
                )
        else:
            infos = collect_files(
                repo_dir, args.max_bytes, get_git_files(repo_dir), out_path
            )
            patch_text = ""

        rendered_count = sum(1 for i in infos if not i.skip_reason)
        skipped_count = len(infos) - rendered_count
        print(
            f"✓ Found {len(infos)} files total ({rendered_count} will be rendered, {skipped_count} skipped)",
            file=sys.stderr,
        )

        print(f"🔨 Generating HTML...", file=sys.stderr)
        html_out = build_html(
            source, repo_dir, head, infos, patch_text, args.diff
        )

        print(f"💾 Writing HTML file: {out_path}", file=sys.stderr)
        out_path.write_text(html_out, encoding="utf-8")
        file_size = out_path.stat().st_size
        print(f"✓ Wrote {bytes_human(file_size)} to {out_path}", file=sys.stderr)

        if not args.no_open:
            print(f"🌐 Opening {out_path} in browser...", file=sys.stderr)
            webbrowser.open(out_path.as_uri())

        return 0


if __name__ == "__main__":
    sys.exit(main())
