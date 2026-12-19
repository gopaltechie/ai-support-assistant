"""Loads versioned prompt templates shipped inside the package."""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from string import Template

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

VERIFIED_RULES = (
    "- The customer is signed in. For questions about their own orders, subscription, "
    "tickets or profile, use the matching `get_my_*` tool. Report only what the tool returns."
)
ANONYMOUS_RULES = (
    "- The customer is NOT signed in. You cannot look up any account information. If they "
    "ask about their orders, subscription or account, ask them to sign in first."
)


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str
    version: int
    template: Template

    def render(self, **values: str) -> str:
        return self.template.substitute(values)


def load_prompt(name: str) -> Prompt:
    raw = (
        resources.files("support_assistant.agent.prompts").joinpath(f"{name}.md").read_text("utf-8")
    )
    version = 1
    match = _FRONT_MATTER.match(raw)
    if match:
        for line in match.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "version":
                version = int(value.strip())
        raw = raw[match.end() :]
    return Prompt(name=name, version=version, template=Template(raw.strip()))


def render_system_prompt(prompt: Prompt, *, company: str, verified: bool) -> str:
    rules = VERIFIED_RULES if verified else ANONYMOUS_RULES
    return prompt.render(company=company, account_rules=rules)
