"""Go-authoritative campus recruitment adapters. No arbitrary POST tools."""

import json
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

from .extractors import _visible
from .fetcher import CrawlResult
from .security import NoContentError, UpstreamError


def _clean(values):
    return list(dict.fromkeys(value.strip() for value in values if isinstance(value, str) and value.strip()))


def _name(value):
    return value.get("i18n_name") or value.get("name", "") if isinstance(value, dict) else ""


async def provider_result(fetcher, page):
    target = urlsplit(page.source)
    alibaba = target.hostname == "campus-talent.alibaba.com" and re.fullmatch(r"/campus/position/([0-9]+)/?", target.path)
    byte = target.hostname == "jobs.bytedance.com" and re.fullmatch(r"/campus/position/([0-9]+)/detail/?", target.path)
    if not alibaba and not byte:
        return None
    try:
        if alibaba:
            markup = page.content.decode("utf-8", errors="replace")
            token = re.search(r"__token__\s*:\s*[\"']([^\"']+)[\"']", markup)
            if not token:
                raise UpstreamError()
            channel = re.search(r"channelCodeMap\s*:\s*\{.{0,1000}?\bcampus\s*:\s*[\"']([^\"']+)[\"']", markup, re.S)
            endpoint = urlunsplit((target.scheme, target.netloc, "/position/detail", urlencode({"_csrf": token[1]}), ""))
            response = await fetcher.provider_request(endpoint, payload={"id": alibaba[1], "channel": channel[1] if channel else "new_campus_group_official_site", "language": "zh"}, referer=page.source, cookies=page.cookies)
            body = json.loads(response.content)
            if body.get("success") is not True:
                raise UpstreamError()
            job = body["content"]
            title = job.get("name", "")
            metadata = _clean([job.get("batchName"), job.get("categoryName")])
            locations = _clean(job.get("workLocations", []))
            organization = _clean(job.get("circleNames", []))
            code = ""
            provider = "alibaba-campus"
        else:
            endpoint = urlunsplit((target.scheme, target.netloc, "/api/v1/job/posts/" + byte[1], "", ""))
            response = await fetcher.provider_request(endpoint, referer=page.source)
            body = json.loads(response.content)
            job = body["data"]["job_post_detail"]
            if body.get("code") != 0 or not job.get("id"):
                raise UpstreamError()
            title = job.get("title", "")
            recruit = job.get("recruit_type", {})
            metadata = _clean([_name(recruit.get("parent", {})), _name(recruit), _name(job.get("job_category", {}))])
            locations = _clean([_name(job.get("city_info", {})), *(_name(city) for city in job.get("city_list", []))])
            organization = []
            code = job.get("code", "")
            provider = "bytedance-campus"
        title = _visible(title)[1]
        sections = ["职位：" + title] if title else []
        for label, values, separator in (("招聘类型：", metadata, " · "), ("工作地点：", locations, "、"), ("招聘组织：", organization, "、")):
            if values:
                sections.append(label + separator.join(values))
        if code:
            sections.append("职位编号：" + code)
        for key, label in (("description", "岗位职责\n"), ("requirement", "岗位要求与加分项\n")):
            value = _visible(job.get(key, ""))[1]
            if value:
                sections.append(label + value)
        text = "\n\n".join(sections)
        if len(text) < 80:
            raise NoContentError()
        return CrawlResult(text, title, page.source, provider)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise UpstreamError() from None
