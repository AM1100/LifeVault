import re

# Strip conversational scaffolding at phrase boundaries. Keep it inside names and
# compound terms, where it can be part of the user's search subject.
LEADING = re.compile(
    r"^(?:(?:请|麻烦)(?:你)?|(?:给|帮|替)我|我想(?:找|看|要)?|"
    r"发(?:一下|给我|我)|发送(?:一下|给我)|回传(?:一下|给我)?|"
    r"找(?:一下|找|(?=关于|有关|\s))|查(?:一下|找)|搜索(?:一下)?|"
    r"关于|有关|send\s+(?:me|the)\b|find\s+(?:me|the)\b)[\s，,:：]*",
    re.IGNORECASE,
)
FILE_KINDS = r"图片|照片|图像|截图|文件|文档|代码(?:文件|示例)?|PDF(?:文档|文件)?"
TRAILING = re.compile(
    rf"(?:\s*的\s*(?:相关)?\s*(?:{FILE_KINDS})|\s+(?:{FILE_KINDS}))\s*$",
    re.IGNORECASE,
)
VISUAL_REFERENCE = re.compile(
    r"(?:那|这)(?:一)?(?:张|份|个)(?:截图|图片|照片|图像|图|文件|文档|PDF)(?:里|中)?.*$",
    re.IGNORECASE,
)
QUESTION = re.compile(
    r"(?:(?:\s|里|中)*(?:我)?(?:听了|看了|花了|用了)?(?:多少|多久|几分钟)[^\s]*|"
    r"(?:里|中)?(?:有|是)什么)\s*$",
)
BARE_TYPE = re.compile(r"(?:图片|照片|截图|文件|文档|代码|PDF)$", re.IGNORECASE)
FILENAME_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,8}$")
LINKING = re.compile(r"(?<=\s)(?:的|和|以及)(?=\s)")


def search_phrase(query: str) -> str:
    original = query.strip(" \t\n，。！？!?")
    value = original
    while remainder := LEADING.sub("", value, count=1):
        if remainder == value:
            break
        value = remainder
    if FILENAME_SUFFIX.search(value):
        return value
    if value.startswith("找") and (value != original or BARE_TYPE.search(value)):
        value = value[1:].lstrip() or value
    value = VISUAL_REFERENCE.sub("", value) or value
    value = QUESTION.sub("", value) or value
    if value != original:
        value = BARE_TYPE.sub("", TRAILING.sub("", value) or value) or value
    else:
        value = TRAILING.sub("", value) or value
    return " ".join(LINKING.sub(" ", value).split()) or query.strip()
