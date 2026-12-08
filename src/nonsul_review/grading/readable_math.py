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

    def skip_space():
        nonlocal pos
        while pos < len(src) and src[pos].isspace():
            pos += 1

    def group(depth):
        nonlocal pos
        if depth > 12 or src[pos : pos + 1] != "{":
            raise ValueError
        pos += 1
        value = sequence(depth)
        if not value.strip() or src[pos : pos + 1] != "}":
            raise ValueError
        pos += 1
        return value

    def argument(depth):
        """TeX takes a balanced group or a single token, including an unbraced digit."""
        nonlocal pos
        skip_space()
        if src[pos : pos + 1] == "{":
            return group(depth + 1)
        token = _COMMAND.match(src, pos)
        if token and token[1] in _SYMBOLS and _SYMBOLS[token[1]].strip():
            pos = token.end()
            return _SYMBOLS[token[1]]
        if pos < len(src) and src[pos].isalnum():
            pos += 1
            return src[pos - 1]
        raise ValueError

    def fraction_operand(value):
        value = value.strip()
        if (len(value) == 1 and value.isalnum()) or re.fullmatch(
            r"\d+(?:,\d{3})*(?:\.\d+)?", value
        ):
            return value
        return f"({value})"

    def following_factor():
        # A thin space between a fraction and a variable still denotes a product.
        start = re.match(r"(?:\s|\\[,;!])*", src[pos:]).end() + pos
        tail = src[start:]
        # A following variable or opening parenthesis denotes multiplication. An exponent,
        # infix command (including \mid), or punctuation still belongs to the surrounding math.
        cmd = _COMMAND.match(tail)
        if cmd:
            if cmd[1] in {
                "frac",
                "dfrac",
                "tfrac",
                "sqrt",
                "binom",
                "sin",
                "cos",
                "tan",
                "log",
                "ln",
                "pi",
                "theta",
                "alpha",
                "beta",
                "sigma",
                "Delta",
            }:
                return start
        elif tail and (tail[0].isascii() and tail[0].isalnum() or tail[0] == "("):
            return start
        return None

    def bounded_operator(cmd, depth):
        nonlocal pos
        skip_space()
        bounds = {}
        while pos < len(src) and src[pos] in "_^":
            marker = src[pos]
            if marker in bounds or (cmd == "lim" and marker == "^"):
                raise ValueError
            pos += 1
            bounds[marker] = argument(depth).strip()
            skip_space()
        name = {"sum": "∑", "int": "∫", "lim": "lim"}[cmd]
        lo, hi = bounds.get("_"), bounds.get("^")
        if lo and hi:
            name += f"[{lo}{'…' if cmd == 'sum' else ', '}{hi}]"
        elif lo:
            name += f"[하한 {lo}]" if cmd == "int" else f"[{lo}]"
        elif hi:
            name += f"[상한 {hi}]"
        if pos < len(src) and src[pos] not in "}),;=]":
            name += " "
        return name

    def append_atom(pieces, text):
        if not text:
            return
        # In a_n the underscore is a one-letter subscript. Delimit it if the next
        # printed word or variable would run into it (a_nb_n, but keep a_n alone).
        if text[0].isalnum() and pieces:
            last = pieces[-1]
            if len(last) == 2 and last[0] == "_" and last[1].isalpha():
                pieces[-1] = f"_({last[1]})"
        pieces.append(text)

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
                    append_atom(out, _SYMBOLS[cmd])
                elif cmd in ("frac", "dfrac", "tfrac"):
                    a, b = argument(depth), argument(depth)
                    out.append(f"({fraction_operand(a)}/{fraction_operand(b)})")
                    factor = following_factor()
                    if factor is not None:
                        pos = factor
                        # A differential operator acts on the next expression.
                        derivative = re.fullmatch(
                            r"d[⁰¹²³⁴⁵⁶⁷⁸⁹]*", a.strip()
                        ) and b.strip().startswith("d")
                        out.append(" " if derivative else "·")
                elif cmd == "binom":
                    n, k = argument(depth), argument(depth)
                    append_atom(out, f"C({n}, {k})")
                elif cmd == "mid":
                    if out and not out[-1].endswith(" "):
                        out.append(" ")
                    out.append("| ")
                    skip_space()
                elif cmd in ("sum", "int", "lim"):
                    out.append(bounded_operator(cmd, depth))
                elif cmd == "sqrt":
                    out.append("√(" + argument(depth) + ")")
                elif cmd in ("sin", "cos", "tan", "log", "ln"):
                    # A named function must not merge into the preceding variables.
                    # Between two function names, a space also allows composition.
                    if out:
                        left = out[-1]
                        if len(left) == 1 and (left.isalpha() or left.isdecimal()):
                            out.append("·")
                        elif left[-1].isalnum() or left.endswith(")"):
                            out.append(" ")
                    out.append(cmd)
                else:
                    raise ValueError
            elif ch in _SCRIPTS:
                arg = argument(depth)
                if re.fullmatch(r"[0-9+-]+", arg):
                    out.append(arg.translate(_SCRIPTS[ch]))
                elif ch == "_" and len(arg) == 1 and arg.isalpha():
                    out.append("_" + arg)
                else:
                    out.append(f"{ch}({arg})")
            elif ch == "{" or ch in "#&~$`":
                raise ValueError
            else:
                append_atom(out, ch)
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
