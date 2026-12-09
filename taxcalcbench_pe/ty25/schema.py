"""Neutral, lossless facts extracted from the TY25 source PDFs."""

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from pathlib import PurePosixPath

FORM_BY_PREFIX = {
    "1040": "1040",
    "w2": "W-2",
    "w2g": "W-2G",
    "1098": "1098",
    "1098e": "1098-E",
    "1098t": "1098-T",
    "1099b": "1099-B",
    "1099div": "1099-DIV",
    "1099g": "1099-G",
    "1099int": "1099-INT",
    "1099misc": "1099-MISC",
    "1099nec": "1099-NEC",
    "1099r": "1099-R",
    "1099sa": "1099-SA",
}

MONEY = re.compile(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?")
SSN = re.compile(r"\d{3}-\d{2}-\d{4}")


def form_for_source(source: str) -> str:
    if not isinstance(source, str) or not re.fullmatch(r"[\w.-]+\.pdf", source):
        raise ValueError("Expected a PDF filename")
    try:
        return FORM_BY_PREFIX[PurePosixPath(source).stem.split("_", 1)[0]]
    except KeyError:
        raise ValueError(f"Unknown source form in {source}") from None


@dataclass(frozen=True)
class Fact:
    box: str
    kind: str
    value: str

    def __post_init__(self):
        if not isinstance(self.box, str) or not re.fullmatch(r"[\w.-]+", self.box):
            raise ValueError("Expected a box identifier")
        if (
            not isinstance(self.value, str)
            or not self.value
            or self.value.strip() != self.value
        ):
            raise ValueError(f"Expected nonempty text in box {self.box}")
        match self.kind:
            case "money":
                if not MONEY.fullmatch(self.value):
                    raise ValueError(f"Invalid money in box {self.box}")
            case "checkbox":
                if self.value != "X":
                    raise ValueError(f"Invalid mark in box {self.box}")
            case "date":
                try:
                    datetime.strptime(self.value, "%m/%d/%Y")
                except ValueError:
                    raise ValueError(f"Invalid date in box {self.box}") from None
            case "ssn":
                if not SSN.fullmatch(self.value):
                    raise ValueError(f"Invalid SSN in box {self.box}")
            case "text":
                pass
            case _:
                raise ValueError(f"Unknown kind in box {self.box}")


@dataclass(frozen=True)
class Document:
    source: str
    form: str
    facts: tuple[Fact, ...]
    # Resolved from raw facts, so this value is excluded from the canonical JSON.
    owner: str | None = None

    def __post_init__(self):
        if self.form != form_for_source(self.source):
            raise ValueError(f"Wrong form for {self.source}")
        if not self.facts or len(self.values) != len(self.facts):
            raise ValueError(f"Empty or duplicate boxes in {self.source}")

    @property
    def values(self) -> dict[str, str]:
        return {fact.box: fact.value for fact in self.facts}

    def amount(self, box: str) -> Decimal:
        """Read one money box. The caller can check values to distinguish a blank."""
        for fact in self.facts:
            if fact.box == box:
                if fact.kind != "money":
                    raise ValueError(f"{self.source} box {box} is not a money box")
                return Decimal(fact.value.replace(",", ""))
        return Decimal(0)


def _name_key(value: str) -> tuple[str, ...]:
    words = re.findall(r"[^\W_]+", value.casefold())
    if words and words[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        words.pop()
    return (words[0], words[-1]) if len(words) > 1 else tuple(words)


@dataclass(frozen=True)
class Facts:
    documents: tuple[Document, ...]

    def __post_init__(self):
        sources = [document.source for document in self.documents]
        if len(sources) != len(set(sources)):
            raise ValueError("Duplicate source PDF")

    @property
    def prior_return(self) -> Document:
        prior = [document for document in self.documents if document.form == "1040"]
        if len(prior) != 1 or prior[0].source != "1040_2024.pdf":
            raise ValueError("Expected one prior-year Form 1040")
        return prior[0]

    def resolve_owners(self) -> "Facts":
        """Match recipient names and SSNs to the prior return's identity boxes."""
        prior = self.prior_return
        values = prior.values
        identities = {}
        for role in ("taxpayer", "spouse"):
            if ssn := values.get(f"{role}_ssn"):
                name = f"{values[f'{role}_first_name']} {values[f'{role}_last_name']}"
                identities[role] = (ssn, _name_key(name))
        for index in range(1, 5):
            if ssn := values.get(f"dependent_ssn.{index}"):
                name = values[f"dependent_name.{index}"]
                identities[f"dependent.{index}"] = (ssn, _name_key(name))

        documents = []
        for document in self.documents:
            if document is prior:
                documents.append(document)
                continue
            boxes = document.values
            name = (
                f"{boxes['e_first_name']} {boxes['e_last_name']}"
                if document.form == "W-2"
                else boxes["recipient_name"]
            )
            signature = (
                boxes["a" if document.form == "W-2" else "recipient_ssn"],
                _name_key(name),
            )
            owners = [
                role for role, identity in identities.items() if identity == signature
            ]
            if len(owners) != 1:
                raise ValueError(
                    f"Recipient in {document.source} does not uniquely match prior Form 1040"
                )
            documents.append(replace(document, owner=owners[0]))
        return Facts(tuple(documents))

    def canonical_json(self) -> bytes:
        return json.dumps(
            {
                "documents": [
                    {
                        "source": document.source,
                        "form": document.form,
                        "facts": [
                            {"box": fact.box, "kind": fact.kind, "value": fact.value}
                            for fact in sorted(
                                document.facts, key=lambda fact: fact.box
                            )
                        ],
                    }
                    for document in sorted(
                        self.documents, key=lambda document: document.source
                    )
                ]
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, payload: dict) -> "Facts":
        """Validate an independent transcription in the same schema."""
        if (
            not isinstance(payload, dict)
            or payload.keys() != {"documents"}
            or not isinstance(payload["documents"], list)
        ):
            raise ValueError("Expected a documents array")
        documents = []
        for raw in payload["documents"]:
            if (
                not isinstance(raw, dict)
                or raw.keys() != {"form", "source", "facts"}
                or not isinstance(raw["facts"], list)
            ):
                raise ValueError("Invalid document fields")
            facts = []
            for fact in raw["facts"]:
                if not isinstance(fact, dict) or fact.keys() != {
                    "box",
                    "kind",
                    "value",
                }:
                    raise ValueError("Invalid fact fields")
                facts.append(Fact(**fact))
            documents.append(Document(raw["source"], raw["form"], tuple(facts)))
        return cls(tuple(documents))
