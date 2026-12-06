import re

line_length = 200


def first_line(markdown: str) -> str:
    for raw in markdown.splitlines():
        line = re.sub(r"^#+\s+|^\s*[-*+]\s+|^\s*>\s?", "", raw)
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"[*_`~]", "", line).strip()
        if line:
            if len(line) <= line_length:
                return line
            cut = line.rfind(" ", 0, line_length - 1)
            return line[: cut if cut > 0 else line_length - 1] + "…"
    return ""
