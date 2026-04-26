"""Project logging.

Uses Rich for nicer CLI output. Call `setup_logging(verbose)` once from the
CLI entry point; everywhere else use `logging.getLogger(__name__)` as usual.
"""

from __future__ import annotations

import logging

from rich.logging import RichHandler


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(rich_tracebacks=True, show_path=False, markup=True)],
        force=True,
    )
    # Quiet down chatty libs.
    for noisy in ("urllib3", "asyncio", "openai", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
