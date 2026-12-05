"""Bounded non-executing HTML and embedded job data extraction."""

import json
from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .security import InvalidURLError, NoContentError, normalize_url

_IGNORED = ("script", "style", "noscript", "template", "svg", "nav", "header", "footer")


def _visible(markup: str) -> tuple[str, str]:
    soup = BeautifulSoup(markup, "html.parser")
    for tag in list(soup.find_all(_IGNORED)):
        tag.decompose()
    title = " ".join(soup.title.get_text(" ", strip=True).split()) if soup.title else ""
    return title, " ".join(soup.get_text(" ", strip=True).split())


@dataclass(frozen=True)
class Extraction:
    text: str
    title: str
    provider: str


def _string(value: dict, *keys: str) -> str:
    return next((value[key].strip() for key in keys if isinstance(value.get(key), str) and value[key].strip()), "")


def _embedded(soup: BeautifulSoup, source: str) -> Extraction | None:
    best = None
    best_score = 0
    visited = 0
    for script in soup.find_all("script", limit=64):
        if str(script.get("type", "")).lower() not in ("application/ld+json", "application/json", "text/json"):
            continue
        content = script.string or script.get_text()
        if len(content) > 256 * 1024:
            continue
        try:
            pending = [json.loads(content)]
        except (ValueError, RecursionError):
            continue
        while pending and visited < 2048:
            value = pending.pop()
            visited += 1
            if isinstance(value, list):
                pending.extend(reversed(value[:2048]))
                continue
            if not isinstance(value, dict):
                continue
            pending.extend(child for child in value.values() if isinstance(child, (dict, list)))
            kinds = value.get("@type", [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            is_job = isinstance(kinds, list) and any(isinstance(kind, str) and kind.lower() == "jobposting" for kind in kinds)
            title = _visible(_string(value, "title", "name", "jobTitle", "positionName"))[1]
            description = _visible(_string(value, "responsibilities", "description", "jobDescription"))[1]
            requirements = _visible(_string(value, "qualifications", "requirements", "requirement", "experienceRequirements"))[1]
            if not title or len(description + requirements) < 80 or (not is_job and (not description or not requirements)):
                continue
            identifier = value.get("identifier", "")
            identifier = _string(identifier, "value", "name") if isinstance(identifier, dict) else identifier if isinstance(identifier, str) else ""
            score = 5 * is_job + 2 + 2 * (len(description) >= 50) + 2 * (len(requirements) >= 30) + 3 * bool(identifier and identifier in source)
            if score < 5 or score <= best_score:
                continue
            sections = ["职位：" + title]
            organization = value.get("hiringOrganization", {})
            organization = _string(organization, "name") if isinstance(organization, dict) else ""
            metadata = [part for part in (_string(value, "employmentType"), organization) if part]
            if metadata:
                sections.append("招聘类型：" + " · ".join(metadata))
            locations = value.get("jobLocation", [])
            locations = locations if isinstance(locations, list) else [locations]
            places = []
            for location in locations[:50]:
                address = location.get("address", {}) if isinstance(location, dict) else {}
                if isinstance(address, dict):
                    place = " ".join(part for part in (_string(address, "addressLocality", "addressRegion"), _string(address, "addressCountry")) if part)
                    if place:
                        places.append(place)
            if places:
                sections.append("工作地点：" + "、".join(places))
            if identifier:
                sections.append("职位编号：" + identifier)
            if description:
                sections.append("岗位职责\n" + description)
            if requirements:
                sections.append("岗位要求与加分项\n" + requirements)
            best = Extraction("\n\n".join(sections), title, "embedded-json")
            best_score = score
    return best


def extract_document(content: bytes, content_type: str, source: str) -> Extraction:
    markup = content.decode("utf-8", errors="replace")
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "text/plain":
        text = " ".join(markup.split())
        title = ""
    elif media in ("application/json", "application/ld+json", "text/json"):
        # A synthetic inert script lets JSON resources share the bounded job
        # parser without interpolating markup or executing page code.
        soup = BeautifulSoup("", "html.parser")
        script = soup.new_tag("script", type="application/json")
        script.string = markup
        soup.append(script)
        embedded = _embedded(soup, source)
        if embedded:
            return embedded
        raise NoContentError()
    elif media in ("", "text/html", "application/xhtml+xml"):
        embedded = _embedded(BeautifulSoup(markup, "html.parser"), source)
        if embedded:
            return embedded
        title, text = _visible(markup)
    else:
        raise NoContentError()
    # Titles alone do not make a dynamic shell useful.
    if len(text.removeprefix(title).strip()) < 40:
        raise NoContentError()
    return Extraction(text, title, "generic-html")


def observed_urls(content: bytes, source: str, content_type: str) -> tuple[str, ...]:
    """Expose only observed GET candidates, never execute page code."""
    if content_type.split(";", 1)[0].lower() not in ("", "text/html", "application/xhtml+xml"):
        return ()
    soup = BeautifulSoup(content, "html.parser")
    result = []
    for tag in soup.find_all(("a", "script", "link"), limit=128):
        value = tag.get("src") if tag.name == "script" else tag.get("href")
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            target = normalize_url(urljoin(source, value))
        except InvalidURLError:
            continue
        if target != source and target not in result:
            result.append(target)
        if len(result) == 32:
            break
    return tuple(result)
