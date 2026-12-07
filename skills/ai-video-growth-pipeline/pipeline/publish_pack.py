"""为不同平台生成可直接复核的发布包装，并复用文字门禁。"""

from __future__ import annotations

import re
from pathlib import Path

from .models import ProductBrief, StrategyReport
from .rubric_gate import _redline, _supported_numbers


REDSEA_TAGS = {"#AI提效", "#育儿", "#人工智能", "#个人成长", "#生活方式", "#干货"}


def _short(value: str, limit: int = 20) -> str:
    value = re.sub(r"[\r\n]+", "", value).strip(" 。！？?!")
    return value[:limit]


def _tags(brief: ProductBrief, report: StrategyReport) -> list[str]:
    text = " ".join([brief.product_name, brief.category, brief.audience_hint, *brief.selling_points])
    pain = "错题找不到" if "错题" in text else "重复操作卡住"
    pain2 = "周末复测" if "复测" in text else "操作难复核"
    scene = "小学错题整理" if "小学" in text or "错题" in text else f"{brief.category}使用"
    scene2 = "空白题卷打印" if "打印" in text else "真实场景演示"
    brand = "#" + re.sub(r"[^\w\u4e00-\u9fff]+", "", brief.product_name.split("·")[0])[:12]
    values = [f"#{pain}", f"#{pain2}", f"#{scene}", f"#{scene2}", brand]
    return [value for value in values if value not in REDSEA_TAGS][:5]


def build_publish_meta(brief: ProductBrief, report: StrategyReport) -> str:
    script = report.scripts[0]
    title = _short(script.title or brief.product_name)
    alternative = _short("周末复测，先把错题留住") if "错题" in script.to_json() else _short(script.title)
    tags = _tags(brief, report)
    tag_line = " ".join(tags)
    audience = brief.audience_hint or report.audience.primary.name
    body = "\n".join(beat.dialogue for beat in script.beats[:3])
    first_comment = "五年级+错题" if "错题" in script.to_json() else "同行+1"
    content = f"""# 发布包装

## 小红书

主推标题：{title}

备选标题：{alternative}

{audience}常见的卡点，是把题留下了，却要到周末重新翻找。\n{body}

标签：{tag_line}

## 视频号

陪作业的人会懂，周末打开手机，原题、空白答题区和复测记录能接着看。同行转发时，也能直接对照这条操作路径。

标签：{tag_line}

## 抖音

错题先留住。\n周末直接复测。

标签：{tag_line}

## 置顶首评

评论口令：{first_comment}
"""
    validate_publish_meta(content, brief)
    return content


def validate_publish_meta(content: str, brief: ProductBrief) -> None:
    titles = re.findall(r"(?:主推标题|备选标题)：(.+)", content)
    if any(len(title.strip()) > 20 for title in titles):
        raise ValueError("发布包装标题超过 20 字。")
    tags = re.findall(r"标签：(.+)", content)
    if any(tag in REDSEA_TAGS for line in tags for tag in line.split()):
        raise ValueError("发布包装含红海泛词标签。")
    if _redline(content, _supported_numbers(brief)):
        raise ValueError("发布包装未通过 0 极限词、0 虚数、0 隐私门禁。")


def write_publish_meta(path: Path, brief: ProductBrief, report: StrategyReport) -> Path:
    path.write_text(build_publish_meta(brief, report), encoding="utf-8")
    return path
