"""Notebook cells and outputs as plain text and panel shapes."""

import re

from nbformat import NotebookNode

from sillytherin_agent.features.notebook.schemas import (
    CellStatus,
    OutputProps,
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def text_of(value) -> str:
    return "".join(value) if isinstance(value, list) else str(value or "")


def output_props(out: NotebookNode) -> OutputProps:
    """One nbformat output -> what the panel draws. HTML is never rendered."""
    kind = out.get("output_type")
    if kind == "stream":
        # Shell commands print CRLF and ANSI colour codes; the panel shows plain text.
        text = ANSI_RE.sub("", text_of(out.get("text"))).replace("\r\n", "\n")
        return {
            "kind": "stderr" if out.get("name") == "stderr" else "stdout",
            "text": text,
            "image": "",
        }
    if kind == "error":
        trace = (
            "\n".join(out.get("traceback") or [])
            or f"{out.get('ename')}: {out.get('evalue')}"
        )
        return {"kind": "error", "text": ANSI_RE.sub("", trace), "image": ""}
    data = out.get("data", {})
    if "image/png" in data:
        return {
            "kind": "image",
            "text": "",
            "image": text_of(data["image/png"]).strip(),
        }
    for mime in ("text/plain", "text/markdown", "text/html"):
        if mime in data:
            return {"kind": "result", "text": text_of(data[mime]), "image": ""}
    return {"kind": "result", "text": "[output type not shown]", "image": ""}


def status_of(cell: NotebookNode) -> CellStatus:
    return cell.metadata.get("sillytherin", {}).get("status", "idle")


def set_status(cell: NotebookNode, status: CellStatus) -> None:
    cell.metadata.setdefault("sillytherin", {})["status"] = status


def image_size(b64: str) -> str:
    """'WxH' of a base64 PNG, read from its header."""
    import base64

    try:
        head = base64.b64decode(b64[:64] + "=" * (-len(b64[:64]) % 4))
        return (
            f"{int.from_bytes(head[16:20], 'big')}x{int.from_bytes(head[20:24], 'big')}"
        )
    except ValueError:  # binascii.Error from bad base64
        return "?x?"


def outputs_as_text(outputs: list[OutputProps]) -> str:
    """Outputs as plain text for the model; images are described, not sent."""
    parts = []
    for o in outputs:
        if o["kind"] == "image":
            parts.append(f"[image {image_size(o['image'])}]")
        else:
            parts.append(o["text"].rstrip("\n"))
    return "\n".join(p for p in parts if p)


def trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[cut off at {limit:,} characters]"
