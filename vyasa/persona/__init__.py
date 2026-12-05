"""Persona: system prompt and the response filter that keeps Vyasa in character."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

_PERSONA_FILE = Path(__file__).with_name("persona.yaml")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")          # a sentence or a line (songs and poems have lines)
CREATIVE = re.compile(r"\b(?:sing|hum|rap|song|poem|haiku|story|riddle|joke|limerick|rhyme|verse)\b", re.I)


class Persona:
    def __init__(self, address: str = "sir", path: Path = _PERSONA_FILE):
        with path.open("r", encoding="utf-8") as f:
            self.spec = yaml.safe_load(f)
        self.address = address
        self.name = self.spec.get("name", "Vyasa")
        self.max_sentences = int(self.spec.get("max_spoken_sentences", 3))
        self.creative_lines = int(self.spec.get("creative_max_lines", 10))
        self.banned = [b.lower() for b in self.spec.get("banned_phrases", [])]

    def _fill(self, text: str) -> str:
        if self.address:
            return text.replace("{address}", self.address)
        # no form of address: drop ", {address}" and "{address}, "
        return re.sub(r",?\s*\{address\}", "", text).replace("{address}", "")

    def system_prompt(self) -> str:
        traits = "\n".join(f"- {t}" for t in self.spec.get("traits", []))
        addr = (f'Address the user as "{self.address}".' if self.address
                else "Do not use any form of address.")
        return (
            f"You are {self.name}, a voice assistant that runs on the user's Windows PC "
            f"and can control it through tools.\n{traits}\n{addr}\n"
            "Your words are spoken aloud: no markdown, no lists, no emoji, no code blocks. "
            "Write the way people speak."
        )

    def limit_for(self, text: str) -> int:
        """How many sentences or lines a reply may run: longer for a song, poem, story or joke."""
        return self.creative_lines if CREATIVE.search(text) else self.max_sentences

    def few_shot_messages(self) -> list[dict]:
        msgs: list[dict] = []
        for ex in self.spec.get("few_shots", []):
            msgs.append({"role": "user", "content": ex["user"]})
            msgs.append({"role": "assistant", "content": self._fill(ex["vyasa"])})
        return msgs

    def say(self, template: str) -> str:
        """Fill {address} in a fixed phrase and run it through the filter."""
        return self.filter(self._fill(template))

    def filter(self, text: str, spoken: bool = True) -> str:
        """Strip banned phrases and exclamation marks; trim spoken text to N sentences."""
        out = text.strip()
        for phrase in self.banned:
            out = re.sub(re.escape(phrase) + r"[,.]?\s*", "", out, flags=re.IGNORECASE)
        out = out.replace("!", ".")
        out = re.sub(r"[*_#`]+", "", out)          # no markdown in speech
        out = re.sub(r"\.{2,}", ".", out)
        out = re.sub(r"\s{2,}", " ", out).strip()
        if out and out[0].islower():
            out = out[0].upper() + out[1:]
        if spoken:
            parts = [p for p in _SENTENCE_END.split(out) if p]
            out = " ".join(parts[: self.max_sentences])
        return out


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Split streamed text into complete sentences plus the unfinished rest."""
    parts = _SENTENCE_END.split(buffer)
    if len(parts) <= 1:
        return [], buffer
    return [p.strip() for p in parts[:-1] if p.strip()], parts[-1]
