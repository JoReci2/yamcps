"""MCP client wrapper for exercising a plugin through the real protocol."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import Client
from mcp.client.extension import advertise
from mcp.server import MCPServer
from mcp.types import Request, RequestParams, Result, TextResourceContents

from yamcps.skills import GetSkillParams, SkillCatalog


class _SkillList(Result):
    skills: list[dict[str, Any]]


class _SkillGet(Result):
    skill: dict[str, Any]


class PluginClient:
    """Convenience calls over an MCP client connected to a test server.

    The underlying SDK client stays available as ``mcp`` for anything not covered here.
    """

    def __init__(self, client: Client) -> None:
        """Wrap a connected SDK client.

        Args:
            client: An ``mcp.Client`` whose context is already entered.
        """
        self.mcp = client

    async def tool_names(self) -> list[str]:
        """List every tool name, following pagination.

        Returns:
            Tool names in server order.
        """
        names: list[str] = []
        cursor: str | None = None
        while True:
            page = await self.mcp.list_tools(cursor=cursor)
            names.extend(tool.name for tool in page.tools)
            cursor = page.next_cursor
            if cursor is None:
                return names

    async def prompt_names(self) -> list[str]:
        """List every prompt name, following pagination.

        Returns:
            Prompt names in server order.
        """
        names: list[str] = []
        cursor: str | None = None
        while True:
            page = await self.mcp.list_prompts(cursor=cursor)
            names.extend(prompt.name for prompt in page.prompts)
            cursor = page.next_cursor
            if cursor is None:
                return names

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Call a tool and return its structured result.

        Args:
            name: Tool name, including the connector prefix.
            arguments: Tool arguments; None sends no argument.

        Returns:
            The structured content, such as ``{"result": "..."}`` for a string return.

        Raises:
            AssertionError: The tool reported an error.
        """
        result = await self.mcp.call_tool(name, arguments)
        if result.is_error:
            detail = " ".join(getattr(item, "text", repr(item)) for item in result.content)
            raise AssertionError(f"Tool {name!r} failed: {detail}")
        return result.structured_content

    async def read_text(self, uri: str) -> str:
        """Read a text resource, such as a skill file.

        Args:
            uri: Resource URI, for example ``skill://github-review/SKILL.md``.

        Returns:
            The text of the first content item.

        Raises:
            AssertionError: The resource is not text.
        """
        result = await self.mcp.read_resource(uri)
        content = result.contents[0]
        if not isinstance(content, TextResourceContents):
            raise AssertionError(f"Resource {uri!r} is not text")
        return content.text

    async def list_skills(self) -> list[dict[str, Any]]:
        """List skills through the ``skills/list`` extension method.

        Returns:
            Skill entries with their URI, frontmatter and resource manifest.
        """
        result = await self.mcp.session.send_request(
            Request(method="skills/list", params=RequestParams()), _SkillList
        )
        return result.skills

    async def get_skill(self, uri: str) -> dict[str, Any]:
        """Fetch one skill through the ``skills/get`` extension method.

        Args:
            uri: Skill URI, for example ``skill://github-review/SKILL.md``.

        Returns:
            The skill entry.
        """
        result = await self.mcp.session.send_request(
            Request(method="skills/get", params=GetSkillParams(uri=uri)), _SkillGet
        )
        return result.skill


@asynccontextmanager
async def connect(server: MCPServer) -> AsyncIterator[PluginClient]:
    """Connect an in-memory MCP client advertising the skills extension.

    Args:
        server: Server built by ``create_test_server()``.

    Yields:
        A connected client, closed when the context exits.

    Example:
        ```python
        async with connect(create_test_server("demo")) as client:
            assert "demo_echo" in await client.tool_names()
        ```
    """
    async with Client(server, extensions=[advertise(SkillCatalog.identifier)]) as client:
        yield PluginClient(client)
