"""Resolve explicit short questions locally, before opening or indexing a track."""
import re


def clip_for(question):
    """Return (start, end, exact instant) or leave the full timeline available."""
    # List markers are not timestamps. Keep leading decimals (e.g. 1.25–2s).
    q = re.sub(r"(?m)^[ \t]*\d+[.、)）](?!\d)[ \t]*", "", question.strip().lower())
    n = r"(\d+(?:\.\d+)?)"
    unit = r"(?:秒|s(?:ec(?:ond)?s?)?(?![a-z]))"
    prefix = rf"(?:前|开头|片头|开场|\bfirst)\s*{n}\s*{unit}"
    ends = {float(t) for t in re.findall(prefix, q)}
    if ends:
        # An explicitly bounded clip can have its own ending. Inside a subquestion
        # “A？之后 B？” orders events; “前 5 秒之后” still asks outside the clip.
        q = re.sub(r"片段的?(?:结尾|末尾|结束)", "片段", q)
        heading, separator, body = q.partition("\n")
        if separator and re.search(prefix, heading):
            q = heading + separator + re.sub(r"(?<=[?？])[ \t]*之后", " ", body)
    if re.search(r"全片|全程|整[个条部段]|从头到尾|中段|中间|片尾|结尾|结束|之后|以前|之前|以后|"
                 r"后面|后来|后续|再看|\b(?:whole|entire|middle|end|before|after|throughout)\b", q):
        return None
    # Only narrow the scope for a single, unambiguous time instruction.
    span = re.search(rf"(?<![\d.:\-]){n}\s*{unit}?\s*(?:到|至|[-–~—]|to)\s*第?\s*{n}\s*{unit}", q)
    if span:
        a, b = map(float, span.groups())
        if 0 <= a < b <= a + 16 and not re.search(r"\d|开头|开场|片头", q[:span.start()] + q[span.end():]):
            return a, b, None
        return None
    clock = re.search(r"(?:^|在|\bat\s+)(\d{1,3}):([0-5]\d(?:\.\d+)?)(?![\d:])", q)
    if clock and not re.search(r"\d|开头|片头|开场|最后|末尾|\blast\b", q[:clock.start()] + q[clock.end():]):
        t = 60 * int(clock[1]) + float(clock[2])
        return max(0, t - 2), t + 2, t
    if ends:
        # Repeating the same scope does not add a second time anchor.
        rest = re.sub(prefix, "", q)
        if len(ends) > 1 or re.search(r"\d|[和与及跟]\s*(?:最后|末尾|整体)|and (?:the )?last", rest):
            return None
        end, = ends
        return (0, end, None) if 0 < end <= 16 else None
    if len(re.findall(n, q)) > 1:
        return None
    if re.search(r"最后|末尾|\blast\b", q):
        return None
    point = re.search(rf"(?:第|\bat\s+)\s*{n}\s*{unit}", q)
    if point and not re.search(r"开头|开场|片头|开始到|前后各", q):
        t = float(point[1])
        return max(0, t - 2), t + 2, t
    # Without an explicit time, a numbered list might ask about multiple parts.
    if not re.search(r"\d|然后|接着|从.+到|\bthen\b", question, re.I) and re.search(
            r"开头|片头|开场|一开始|\b(?:intro|opening|beginning)\b", q):
        return 0, 15, None
    return None
