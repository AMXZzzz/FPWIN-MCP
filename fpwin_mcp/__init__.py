"""Panasonic FPWIN Pro offline MCP server."""

__version__ = "0.23.0.dev1"

# Independent of the optional communications server and its point permissions.
READ_ONLY_TOOLS = 74
COPY_MODE_TOOLS = 119


def versioned_server(*args, **kwargs):
    # FastMCP 1.x defaults to reporting the SDK's version during initialize.
    from mcp.server.fastmcp import FastMCP

    app = FastMCP(*args, **kwargs)
    app._mcp_server.version = __version__
    return app
