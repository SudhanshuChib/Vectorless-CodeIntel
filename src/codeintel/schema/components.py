"""Component models: functions, classes, methods, variables.

Per Req 8.12.3, each component separates:
  * raw extracted fields (file_path, line_start/end, signature, parameters)
  * inferred fields (internal_calls, inputs, outputs)
  * enriched fields (summary, tags, risk_notes) — populated only when an LLM
    or rule-based summarizer runs.

Per Section 10.2 the required component fields are: component_id, name,
component_type, language, file_path, line_start, line_end, signature,
parameters, returns, summary, inputs, outputs, internal_calls,
external_libraries_used, tags, confidence. We exceed this minimum by also
recording the snippet (Section 10 hybrid storage decision) and a per-component
confidence object.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from codeintel.schema.confidence import Confidence


class Language(str, Enum):
    PYTHON = "python"
    R = "r"
    SQL = "sql"
    YAML = "yaml"
    JSON = "json"
    TOML = "toml"
    INI = "ini"
    ENV = "env"
    MARKDOWN = "markdown"
    JUPYTER = "jupyter"
    RMARKDOWN = "rmarkdown"
    UNKNOWN = "unknown"


class ComponentType(str, Enum):
    """All component kinds we extract. Section 6.3."""

    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    VARIABLE = "variable"
    CONSTANT = "constant"
    SCRIPT = "script"          # a top-level script block in a .py/.R file
    NOTEBOOK_CELL = "notebook_cell"
    SQL_QUERY = "sql_query"
    CONFIG_KEY = "config_key"
    TEST = "test"
    CLI_COMMAND = "cli_command"
    APP = "app"                # Streamlit/Flask/FastAPI/Shiny app object


class Parameter(BaseModel):
    """A single function/method parameter."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type_hint: str | None = None
    default: str | None = Field(
        default=None, description="String repr of the default value, if any."
    )
    kind: Literal[
        "positional", "keyword", "var_positional", "var_keyword", "positional_only", "keyword_only"
    ] = "positional"


class ReturnInfo(BaseModel):
    """Return-type info, when extractable."""

    model_config = ConfigDict(extra="forbid")

    type_hint: str | None = None
    description: str | None = None


class _ComponentBase(BaseModel):
    """Fields shared across every component variant."""

    model_config = ConfigDict(extra="forbid")

    # --- Identity (required) ---
    component_id: str = Field(..., description="Stable unique ID. See utils.ids.")
    name: str
    language: Language
    file_path: str = Field(..., description="Repo-relative path.")
    line_start: int = Field(..., ge=1)
    line_end: int = Field(..., ge=1)

    # --- Raw extracted ---
    signature: str | None = None
    snippet: str | None = Field(
        default=None,
        description="Code body (hybrid mode). May be truncated; see snippet_truncated.",
    )
    snippet_truncated: bool = False

    # --- Inferred (static analysis) ---
    internal_calls: list[str] = Field(
        default_factory=list,
        description="Names of functions/methods invoked inside this component. "
        "Names are unresolved; resolution lives in Relationship records.",
    )
    external_libraries_used: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(
        default_factory=list,
        description="Inferred input data sources (table names, file paths, URLs).",
    )
    outputs: list[str] = Field(
        default_factory=list,
        description="Inferred output sinks (table names, file paths).",
    )

    # --- Enriched (optional, populated by summarizer) ---
    summary: str | None = None
    tags: list[str] = Field(default_factory=list)
    risk_notes: list[str] = Field(default_factory=list)

    # --- Provenance ---
    confidence: Confidence = Field(
        default_factory=lambda: Confidence.high("Directly extracted from AST."),
        description="Confidence in the extraction itself.",
    )


class FunctionComponent(_ComponentBase):
    component_type: Literal[ComponentType.FUNCTION] = ComponentType.FUNCTION
    parameters: list[Parameter] = Field(default_factory=list)
    returns: ReturnInfo = Field(default_factory=ReturnInfo)
    docstring: str | None = None
    is_async: bool = False
    decorators: list[str] = Field(default_factory=list)


class MethodComponent(_ComponentBase):
    component_type: Literal[ComponentType.METHOD] = ComponentType.METHOD
    parameters: list[Parameter] = Field(default_factory=list)
    returns: ReturnInfo = Field(default_factory=ReturnInfo)
    docstring: str | None = None
    is_async: bool = False
    decorators: list[str] = Field(default_factory=list)
    parent_class_id: str = Field(..., description="component_id of the owning class.")
    is_classmethod: bool = False
    is_staticmethod: bool = False
    is_property: bool = False


class ClassComponent(_ComponentBase):
    component_type: Literal[ComponentType.CLASS] = ComponentType.CLASS
    base_classes: list[str] = Field(default_factory=list)
    docstring: str | None = None
    decorators: list[str] = Field(default_factory=list)
    method_ids: list[str] = Field(
        default_factory=list,
        description="component_ids of methods belonging to this class.",
    )
    class_variables: list[str] = Field(default_factory=list)
    instance_variables: list[str] = Field(default_factory=list)


class VariableComponent(_ComponentBase):
    component_type: Literal[ComponentType.VARIABLE, ComponentType.CONSTANT] = ComponentType.VARIABLE
    inferred_type: str | None = None
    inferred_value: str | None = Field(
        default=None,
        description="String repr of the literal value, when safe to capture.",
    )
    scope: Literal["module", "class", "function"] = "module"


# Discriminated union — Pydantic uses `component_type` to pick the right subclass.
Component = Annotated[
    Union[FunctionComponent, MethodComponent, ClassComponent, VariableComponent],
    Field(discriminator="component_type"),
]
