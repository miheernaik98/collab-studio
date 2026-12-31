from __future__ import annotations

from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class CollaborationMode(str, Enum):
    COUNCIL = "council"      # Parallel run across selected agents + optional lead synthesizer
    PIPELINE = "pipeline"    # Sequential handoff where each step sees previous outputs
    DEBATE = "debate"        # Multi-round critique and refinement across agents
    DIRECT = "direct"        # Direct single-agent prompt


class AgentKind(str, Enum):
    OPENCODE = "opencode"
    CLAUDE = "claude"
    GEMINI = "gemini"
    OLLAMA = "ollama"
    OPENAI_COMPAT = "openai_compat"


class AttachedFile(BaseModel):
    id: str
    name: str
    path: str
    rel_path: str = ""
    mime_type: str = "application/octet-stream"
    size_bytes: int = 0
    sha256_short: str = ""
    created_at: str
    source: Literal["upload", "paste", "picker", "screenshot"] = "upload"
    is_image: bool = False
    is_text: bool = False


class AgentProfile(BaseModel):
    id: str
    name: str
    kind: AgentKind
    model: str = ""
    role: str = "Collaborator"
    system_prompt: str = ""
    enabled: bool = True
    color: str = "#0f766e"
    extra: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    capabilities: list[str] = Field(default_factory=list)
    temperature: float | None = None
    reference_file_ids: list[str] = Field(default_factory=list)
    avatar: str = ""


class AppSettings(BaseModel):
    workspace_dir: str = ""
    opencode_bin: str = ""
    claude_bin: str = ""
    agy_bin: str = ""
    ollama_url: str = "http://localhost:11434"
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openrouter_api_key: str = ""
    synthesizer_agent_id: str = "gemini"
    debate_rounds: int = 2
    debate_synthesis_scope: Literal["final", "all"] = "final"
    timeout_seconds: int = 180
    bg_video_enabled: bool = False
    bg_video_opacity: float = 0.0
    light_theme: str = "teal"
    light_intensity: str = "soft"
    ui_polarity: str = "light"


class RunRequest(BaseModel):
    session_id: str | None = None
    prompt: str
    mode: CollaborationMode = CollaborationMode.COUNCIL
    agent_ids: list[str] = Field(default_factory=lambda: ["opencode", "claude", "gemini"])
    synthesizer_id: str | None = "gemini"
    workspace_dir: str | None = None
    rounds: int = 2
    auto_approve_tools: bool = False
    synthesize_all_rounds: bool = False
    model_overrides: dict[str, str] = Field(default_factory=dict)
    attachment_ids: list[str] = Field(default_factory=list)


class AgentTurnResult(BaseModel):
    agent_id: str
    agent_name: str
    kind: AgentKind
    model: str
    role: str
    round_index: int = 1
    status: Literal["ok", "error", "skipped"] = "ok"
    content: str = ""
    error: str | None = None
    duration_ms: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class SessionRecord(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    workspace_dir: str
    mode: CollaborationMode
    messages: list[dict[str, Any]] = Field(default_factory=list)
    files: list[AttachedFile] = Field(default_factory=list)
    jarvis_runs: list[dict[str, Any]] = Field(default_factory=list)


class RenameSessionRequest(BaseModel):
    title: str


class TestProviderRequest(BaseModel):
    kind: AgentKind
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    binary_path: str = ""


class RetryAgentRequest(BaseModel):
    message_index: int
    agent_id: str
    round_index: int = 1
    model_override: str | None = None
    auto_approve_tools: bool = False


class ResynthesizeRequest(BaseModel):
    message_index: int
    synthesizer_id: str
    synthesize_all_rounds: bool = False


class DetectKeyRequest(BaseModel):
    api_key: str


class OpenExternalRequest(BaseModel):
    url: str


class UploadBase64Request(BaseModel):
    name: str
    mime_type: str = ""
    data_base64: str
    source: Literal["upload", "paste", "picker", "screenshot"] = "upload"


class HandoffRequest(BaseModel):
    target: Literal["opencode", "antigravity", "folder", "clipboard"]
    prompt: str = ""
    file_ids: list[str] = Field(default_factory=list)
    launch: bool = False


class DiagnosticFixRequest(BaseModel):
    issue_id: str
    action: Literal["clear_agent_key", "clear_settings_key", "move_agent_key_to_settings", "clear_model"]
    agent_id: str = ""
    source_field: str = ""
    target_field: str = ""
    overwrite: bool = False


JarvisActionType = Literal[
    "click",
    "double_click",
    "right_click",
    "move_mouse",
    "drag",
    "scroll",
    "type_text",
    "hotkey",
    "focus_window",
    "launch_app",
    "open_path",
    "clipboard_get",
    "clipboard_set",
    "run_shell",
    "wait",
    "done",
    "ask_user",
]


class JarvisAction(BaseModel):
    type: JarvisActionType
    reason: str = ""
    risk: Literal["low", "medium", "high"] = "medium"
    params: dict[str, Any] = Field(default_factory=dict)
    message: str = ""


class JarvisRunRequest(BaseModel):
    session_id: str | None = None
    agent_id: str
    goal: str
    execution_mode: Literal["step", "auto"] = "step"
    allow_high_risk: bool = False
    auto_hide_window: bool = True
    max_steps: int = Field(default=15, ge=1, le=40)
    all_screens: bool = False
    attachment_ids: list[str] = Field(default_factory=list)


class JarvisDecisionRequest(BaseModel):
    decision: Literal["approve", "skip", "stop"]
