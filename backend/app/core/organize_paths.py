from pathlib import PurePosixPath
from unicodedata import category

from app.core.path_guard import sensitive

INBOX = "_inbox"


def path_parts(value: str, max_depth: int | None = None) -> tuple[str, ...]:
    parts = tuple(value.split("/"))
    if (
        "\\" in value
        or (max_depth is not None and len(parts) > max_depth)
        or any(
            not part.strip()
            or part in {".", ".."}
            or part.startswith(".")
            or len(part.encode()) > 255
            or sensitive(PurePosixPath(part))
            or any(category(char) in {"Cc", "Cs"} for char in part)
            for part in parts
        )
    ):
        raise ValueError("Use a relative path with safe, visible components.")
    return parts


def top_folder_names(names: list[str]) -> list[str]:
    for name in names:
        if path_parts(name, 1)[0] == INBOX:
            raise ValueError("The inbox is reserved.")
    if len(set(names)) != len(names):
        raise ValueError("Managed top folders must be unique.")
    return names
