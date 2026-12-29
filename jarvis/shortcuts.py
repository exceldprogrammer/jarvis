"""Simple requests that need no thinking. These answer at once instead of waiting for the language model."""
import re
from datetime import datetime

SITES = {"youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
         "whatsapp web": "https://web.whatsapp.com", "facebook": "https://www.facebook.com", "instagram": "https://www.instagram.com",
         "tiktok": "https://www.tiktok.com", "twitter": "https://x.com", "x": "https://x.com", "netflix": "https://www.netflix.com",
         "github": "https://github.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
         "google classroom": "https://classroom.google.com", "google docs": "https://docs.google.com", "reddit": "https://www.reddit.com"}
KEYS = {"volume up": ("volumeup", 5), "volume down": ("volumedown", 5), "mute": ("volumemute", 1), "unmute": ("volumemute", 1),
        "play pause": ("playpause", 1), "next song": ("nexttrack", 1), "previous song": ("prevtrack", 1)}
POLITE = re.compile(r"^(please|can you|could you|would you|will you|jarvis|okay|ok|now)[, ]+|[, ]+(please|for me|jarvis|now)$", re.I)
NUMBER = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "half an": .5}


def clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" .!?,").lower()
    while (shorter := POLITE.sub("", text)) != text:
        text = shorter
    return text


def match(text: str, installed) -> tuple[list[tuple[str, dict]], str] | str | None:
    """Returns tool calls with what to say afterwards, or just something to say, or None to let the model think.
    installed() lists app names; it is only called for "open ..."."""
    t = clean(text)
    now = datetime.now()
    if re.fullmatch(r"(what('s| is) the time|what time is it|tell me the time|what('s| is) the time now)", t):
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}."
    if re.fullmatch(r"what('s| is) (the date|today's date|the day)( today)?|what day is (it|today)( today)?", t):
        return f"It's {now.strftime('%A, %d %B')}."
    if m := re.fullmatch(r"(?:open|launch|start)(?: up)? (?:the )?(.{1,40}?)(?: app| website)?", t):
        name = m[1]
        apps = {a.lower() for a in installed()}
        if name in apps:
            return [("open_app", {"name": name})], f"Opening {name}."
        if name in SITES:
            return [("open_website", {"url": SITES[name]})], f"Opening {name}."
        if any(name in a for a in apps) and len(name) > 2:
            return [("open_app", {"name": name})], f"Opening {name}."
        return None
    t = re.sub(r"^turn (?:the )?(?:volume|sound) (up|down)$|^turn (?:it|that) (up|down)$|^(?:raise|increase) the volume$|^(?:lower|reduce|decrease) the volume$",
               lambda m: "volume " + (m[1] or m[2] or ("up" if m[0][0] in "ri" and not m[0].startswith("reduce") else "down")), t)
    t = {"louder": "volume up", "quieter": "volume down", "mute the sound": "mute", "play": "play pause", "pause": "play pause",
         "pause the music": "play pause", "play the music": "play pause", "pause the video": "play pause", "skip": "next song",
         "skip this song": "next song", "next track": "next song"}.get(t, t)
    if t in KEYS:
        key, times = KEYS[t]
        return [("press_keys", {"keys": key})] * times, "Done."
    if m := re.fullmatch(r"scroll (up|down)", t):
        return [("scroll", {"direction": m[1]})], "Done."
    if m := re.fullmatch(r"(left |right |double )?click", t):
        kind = (m[1] or "").strip()
        return [("click", {"button": "right" if kind == "right" else "left", "times": 2 if kind == "double" else 1})], "Done."
    if m := re.fullmatch(r"remind me in (half an|\w+) (minute|hour)s? to (.+)", t):
        n = NUMBER.get(m[1]) or (float(m[1]) if m[1].isdigit() else None)
        if n:
            return [("set_reminder", {"minutes": n * (60 if m[2] == "hour" else 1), "text": m[3]})], f"I'll remind you to {m[3]}."
    return None


# Which abilities a request may need. Showing the model only these keeps answers quick.
GROUPS = [
    (r"search|look (it |this |that )?up|google|news|weather|forecast|temperature|price|latest|who won|score", ["web_search"]),
    (r"\b(open|launch|start|website|site|browser|app)\b", ["open_app", "open_website"]),
    (r"mouse|click|scroll|drag|type\b|press|keyboard|shortcut|volume|mute|screen|button|cursor|pointer",
     ["move_mouse", "mouse_position", "click", "click_on", "drag_mouse", "scroll", "type_text", "press_keys", "look_at_screen"]),
    (r"\b(files?|folders?|documents?|downloads?|desktop|delete|save|read|note)\b", ["list_folder", "read_file", "write_file", "delete_file"]),
    (r"remind|reminder|timer|alarm", ["set_reminder"]),
    (r"watch|look out|keep an eye|tell me when|let me know when|disturb|quiet|status|battery|disk|check(ing)? in|start(ing)? with",
     ["watch_for", "stop_watching", "status_report", "do_not_disturb", "set_check_ins", "start_with_computer"]),
    (r"remember|forget|don't forget", ["remember", "forget"]),
    (r"\b(skill|teach yourself|learn (how )?to|program|code|script|write (me )?an? .*(game|app|program|script))\b", ["create_skill", "delete_skill", "write_program"]),
    (r"computer|laptop|\bpc\b|system", ["system_info", "status_report"]),
]


def wanted_tools(text: str, skills: dict) -> set[str]:
    t = text.lower()
    names = {n for pattern, group in GROUPS if re.search(pattern, t) for n in group}
    for name, info in skills.items():
        words = set(re.findall(r"[a-z]{4,}", (name.replace("_", " ") + " " + info["description"]).lower())) - {"user", "this", "that", "with", "from", "works", "what", "your"}
        if words & set(re.findall(r"[a-z]{4,}", t)):
            names.add(name)
    return names
