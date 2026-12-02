"""Exercise tag-derived versions and rebuilding the source distribution without Git."""

import os
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yamcps.server import create_server

verify = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / ".github/workflows/verify_release.py")
)["verify"]


class BuildVersionTests(unittest.TestCase):
    def test_server_announces_installed_version(self):
        """Use package metadata instead of a fixed MCP server version."""
        with patch("yamcps.server.version", return_value="0.2.0") as metadata:
            server = create_server([], secret_values={}, config_values={})
        metadata.assert_called_once_with("yamcps")
        self.assertEqual(server.version, "0.2.0")

    def test_tag_sets_both_archives_and_sdist_rebuild(self):
        """Build successive release tags without changing project metadata."""
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            root.mkdir()
            for name in ("pyproject.toml", "README.md", "LICENSE"):
                shutil.copy2(project / name, root / name)
            shutil.copytree(
                project / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("SETUPTOOLS_SCM_")
            }
            env.update(
                GIT_AUTHOR_NAME="Test",
                GIT_AUTHOR_EMAIL="test@example.com",
                GIT_COMMITTER_NAME="Test",
                GIT_COMMITTER_EMAIL="test@example.com",
            )

            def run(*args):
                subprocess.run(args, cwd=root, env=env, check=True, capture_output=True, text=True)

            run("git", "init")
            run("git", "add", ".")
            run("git", "commit", "-m", "Initial package")
            original = (root / "pyproject.toml").read_bytes()
            tags = (
                "v1.2.0",
                "v1.2.0.dev1",
                "v1.2.0a1",
                "v1.2.0b1",
                "v1.2.0rc1",
                "v1.2.0.post1",
                "v23.12",
                "v42",
                "v0.4.0dev1",
            )
            for index, tag in enumerate(tags):
                with self.subTest(tag=tag):
                    if index:
                        run("git", "commit", "--allow-empty", "-m", "Next release")
                    run("git", "tag", tag)
                    output = root / "dist" / tag
                    run(sys.executable, "-m", "build", "--no-isolation", "--outdir", str(output))
                    verify(output, tag)
                    self.assertEqual(original, (root / "pyproject.toml").read_bytes())

                    unpacked = Path(temporary) / "unpacked" / tag
                    with tarfile.open(next(output.glob("*.tar.gz"))) as archive:
                        archive.extractall(unpacked, filter="data")
                    source = next(unpacked.iterdir())
                    subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "build",
                            "--wheel",
                            "--no-isolation",
                            "--outdir",
                            str(output),
                            str(source),
                        ],
                        cwd=unpacked,
                        env=env,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    verify(output, tag)

    def test_commits_after_development_tag_still_build(self):
        """Regression: a commit after a tag such as v0.4.2dev1 must stay buildable."""
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            root.mkdir()
            for name in ("pyproject.toml", "README.md", "LICENSE"):
                shutil.copy2(project / name, root / name)
            shutil.copytree(
                project / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("SETUPTOOLS_SCM_")
            }
            env.update(
                GIT_AUTHOR_NAME="Test",
                GIT_AUTHOR_EMAIL="test@example.com",
                GIT_COMMITTER_NAME="Test",
                GIT_COMMITTER_EMAIL="test@example.com",
            )

            def run(*args):
                subprocess.run(args, cwd=root, env=env, check=True, capture_output=True, text=True)

            run("git", "init")
            run("git", "add", ".")
            run("git", "commit", "-m", "Initial package")
            run("git", "tag", "v0.4.2dev1")
            run("git", "commit", "--allow-empty", "-m", "Work after the tag")
            output = root / "dist"
            run(sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(output))
            wheel = next(output.glob("*.whl")).name
            self.assertTrue(wheel.startswith("yamcps-0.4.2.dev1+g"), wheel)
