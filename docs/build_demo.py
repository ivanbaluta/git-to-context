"""Build the README's shipping example as a standalone GitHub Pages report."""

import argparse
import os
import tempfile
from pathlib import Path

from git_to_context import MAX_DEFAULT_BYTES, collect_diff, render_report, run


HEADER = """
<header>
  <h1 style="margin: 0; font-size: 1.5rem">git-to-context <small>Live demo</small></h1>
  <p style="margin: 0.5rem 0">Orders of exactly $50 now ship for free.
  Review the patch below or switch to <strong>LLM</strong> to copy it with the code and test.</p>
  <code>gtc . --diff HEAD</code> &middot;
  <a href="https://github.com/ivanbaluta/git-to-context#quick-start">Try it on your project</a>
</header>
"""


def build_demo(output: Path) -> None:
    # Keep the sample isolated from the checkout, including any untracked files.
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "checkout"
        repo.mkdir()
        shipping = repo / "shipping.py"
        original = b"def shipping_fee(subtotal):\n    return 0 if subtotal > 50 else 5\n"
        shipping.write_bytes(original)
        run(["git", "init", "-q"], cwd=str(repo))
        # Git still reads the default XDG ignore file without a global config.
        run(["git", "config", "--local", "core.excludesFile", os.devnull], cwd=str(repo))
        run(["git", "add", "shipping.py"], cwd=str(repo))
        run(
            [
                "git", "-c", "user.name=Checkout demo", "-c", "user.email=demo@example.org",
                "commit", "-qm", "Add shipping fee",
            ],
            cwd=str(repo),
        )

        shipping.write_bytes(original.replace(b"> 50", b">= 50"))
        (repo / "tests").mkdir()
        (repo / "tests/test_shipping.py").write_bytes(
            b"from shipping import shipping_fee\n\n\n"
            b"def test_free_shipping_at_threshold():\n"
            b"    assert shipping_fee(50) == 0\n"
        )
        (repo / "uv.lock").write_bytes(
            b'version = 1\nrevision = 3\nrequires-python = ">=3.10"\n\n'
            b'[[package]]\nname = "checkout"\nversion = "0.1.0"\nsource = { virtual = "." }\n'
        )

        infos, patch = collect_diff(repo, "HEAD", MAX_DEFAULT_BYTES, output)
        page = render_report(
            repo.name, infos, patch, "HEAD",
            title="git-to-context - Live demo", header_html=HEADER,
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path to the demo HTML file")
    args = parser.parse_args()
    # The sample must not inherit hooks, exclusions, or a caller's Git index.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    build_demo(args.output)
