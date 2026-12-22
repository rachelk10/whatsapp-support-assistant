"""Prompt files. Each LLMCallLog row stores the prompt name and a hash of its file."""

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

DIRECTORY = Path(__file__).parent


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str
    version: str

    def render(self, **values: str) -> str:
        """Fill {{name}} placeholders. Values are inserted as they are, never interpreted."""
        # One pass, so a value that contains {{...}} is never filled in turn.
        return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], self.text)


@cache
def load_prompt(name: str) -> Prompt:
    text = (DIRECTORY / f"{name}.md").read_text(encoding="utf-8")
    return Prompt(name, text, hashlib.sha256(text.encode()).hexdigest()[:12])
