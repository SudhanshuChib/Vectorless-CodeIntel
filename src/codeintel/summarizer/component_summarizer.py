"""Component-level summarization.

Produces a one-sentence summary for each function, class, method, or variable.
Uses LLM when enabled, falls back to rule-based when not.
"""

from __future__ import annotations

from codeintel.schema import Component, FunctionComponent, ClassComponent, MethodComponent
from codeintel.summarizer.llm_provider import LLMProvider, NoOpProvider
from codeintel.utils.logging import get_logger

log = get_logger(__name__)


def summarize_component(
    component: Component,
    llm: LLMProvider,
    temperature: float = 0.1,
    max_tokens: int = 150,
) -> str:
    """Generate a one-sentence summary for a component.

    If LLM is NoOp, falls back to a rule-based summary.
    """
    if isinstance(llm, NoOpProvider):
        return _rule_based_summary(component)

    prompt = _build_prompt(component)
    summary = llm.generate(prompt, max_tokens=max_tokens, temperature=temperature)
    return summary.strip()


def _build_prompt(component: Component) -> str:
    """Construct the prompt for the LLM based on component type."""
    common = f"""Summarize this {component.component_type.value} in one clear sentence.

Name: {component.name}
Language: {component.language.value}
File: {component.file_path}:{component.line_start}
"""

    if isinstance(component, FunctionComponent):
        extra = f"""Signature: {component.signature}
Parameters: {len(component.parameters)}
Calls: {', '.join(component.internal_calls[:5]) if component.internal_calls else 'none'}
Libraries: {', '.join(component.external_libraries_used[:3]) if component.external_libraries_used else 'none'}
"""
        if component.docstring:
            extra += f"Docstring: {component.docstring[:200]}\n"
        if component.snippet:
            extra += f"\nCode:\n{component.snippet[:400]}\n"

    elif isinstance(component, MethodComponent):
        extra = f"""Signature: {component.signature}
Parent class: {component.parent_class_id}
Is classmethod: {component.is_classmethod}
Is staticmethod: {component.is_staticmethod}
Is property: {component.is_property}
"""
        if component.docstring:
            extra += f"Docstring: {component.docstring[:200]}\n"
        if component.snippet:
            extra += f"\nCode:\n{component.snippet[:400]}\n"

    elif isinstance(component, ClassComponent):
        extra = f"""Base classes: {', '.join(component.base_classes) if component.base_classes else 'none'}
Methods: {len(component.method_ids)}
Instance variables: {', '.join(component.instance_variables[:5]) if component.instance_variables else 'none'}
"""
        if component.docstring:
            extra += f"Docstring: {component.docstring[:200]}\n"

    else:
        # Variable or other
        extra = f"""Type: {component.component_type.value}
Scope: module-level
"""

    return common + extra + "\nProvide a concise, one-sentence summary:"


def _rule_based_summary(component: Component) -> str:
    """Fallback: generate a simple summary without an LLM."""
    if isinstance(component, FunctionComponent):
        param_count = len(component.parameters)
        async_marker = "async " if component.is_async else ""
        return (
            f"{async_marker.capitalize()}Function '{component.name}' with {param_count} parameter(s) "
            f"defined at {component.file_path}:{component.line_start}."
        )

    elif isinstance(component, MethodComponent):
        kind = "class method" if component.is_classmethod else "static method" if component.is_staticmethod else "property" if component.is_property else "instance method"
        return (
            f"Method '{component.name}' ({kind}) with {len(component.parameters)} parameter(s) "
            f"in class {component.parent_class_id}."
        )

    elif isinstance(component, ClassComponent):
        method_count = len(component.method_ids)
        base_str = f", inherits from {component.base_classes[0]}" if component.base_classes else ""
        return (
            f"Class '{component.name}' with {method_count} method(s){base_str} "
            f"at {component.file_path}:{component.line_start}."
        )

    else:
        return f"{component.component_type.value.capitalize()} '{component.name}' at {component.file_path}:{component.line_start}."
