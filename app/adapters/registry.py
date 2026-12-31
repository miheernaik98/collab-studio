from __future__ import annotations

from app.adapters.base import AgentAdapter
from app.adapters.claude_adapter import ClaudeAdapter
from app.adapters.gemini_adapter import GeminiAdapter
from app.adapters.openai_compat_adapter import OpenAICompatAdapter
from app.adapters.opencode_adapter import OpenCodeAdapter
from app.models import AgentKind


class AdapterRegistry:
    def __init__(self) -> None:
        self._opencode = OpenCodeAdapter()
        self._claude = ClaudeAdapter()
        self._gemini = GeminiAdapter()
        self._openai_compat = OpenAICompatAdapter()
        self._map: dict[AgentKind, AgentAdapter] = {
            AgentKind.OPENCODE: self._opencode,
            AgentKind.CLAUDE: self._claude,
            AgentKind.GEMINI: self._gemini,
            AgentKind.OLLAMA: self._openai_compat,
            AgentKind.OPENAI_COMPAT: self._openai_compat,
        }

    def get(self, kind: AgentKind) -> AgentAdapter:
        return self._map[kind]

    @property
    def opencode(self) -> OpenCodeAdapter:
        return self._opencode
