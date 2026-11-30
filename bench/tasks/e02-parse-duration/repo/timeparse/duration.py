import re


def parse_duration(text: str) -> int:
    match = re.fullmatch(r"(\d+)h(\d+)m", text)
    hours, minutes = match.groups()
    return int(hours) * 3600 + int(minutes) * 60
