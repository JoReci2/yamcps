import asyncio
import hashlib
import socket
import sys

import httpx2
import pytest
from mcp import Client, StdioServerParameters
from mcp.client.extension import advertise
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Request, RequestParams, Result

from yamcps.onboarding import initialize_vault
from yamcps.server import create_server
from yamcps.skills import GetSkillParams
from yamcps.vault import Vault


class ListResult(Result):
    skills: list[dict]


class GetResult(Result):
    skill: dict


async def exercise(target):
    async with Client(target, extensions=[advertise("io.modelcontextprotocol/skills")]) as client:
        result = await client.call_tool("demo_echo", {"message": "Bonjour MCP"})
        assert result.structured_content == {"result": "Bonjour MCP"}
        listed = await client.session.send_request(
            Request(method="skills/list", params=RequestParams()), ListResult
        )
        assert len(listed.skills) == 1
        uri = listed.skills[0]["uri"]
        fetched = await client.session.send_request(
            Request(method="skills/get", params=GetSkillParams(uri=uri)), GetResult
        )
        assert fetched.skill == listed.skills[0]
        resource = fetched.skill["resources"][0]
        content = await client.read_resource(uri)
        data = content.contents[0].text.encode()
        assert hashlib.sha256(data).hexdigest() == resource["digest"].removeprefix("sha256:")
        assert len(data) == resource["size"]
        for bad_uri in ["skill://demo-echo/missing", "skill://demo-echo/../secret"]:
            with pytest.raises(Exception):
                await client.read_resource(bad_uri)
        with pytest.raises(Exception):
            await client.session.send_request(
                Request(method="skills/get", params=GetSkillParams(uri="skill://unknown/SKILL.md")),
                GetResult,
            )


async def test_memory():
    await exercise(create_server(["demo"]))


async def test_stdio():
    await exercise(
        StdioServerParameters(
            command=sys.executable, args=["-m", "yamcps", "serve", "--connector", "demo"]
        )
    )


async def test_http(tmp_path):
    vault = Vault(tmp_path / "vault", tmp_path / "key")
    initialize_vault(vault)
    vault.set("yamcps-server", "bearer-token", "integration-test-token")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp_path / "server.log"
    with log.open("wb") as output:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "yamcps",
            "serve",
            "--connector",
            "demo",
            "--transport",
            "http",
            "--vault",
            str(vault.path),
            "--key-file",
            str(vault.key_file),
            "--log-path",
            str(tmp_path / "yamcps.log"),
            "--ip",
            "127.0.0.1",
            "--port",
            str(port),
            "--allowed-origin",
            "https://app.example.com",
            stdout=output,
            stderr=output,
        )
        try:
            async with asyncio.timeout(15):
                while True:
                    if process.returncode is not None:
                        pytest.fail(log.read_text())
                    try:
                        reader, writer = await asyncio.open_connection("127.0.0.1", port)
                        writer.close()
                        await writer.wait_closed()
                        break
                    except OSError:
                        await asyncio.sleep(0.05)
            url = f"http://127.0.0.1:{port}/mcp"
            async with httpx2.AsyncClient() as anonymous:
                for method in ("GET", "POST", "DELETE"):
                    response = await anonymous.request(method, url)
                    assert response.status_code == 401
                    response = await anonymous.request(
                        method, url, headers={"Authorization": "Bearer invalid"}
                    )
                    assert response.status_code == 401
            async with httpx2.AsyncClient(
                headers={"Authorization": "Bearer integration-test-token"}
            ) as authenticated:
                for origin in ("http://evil.example", "http://localhost.evil.example"):
                    response = await authenticated.post(url, headers={"Origin": origin})
                    assert response.status_code == 403
            async with httpx2.AsyncClient(
                headers={"Authorization": "Bearer integration-test-token"}
            ) as http_client:
                await exercise(streamable_http_client(url, http_client=http_client))
            for origin in ("http://localhost:6274", "https://app.example.com"):
                async with httpx2.AsyncClient(
                    headers={"Authorization": "Bearer integration-test-token", "Origin": origin}
                ) as browser_client:
                    await exercise(streamable_http_client(url, http_client=browser_client))
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.wait(), timeout=10)
            assert "integration-test-token" not in log.read_text()
            assert "integration-test-token" not in (tmp_path / "yamcps.log").read_text()
