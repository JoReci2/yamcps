"""Generic plugin extension points: configure_peers, doctor_checks and yamcps.cli commands."""

import argparse
import unittest
from types import MappingProxyType
from unittest.mock import Mock, patch

from yamcps import Check, CommandError, Status
from yamcps.cli_extensions import CLI_GROUP, cli_extensions, register_extension, run
from yamcps.cli_parser import build_parser
from yamcps.connectors import ConnectorError, configure_peers, load
from yamcps.doctor import BUILTIN_COMMANDS, check_cli_extensions, check_plugin_diagnostics
from yamcps.testing import collect_doctor_checks, run_cli


class Plain:
    def __init__(self, identifier: str) -> None:
        self.id = identifier
        self.calls: list[str] = []

    def register(self, server: object) -> None:
        self.calls.append("register")


class Router(Plain):
    def __init__(self) -> None:
        super().__init__("router")
        self.peers: object = None

    def configure_peers(self, peers: object) -> None:
        self.calls.append("peers")
        self.peers = peers


class Source(Plain):
    def __init__(self) -> None:
        super().__init__("source")

    def rag_sources(self) -> list[str]:
        return ["docs"]


class Diagnosed(Plain):
    def __init__(self, checks: object = None) -> None:
        super().__init__("diag")
        self._checks = checks

    def doctor_checks(self) -> object:
        return self._checks


def entry(name: str, target: object = None, *, summary: str | None = "Plugin command") -> Mock:
    dist = Mock()
    dist.metadata = {"Name": f"yamcps-{name}", "Summary": summary}
    item = Mock()
    item.name = name
    item.dist = dist
    item.group = CLI_GROUP
    item.load.return_value = target
    return item


def register_ping(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fail", action="store_true")
    parser.add_argument("--code", type=int, default=0)

    def handler(args: argparse.Namespace) -> int | None:
        if args.fail:
            raise CommandError("ping failed")
        print("pong")
        return args.code or None

    parser.set_defaults(handler=handler)


class PeerTests(unittest.TestCase):
    def test_peers_exclude_self_and_are_read_only(self) -> None:
        router, source = Router(), Source()
        configure_peers([router, source])
        self.assertIsInstance(router.peers, MappingProxyType)
        self.assertEqual(dict(router.peers), {"source": source})  # type: ignore[call-overload]
        with self.assertRaises(TypeError):
            router.peers["x"] = source  # type: ignore[index]

    def test_failure_is_redacted_and_attributed(self) -> None:
        router = Router()
        router.configure_peers = Mock(side_effect=ValueError("token abc"))  # type: ignore[method-assign]
        with self.assertRaisesRegex(ConnectorError, r"'router' peers: token \[hidden\]"):
            configure_peers([router], redact=lambda c, m: m.replace("abc", "[hidden]"))

    def test_async_hook_is_refused(self) -> None:
        router = Router()

        async def hook(peers: object) -> None:
            pass

        router.configure_peers = hook  # type: ignore[method-assign,assignment]
        with self.assertRaisesRegex(ConnectorError, "synchronous"):
            configure_peers([router])

    def test_server_introduces_peers_before_registration(self) -> None:
        router, source = Router(), Source()
        with patch("yamcps.server.load", return_value=[router, source]):
            from yamcps.server import create_server

            create_server(["router", "source"], secret_values={}, config_values={})
        self.assertEqual(router.calls, ["peers", "register"])
        self.assertIs(router.peers["source"], source)  # type: ignore[index]


class DoctorHookTests(unittest.TestCase):
    def test_checks_are_prefixed(self) -> None:
        connector = Diagnosed([Check(Status.WARNING, "model", "missing", "download it")])
        self.assertEqual(
            collect_doctor_checks(connector),
            [Check(Status.WARNING, "diag/model", "missing", "download it")],
        )

    def test_invalid_results_and_failures_become_errors(self) -> None:
        broken = Diagnosed()
        broken.doctor_checks = Mock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
        for connector, detail in (
            (Diagnosed(["not a check"]), "must return yamcps.Check"),
            (broken, "RuntimeError: boom"),
        ):
            [check] = check_plugin_diagnostics([connector])
            self.assertEqual(check.status, Status.ERROR)
            self.assertIn(detail, check.detail)

    def test_async_hook_is_an_error(self) -> None:
        connector = Diagnosed()

        async def hook() -> list[Check]:
            return []

        connector.doctor_checks = hook  # type: ignore[method-assign,assignment]
        [check] = check_plugin_diagnostics([connector])
        self.assertIn("synchronous", check.detail)

    def test_peers_are_introduced_before_checks(self) -> None:
        router, source = Router(), Source()
        self.assertEqual(check_plugin_diagnostics([router, source]), [])
        self.assertIn("source", router.peers)  # type: ignore[operator]

    def test_failing_peers_hook_is_reported(self) -> None:
        router = Router()
        router.configure_peers = Mock(side_effect=ValueError("bad"))  # type: ignore[method-assign]
        [check] = check_plugin_diagnostics([router])
        self.assertEqual((check.status, check.subject), (Status.ERROR, "plugins peers"))


class CliExtensionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = [entry("ping", register_ping)]
        patcher = patch("yamcps.cli_extensions.entry_points", side_effect=self._entries)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _entries(self, *, group: str) -> list[Mock]:
        self.assertEqual(group, CLI_GROUP)
        return self.entries

    def test_builtin_names_match_the_parser(self) -> None:
        parser = build_parser()
        [commands] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        self.assertEqual(set(commands.choices) - {"ping"}, BUILTIN_COMMANDS)

    def test_command_runs_and_prints(self) -> None:
        result = run_cli(["ping"])
        self.assertEqual((result.code, result.stdout), (0, "pong\n"))

    def test_exit_status_and_command_error(self) -> None:
        self.assertEqual(run_cli(["ping", "--code", "3"]).code, 3)
        result = run_cli(["ping", "--fail"])
        self.assertEqual(result.code, 2)
        self.assertIn("yamcps: ping failed", result.stderr)

    def test_other_commands_do_not_import_extensions(self) -> None:
        parser = build_parser(["doctor"])
        self.entries[0].load.assert_not_called()
        self.assertIn("ping", parser.format_help())
        self.assertIn("Plugin command", parser.format_help())

    def test_summary_falls_back_to_distribution(self) -> None:
        self.entries = [entry("ping", register_ping, summary=None)]
        self.assertIn("Command provided by yamcps-ping", build_parser().format_help())

    def test_load_failure_exits_with_message(self) -> None:
        self.entries[0].load.side_effect = ImportError("no module")
        result = run_cli(["ping"])
        self.assertEqual(result.code, 2)
        self.assertIn("command 'ping' from yamcps-ping cannot be loaded: no module", result.stderr)

    def test_missing_handler_is_refused(self) -> None:
        self.entries = [entry("ping", lambda parser: None)]
        self.assertIn("sets no handler", run_cli(["ping"]).stderr)

    def test_non_callable_target_is_refused(self) -> None:
        self.entries = [entry("ping", "not callable")]
        self.assertIn("register(parser) function", run_cli(["ping"]).stderr)

    def test_invalid_names_are_ignored_and_reported(self) -> None:
        self.entries = [
            entry("doctor", register_ping),
            entry("Bad_Name", register_ping),
            entry("dup", register_ping),
            entry("dup", register_ping),
            entry("ping", register_ping),
        ]
        problems = {e.name: e.problem for e in cli_extensions(BUILTIN_COMMANDS)}
        self.assertIn("built-in", problems["doctor"] or "")
        self.assertIn("kebab-case", problems["Bad_Name"] or "")
        self.assertIn("several", problems["dup"] or "")
        self.assertIsNone(problems["ping"])
        checks = check_cli_extensions(BUILTIN_COMMANDS)
        self.assertEqual(sorted(check.status for check in checks), ["error"] * 4 + ["ok"])
        self.assertNotIn("Bad_Name", build_parser().format_help())

    def test_invalid_exit_status(self) -> None:
        args = argparse.Namespace(command="ping", handler=lambda args: "nope")
        with self.assertRaisesRegex(CommandError, "invalid exit status"):
            run(args)

    def test_register_extension_wraps_errors(self) -> None:
        [extension] = cli_extensions(BUILTIN_COMMANDS)
        self.entries[0].load.return_value = Mock(side_effect=ValueError("bad args"))
        with self.assertRaisesRegex(CommandError, "bad args"):
            register_extension(extension, argparse.ArgumentParser())


class RemovedRagHookTests(unittest.TestCase):
    def test_connectors_declaring_rag_hooks_are_refused(self) -> None:
        def with_hooks(*hooks: str) -> type:
            namespace = {hook: lambda self, *args: None for hook in hooks}
            return type(
                "Legacy",
                (Plain,),
                {"__init__": lambda self: Plain.__init__(self, "legacy"), **namespace},
            )

        for hooks, message in (
            (("rag_config", "configure_rag"), "rag_config and configure_rag were removed"),
            (("configure_rag",), "configure_rag were removed"),
        ):
            entry_point = Mock()
            entry_point.load.return_value = with_hooks(*hooks)
            with (
                self.subTest(hooks=hooks),
                patch("yamcps.connectors.discover", return_value={"legacy": entry_point}),
                self.assertRaisesRegex(ConnectorError, f"{message}.*yamcps-core-rag"),
            ):
                load(["legacy"])


if __name__ == "__main__":
    unittest.main()
