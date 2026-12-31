import re


def is_hebrew(text: str) -> bool:
    return bool(re.search("[א-ת]", text))
