"""Keeping a cell's output within the size limits."""

import nbformat
from nbformat import NotebookNode

TRUNCATED = "\n[output truncated]\n"


class OutputCap:
    """Keeps a run's outputs inside the size limits."""

    def __init__(self, max_chars: int, max_image_kb: int):
        self.left = max_chars
        self.max_image_bytes = max_image_kb * 1024
        self.cut = False

    def fit(self, out: NotebookNode) -> NotebookNode | None:
        if self.cut:
            return None
        kind = out.output_type
        if kind in ("display_data", "execute_result"):
            png = out.data.get("image/png")
            if png is not None and len(png) * 3 // 4 > self.max_image_bytes:
                return nbformat.v4.new_output(
                    "stream", name="stderr", text="[image too large to show]\n"
                )
            if png is not None:
                return out
            text = "".join(str(v) for v in out.data.values() if isinstance(v, str))
        elif kind == "stream":
            text = out.text
        else:  # error
            text = "\n".join(out.get("traceback", []))
        if len(text) <= self.left:
            self.left -= len(text)
            return out
        # Too big: keep what fits as plain text, then stop collecting
        self.cut = True
        keep = text[: max(self.left, 0)]
        self.left = 0
        return nbformat.v4.new_output(
            "stream",
            name="stdout" if kind != "error" else "stderr",
            text=keep + TRUNCATED,
        )
