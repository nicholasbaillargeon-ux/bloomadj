"""Terminal commands from Python: `import bloomadj; bloomadj.get("NVDA FA")`. See bloomadj.client."""
from .client import TerminalError, connect, get

__all__ = ["TerminalError", "connect", "get"]
