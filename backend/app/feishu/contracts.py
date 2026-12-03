import re
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

L0 = {
    "状态": "system_status",
    "最近": "recent_files",
    "撤销": "undo_last",
    "确认": "confirm_pending",
    "/new": "reset_session",
}
INTENTS = frozenset(
    {
        "search_and_send",
        "select_candidate",
        "qa_with_citations",
        "undo_last",
        "confirm_pending",
        "system_status",
        "recent_files",
        "save_note",
        "receive_attachment",
        "reset_session",
        "unsupported",
    }
)
AUDIT_STATUSES = frozenset(
    {"accepted", "completed", "failed", "rejected", "fallback", "needs_review"}
)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchIntent(Strict):
    intent: Literal["search_and_send", "qa_with_citations"]
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class SelectIntent(Strict):
    intent: Literal["select_candidate"]
    index: Annotated[int, Field(ge=1, le=9)]


class CommandIntent(Strict):
    intent: Literal["undo_last", "confirm_pending", "system_status", "recent_files", "save_note"]


intent_output = TypeAdapter(
    Annotated[SearchIntent | SelectIntent | CommandIntent, Field(discriminator="intent")]
)


class Citation(Strict):
    snippet_id: Annotated[str, StringConstraints(pattern=r"^S[1-6]$")]
    quote: Annotated[str, StringConstraints(min_length=1, max_length=160)]


class Claim(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    citations: Annotated[list[Citation], Field(min_length=1, max_length=3)]


class QAOutput(Strict):
    status: Literal["answered", "insufficient_evidence"]
    claims: Annotated[list[Claim], Field(max_length=5)]

    @model_validator(mode="after")
    def evidence_required(self):
        if (self.status == "answered") != bool(self.claims):
            raise ValueError("Answers require evidence and refusals must have no claims.")
        return self


def safe_text(value, limit=2000):
    value = unicodedata.normalize("NFC", value)
    return "".join(
        char
        for char in value
        if char in {"\n", "\t"} or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    )[:limit].strip()


def grounded(output, evidence):
    if output.status != "answered" or not output.claims:
        return []
    for claim in output.claims:
        for citation in claim.citations:
            quote = safe_text(citation.quote)
            if not quote or quote not in evidence.get(citation.snippet_id, ""):
                return []
    return output.claims


def command(text):
    normalized = unicodedata.normalize("NFKC", text).strip()
    if normalized in L0:
        return L0[normalized], None
    if re.fullmatch("[1-9]", normalized):
        return "select_candidate", int(normalized)
    note = re.fullmatch(r"保存笔记[\s：:]+(.+)", text.strip(), flags=re.DOTALL)
    return ("save_note", note[1]) if note else (None, None)
