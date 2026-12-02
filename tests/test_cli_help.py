"""Completeness and layout of the command line help."""

import argparse
import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from yamcps.cli import main
from yamcps.cli_parser import build_parser, package_version


def _parsers(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ("yamcps",)
) -> list[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    found = [(path, parser)]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                found.extend(_parsers(child, (*path, name)))
    return found


class CommandLineHelpTest(unittest.TestCase):
    """Every command, action and option documents itself in English."""

    def setUp(self) -> None:
        columns = patch.dict(os.environ, {"COLUMNS": "80"})
        columns.start()
        self.addCleanup(columns.stop)
        self.parsers = _parsers(build_parser())

    def test_walks_every_command(self) -> None:
        commands = {" ".join(path) for path, _ in self.parsers}
        for command in (
            "yamcps serve",
            "yamcps connectors list",
            "yamcps connectors search",
            "yamcps connectors install",
            "yamcps connectors uninstall",
            "yamcps secrets rotate-token",
            "yamcps configs edit",
            "yamcps models download",
            "yamcps client-config",
            "yamcps doctor",
            "yamcps new-plugin",
        ):
            self.assertIn(command, commands)

    def test_every_parser_has_a_description(self) -> None:
        for path, parser in self.parsers:
            with self.subTest(command=" ".join(path)):
                self.assertTrue(parser.description)

    def test_every_option_and_subcommand_has_help(self) -> None:
        for path, parser in self.parsers:
            for action in parser._actions:
                name = "/".join(action.option_strings) or action.dest
                with self.subTest(command=" ".join(path), argument=name):
                    self.assertTrue(action.help)
                    self.assertNotEqual(action.help, argparse.SUPPRESS)
                if isinstance(action, argparse._SubParsersAction):
                    for choice in action._choices_actions:
                        with self.subTest(command=" ".join(path), subcommand=choice.dest):
                            self.assertTrue(choice.help)

    def test_help_is_english_short_and_without_final_period(self) -> None:
        for path, parser in self.parsers:
            for action in parser._actions:
                name = "/".join(action.option_strings) or action.dest
                with self.subTest(command=" ".join(path), argument=name):
                    text = str(action.help)
                    self.assertTrue(text.isascii())
                    self.assertTrue(text[0].isupper(), text)
                    self.assertFalse(text.endswith("."), text)

    def test_help_fits_80_columns(self) -> None:
        for path, parser in self.parsers:
            text = parser.format_help()
            with self.subTest(command=" ".join(path)):
                self.assertTrue(text.isascii())
                for line in text.splitlines():
                    self.assertLessEqual(len(line), 80, line)

    def test_help_shows_meaningful_defaults(self) -> None:
        serve = dict((" ".join(path), parser) for path, parser in self.parsers)["yamcps serve"]
        text = " ".join(serve.format_help().split())
        self.assertIn("(default: 8000)", text)
        self.assertIn("(default: stdio)", text)
        self.assertIn("~/.local/share/yamcps/secrets.yamcps-vault", text)
        self.assertNotIn("default: None", text)
        self.assertNotIn("default: False", text)
        self.assertNotIn("default: []", text)

    def test_root_help_lists_examples(self) -> None:
        text = build_parser().format_help()
        self.assertIn("examples:\n  yamcps connectors list", text)
        self.assertIn("yamcps serve --transport http --port 8000", text)

    def test_version_prints_package_version(self) -> None:
        output = io.StringIO()
        with (
            patch("sys.argv", ["yamcps", "--version"]),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as exit_,
        ):
            main()
        self.assertEqual(exit_.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"yamcps {package_version()}")

    def test_version_without_installed_distribution(self) -> None:
        from importlib.metadata import PackageNotFoundError

        with patch("yamcps.cli_parser.version", side_effect=PackageNotFoundError("yamcps")):
            self.assertEqual(package_version(), "unknown")


if __name__ == "__main__":
    unittest.main()
