"""Timer event timestamps describe a cache match, never an inferred UI input frame."""


def timing(event):
    frame = event.get("frame")
    if type(frame) is not int or frame < 0:
        return "unknown"
    return {"timerCacheExact": "exact", "timerCacheInterpolated": "estimated"}.get(
        event.get("frameSource"), "unknown")


def supplement(event, journal):
    """Fill a missing match only if it belongs to one unambiguous operation."""
    if event.get("frame") is not None or event.get("uniqueId") is None or event.get("timestamp") is None:
        return event
    identity = ("uniqueId", "timestamp", "opName", "charName", "gridRow", "gridCol", "directionName")
    matches = [row for row in journal if all(row.get(k) == event.get(k) for k in identity)]
    if len(matches) == 1 and timing(matches[0]) != "unknown":
        return matches[0]
    return event
