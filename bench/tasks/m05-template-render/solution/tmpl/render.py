import re

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


def _lookup(context, dotted):
    node = context
    for part in dotted.split("."):
        if isinstance(node, dict):
            if part not in node:
                raise KeyError(dotted)
            node = node[part]
        elif hasattr(node, part):
            node = getattr(node, part)
        else:
            raise KeyError(dotted)
    return node


def render(template, context):
    out = []
    i = 0
    while i < len(template):
        ch = template[i]
        if ch == "{":
            if template.startswith("{{", i):
                out.append("{")
                i += 2
                continue
            end = template.find("}", i)
            if end < 0:
                raise ValueError("unclosed {")
            name = template[i + 1:end]
            if not NAME.fullmatch(name):
                raise ValueError(f"bad placeholder {{{name}}}")
            out.append(str(_lookup(context, name)))
            i = end + 1
        elif ch == "}":
            if template.startswith("}}", i):
                out.append("}")
                i += 2
                continue
            raise ValueError("stray }")
        else:
            out.append(ch)
            i += 1
    return "".join(out)
