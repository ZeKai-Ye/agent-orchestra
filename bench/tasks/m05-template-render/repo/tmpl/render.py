import re


def render(template, context):
    return re.sub(r"\{(\w+)\}", lambda m: str(context.get(m.group(1), "")), template)
