"""Entry point: loads every tool and serves them over stdio."""

# Importing a tools module registers its tools.
from . import tools_edit, tools_read, tools_workflow
from .app import configure_logging, mcp

__all__ = ["main", "mcp", "tools_edit", "tools_read", "tools_workflow"]


def main() -> None:
    configure_logging()
    mcp.run()


if __name__ == "__main__":
    main()
