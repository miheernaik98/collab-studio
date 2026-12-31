from __future__ import annotations

import asyncio
import os
import subprocess
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.models import AgentProfile, AgentTurnResult, AppSettings, AttachedFile

ChunkCallback = Callable[[str], Awaitable[None]]


async def run_streaming_subprocess(
    cmd: list[str],
    cwd: str,
    timeout_seconds: int,
    env: dict[str, str] | None = None,
    on_line: Callable[[str], Awaitable[None]] | None = None,
) -> tuple[int, list[str], str]:
    """Execute a subprocess asynchronously and stream stdout lines."""
    work_dir = cwd if cwd and Path(cwd).is_dir() else str(Path.cwd())
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=work_dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        creationflags=creationflags,
    )

    stdout_lines: list[str] = []

    async def _read_stdout() -> None:
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            stdout_lines.append(line)
            if on_line and line:
                await on_line(line)

    async def _read_stderr() -> str:
        assert proc.stderr is not None
        data = await proc.stderr.read()
        return data.decode("utf-8", errors="replace").strip()

    try:
        _, stderr_text = await asyncio.wait_for(
            asyncio.gather(_read_stdout(), _read_stderr()),
            timeout=timeout_seconds,
        )
        returncode = await asyncio.wait_for(proc.wait(), timeout=5)
        return returncode, stdout_lines, stderr_text
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise TimeoutError(f"Command timed out after {timeout_seconds}s: {cmd[0]}")


class AgentAdapter(ABC):
    @abstractmethod
    async def check_health(self, profile: AgentProfile, settings: AppSettings) -> dict[str, Any]:
        """Return availability status and helpful details for the UI."""

    @abstractmethod
    async def run(
        self,
        profile: AgentProfile,
        prompt: str,
        workspace_dir: str,
        settings: AppSettings,
        round_index: int = 1,
        auto_approve_tools: bool = False,
        model_override: str | None = None,
        on_chunk: ChunkCallback | None = None,
        attachments: list[AttachedFile] | None = None,
    ) -> AgentTurnResult:
        """Invoke the agent and return its structured turn result."""

    @staticmethod
    def _elapsed_ms(start_ns: int) -> int:
        return int((time.perf_counter_ns() - start_ns) / 1_000_000)
