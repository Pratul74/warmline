import re
from collections import Counter
from datetime import UTC, datetime
from html.parser import HTMLParser

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.integrations import get_integration
from app.services.signup import count_signup_request
from app.services.website_preview import fetch_public_html

SCANS_PER_WINDOW = 5
SCAN_WINDOW_SECONDS = 60
HEX = re.compile(r"#(?:[0-9a-f]{3}|[0-9a-f]{6})", re.IGNORECASE)
RGB = re.compile(r"rgb\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*\)")
CONTROL = re.compile(r"(?<![\w-])(?:button|nav|\.btn(?:-[\w-]+)?|\.button|\.navbar|\.cta)(?![\w-])")


def _hex_color(value: str) -> str | None:
    value = value.strip().lower()
    if HEX.fullmatch(value):
        return "#" + "".join(char * 2 for char in value[1:]) if len(value) == 4 else value
    if match := RGB.fullmatch(value):
        channels = [int(channel) for channel in match.groups()]
        if max(channels) <= 255:
            return "#" + "".join(f"{channel:02x}" for channel in channels)
    return None


def _background(style: str) -> str | None:
    color = None
    important = False
    for declaration in style.split(";"):
        key, _, value = declaration.partition(":")
        if key.strip().lower() not in {"background", "background-color"}:
            continue
        value, marker, _ = value.lower().partition("!important")
        if marker or not important:
            color = _hex_color(value)
            important = bool(marker)
    if color:
        red, green, blue = bytes.fromhex(color[1:])
        if max(red, green, blue) - min(red, green, blue) >= 24:
            return color
    return None


def _without_comments(source: str) -> str:
    parts = []
    start = 0
    while (comment := source.find("/*", start)) != -1:
        parts.append(source[start:comment])
        end = source.find("*/", comment + 2)
        if end == -1:
            return "".join(parts)
        start = end + 2
    parts.append(source[start:])
    return "".join(parts)


class PageColors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.metadata: set[str] = set()
        self.controls: Counter[str] = Counter()
        self.in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        props = {key: value or "" for key, value in attrs}
        if tag == "meta" and props.get("name", "").lower() == "theme-color":
            if color := _hex_color(props.get("content", "")):
                self.metadata.add(color)
        if tag == "style":
            self.in_style = True
        if tag in {"button", "nav"} or props.get("role") in {"button", "navigation"}:
            if color := _background(props.get("style", "")):
                self.controls[color] += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self.in_style = False

    def handle_data(self, data: str) -> None:
        if not self.in_style:
            return
        css = _without_comments(data)
        for rule in css.split("}"):
            before, delimiter, declarations = rule.rpartition("{")
            selector = before.rsplit("{", 1)[-1].lower()
            if delimiter and CONTROL.search(selector):
                if color := _background(declarations):
                    self.controls[color] += 1


def suggest_from_html(html: str) -> str | None:
    page = PageColors()
    page.feed(html)
    page.close()
    if len(page.metadata) == 1:
        return next(iter(page.metadata))
    candidates = page.controls.most_common(2)
    if candidates and (len(candidates) == 1 or candidates[0][1] > candidates[1][1]):
        return candidates[0][0]
    return None


async def reserve_color_scan(session: AsyncSession, *, account_id: int, integration_id: int) -> None:
    await get_integration(session, account_id=account_id, integration_id=integration_id)
    await count_signup_request(
        session, f"website-color:account:{account_id}", SCANS_PER_WINDOW, datetime.now(UTC),
        window_seconds=SCAN_WINDOW_SECONDS,
    )
    await session.commit()


async def suggest_website_color(url: str) -> str | None:
    return suggest_from_html(await fetch_public_html(url))
