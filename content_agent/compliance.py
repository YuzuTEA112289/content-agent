"""Literal rule matching and conservative sentence replacement."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import unicodedata


RULES_PATH = Path(__file__).with_name("compliance_rules.json")
SENTENCES = re.compile(r"[^。！？!？?；;\n]+[。！？!?；;\n]*")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(char for char in text if char.isalnum())


@dataclass(frozen=True)
class Rule:
    code: str
    category: str
    replacement: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class Review:
    text: str
    findings: tuple[Rule, ...]


class Compliance:
    def __init__(self, path=RULES_PATH):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.rules = tuple(Rule(row["编号"], row["类别"], row["替代话术"], tuple(row["词库"]))
                           for row in data)
        self.patterns = tuple(
            (rule, re.compile("|".join(re.escape(term) for term in sorted(
                {normalize(term) for term in rule.terms if normalize(term)}, key=lambda term: (-len(term), term)
            ))))
            for rule in self.rules if any(normalize(term) for term in rule.terms)
        )

    def scan(self, text):
        clean = normalize(text)
        return tuple(rule for rule, pattern in self.patterns if pattern.search(clean))

    def review(self, text):
        hits = self.scan(text)
        if not hits:
            return Review(text, ())
        chunks = []
        seen = set()
        for sentence in SENTENCES.findall(text):
            issues = self.scan(sentence)
            if not issues:
                chunks.append(sentence.strip())
                continue
            for rule in issues:
                seen.add(rule.code)
                if rule.replacement not in chunks:
                    chunks.append(rule.replacement)
        if seen != {rule.code for rule in hits} or self.scan("".join(chunks)):
            chunks = list(dict.fromkeys(rule.replacement for rule in hits))
        revised = "".join(chunks)
        if self.scan(revised) or not revised:
            revised = "请以商品页公示信息为准。"
        return Review(revised, hits)
