"""The text the model reads about the notebook and about a run."""

from nbformat import NotebookNode

from sillytherin_agent.features.notebook import rules as notebook_rules
from sillytherin_agent.features.notebook.models import NotebookBindings, RunResult
from sillytherin_agent.features.notebook.schemas import (
    CellStatus,
)
from sillytherin_agent.features.notebook.service.outputs import (
    output_props,
    outputs_as_text,
    text_of,
    trim,
)
from sillytherin_agent.features.notebook.service.recovery import dependency_error_hint

MODEL_OUTPUT_MAX_CHARS = 4000


MODEL_CELL_OUTPUT_MAX_CHARS = 2000


TRUNCATION_NOTICE_MAX_CHARS = 40


def render_notebook_bindings(bindings: NotebookBindings | None, max_chars: int) -> str:
    if bindings is None:
        return "Bindings unavailable"[:max_chars]
    modules = ", ".join(
        f"{alias}={module}" for alias, module in sorted(bindings.modules.items())
    )
    variables = ", ".join(sorted(bindings.variables))
    sections = [
        label
        for label in (
            f"modules {modules}" if modules else "",
            f"variables {variables}" if variables else "",
        )
        if label
    ]
    footer = "Live bindings: " + ("; ".join(sections) if sections else "none")
    if bindings.truncated:
        footer += " (some names omitted)"
    if len(footer) > max_chars:
        omission = "… (some names omitted)"
        if max_chars <= len(omission):
            return omission[:max_chars]
        return footer[: max_chars - len(omission)] + omission
    return footer


def describe_run_provenance(cell: NotebookNode, generation: str | None) -> str:
    recorded_generation = notebook_rules.cell_kernel_generation(cell)
    if recorded_generation is None:
        return "run unverified" if cell.get("execution_count") else "not run"
    return "current kernel" if recorded_generation == generation else "old kernel"


def render_model_cell(
    cell: NotebookNode, generation: str | None, version: int, status: CellStatus
) -> str:
    if cell.cell_type == "markdown":
        return f"[note]\n{text_of(cell.source)}"
    execution_count = cell.get("execution_count")
    run_label = f", run {execution_count}" if execution_count else ", not run"
    output = outputs_as_text(
        [output_props(output) for output in cell.get("outputs", [])]
    )
    rendered_output = (
        f"\n--- output ---\n{trim(output, MODEL_CELL_OUTPUT_MAX_CHARS)}"
        if output
        else ""
    )
    provenance = describe_run_provenance(cell, generation)
    metadata = f"\n[id={cell.id} version={version} {status}; {provenance}]"
    return f"[cell{run_label}]\n{text_of(cell.source)}{rendered_output}{metadata}"


def fit_notebook_context(blocks: list[str], footer: str, max_chars: int) -> str:
    kept: list[str] = []
    used = len(footer) + 2
    for block in reversed(blocks):
        if used + len(block) + 2 <= max_chars:
            kept.insert(0, block)
            used += len(block) + 2
    dropped = len(blocks) - len(kept)
    if not dropped:
        return "\n\n".join(kept + [footer])
    while kept:
        heading = f"[{dropped} earlier cells not shown]"
        context = "\n\n".join([heading] + kept + [footer])
        if len(context) <= max_chars:
            return context
        kept.pop(0)
        dropped += 1
    heading = f"[{dropped} earlier cells not shown]"
    context = f"{heading}\n\n{footer}"
    return context if len(context) <= max_chars else footer


def render_run_result(result: RunResult, cell_id: str, version: int) -> str:
    text = outputs_as_text([output_props(output) for output in result.outputs])
    label = {
        "done": "out",
        "error": "error",
        "interrupted": "interrupted",
        "timeout": "timed out",
    }[result.status]
    hint = dependency_error_hint(result)
    prefix = f"{hint}\n" if hint else ""
    metadata = f"\nCell id: {cell_id}; notebook version: {version}"
    return (
        prefix
        + trim(
            f"[cell {result.execution_count}] {label}: {text or '(no output)'}",
            MODEL_OUTPUT_MAX_CHARS
            - len(prefix)
            - len(metadata)
            - TRUNCATION_NOTICE_MAX_CHARS,
        )
        + metadata
    )
