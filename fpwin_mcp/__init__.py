"""FPWIN Pro and GR7 project services with separate opt-in MEWTOCOL communication."""

__version__ = "0.25.0"

# Independent of the optional communications server and its point permissions.
READ_ONLY_TOOLS = 81
COPY_MODE_TOOLS = 129
IDE_MODE_TOOLS = COPY_MODE_TOOLS + 7


def versioned_server(*args, **kwargs):
    # FastMCP 1.x defaults to reporting the SDK's version during initialize.
    from mcp.server.fastmcp import FastMCP

    app = FastMCP(*args, **kwargs)
    app._mcp_server.version = __version__
    return app
