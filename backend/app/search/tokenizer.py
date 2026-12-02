import logging
import re
from tempfile import TemporaryDirectory
from threading import Lock

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_lock = Lock()
_tokenizer = None


def tokenizer():
    global _tokenizer
    if _tokenizer is None:
        with _lock:
            if _tokenizer is None:
                import jieba

                instance = jieba.Tokenizer()
                jieba.setLogLevel(logging.WARNING)
                with TemporaryDirectory(prefix="lifevault-jieba-") as directory:
                    instance.tmp_dir = directory
                    instance.initialize()
                _tokenizer = instance
    return _tokenizer


def segment(value: str) -> str:
    return (
        " ".join(
            word
            for term in tokenizer().cut_for_search(value)
            for word in WORDS.findall(term.casefold())
        )
        if value.strip()
        else ""
    )


def query_tokens(value: str) -> list[str]:
    cleaned = " ".join(WORDS.findall(value.casefold()))
    if not cleaned:
        return []
    return list(
        dict.fromkeys(word for term in tokenizer().cut(cleaned) for word in WORDS.findall(term))
    )


def match_expression(tokens: list[str]) -> str:
    return " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)
