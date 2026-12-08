"""Plain-text display of common math in feedback. Stored evidence stays verbatim."""

import re

# Recognize code before math so examples copied from code retain their exact text.
_SPANS = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^ {0,3}(?P=fence)[ \t]*$|\Z)"
    r"|(?P<ticks>`+)[^`\n]*?(?P=ticks)"
    r"|(?<!\\)\$\$(?P<block>[^$]+?)\$\$"
    r"|\\\[(?P<bracket>[\s\S]*?)\\\]|\\\((?P<round>[\s\S]*?)\\\)"
    r"|(?<![\\$])\$(?![\s$])(?P<inline>[^$\n]+?)(?<![\s\\])\$(?![\d$])",
    re.MULTILINE,
)
_COMMAND = re.compile(r"\\([a-zA-Z]+|.)")
_SYMBOLS = {
    "times": "×",
    "cdot": "·",
    "div": "÷",
    "pm": "±",
    "mp": "∓",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "ne": "≠",
    "neq": "≠",
    "approx": "≈",
    "to": "→",
    "infty": "∞",
    "pi": "π",
    "theta": "θ",
    "alpha": "α",
    "beta": "β",
    "sigma": "σ",
    "Delta": "Δ",
    "in": "∈",
    "notin": "∉",
    "cap": "∩",
    "cup": "∪",
    "circ": "°",
    ",": " ",
    ";": " ",
    "!": "",
    "{": "{",
    "}": "}",
    "%": "%",
    "|": "‖",
}
_SCRIPTS = {
    "^": str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"),
    "_": str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋"),
}


def _expression(src):
    """Translate only complete expressions in the supported subset."""
    pos = 0

    def group(depth):
        nonlocal pos
        if depth > 12 or src[pos : pos + 1] != "{":
            raise ValueError
        pos += 1
        value = sequence(depth)
        if not value or src[pos : pos + 1] != "}":
            raise ValueError
        pos += 1
        return value

    def sequence(depth):
        nonlocal pos
        out = []
        while pos < len(src) and src[pos] != "}":
            if src.startswith("{,}", pos):
                out.append(",")
                pos += 3
                continue
            ch = src[pos]
            pos += 1
            if ch == "\\":
                token = _COMMAND.match(src, pos - 1)
                if token is None:
                    raise ValueError
                cmd = token.group(1)
                pos = token.end()
                if cmd in _SYMBOLS:
                    out.append(_SYMBOLS[cmd])
                elif cmd in ("frac", "dfrac", "tfrac"):
                    a, b = group(depth + 1), group(depth + 1)
                    # Keep operands grouped even when inserted after a division or a power.
                    left = a if a.isalnum() else f"({a})"
                    right = b if b.isalnum() else f"({b})"
                    out.append(f"({left}/{right})")
                elif cmd == "sqrt":
                    out.append("√(" + group(depth + 1) + ")")
                elif cmd in ("sin", "cos", "tan", "log", "ln"):
                    out.append(cmd)
                else:
                    raise ValueError
            elif ch in _SCRIPTS:
                if src[pos : pos + 1] == "{":
                    arg = group(depth + 1)
                elif pos < len(src) and src[pos].isalnum():
                    arg = src[pos]
                    pos += 1
                else:
                    raise ValueError
                if re.fullmatch(r"[0-9+-]+", arg):
                    out.append(arg.translate(_SCRIPTS[ch]))
                else:
                    out.append(f"{ch}({arg})")
            elif ch == "{" or ch in "#&~$`":
                raise ValueError
            else:
                out.append(ch)
        return "".join(out)

    result = sequence(0)
    if pos != len(src):
        raise ValueError
    return result


def readable_math(text):
    """Render marked math for a human reader; preserve unknown TeX and prose verbatim."""

    def replace(match):
        expression = next(
            (
                match[name]
                for name in ("block", "bracket", "round", "inline")
                if match[name] is not None
            ),
            None,
        )
        if expression is None or len(expression) > 3000:
            return match[0]
        try:
            return _expression(expression)
        except ValueError:
            return match[0]

    return _SPANS.sub(replace, text)
