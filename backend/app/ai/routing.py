import re
from typing import Literal

Tier = Literal["L2", "L3"]

COMPLEX_QUESTION = re.compile(
    r"对比|比较|总[结結]所有|[综綜]合分析|[区區]别|"
    r"\b(?:compare|contrast|differences?|synthesi[sz]e|summari[sz]e all)\b",
    re.IGNORECASE,
)


def qa_tier(question: str, evidence_asset_ids: set[str]) -> Tier:
    if len(evidence_asset_ids) >= 2 or COMPLEX_QUESTION.search(question):
        return "L3"
    return "L2"
