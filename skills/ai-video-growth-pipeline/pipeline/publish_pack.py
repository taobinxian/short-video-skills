"""为不同平台生成可直接复核的发布包装，并复用文字门禁。"""

from __future__ import annotations

import re
from pathlib import Path

from .models import ProductBrief, StrategyReport
from .rubric_gate import NUMERIC, _number_key, _redline, _supported_numbers
from .text_cleaner import clean_script_text


REDSEA_TAGS = {"#AI提效", "#育儿", "#人工智能", "#个人成长", "#生活方式", "#干货"}
ARTICLE_SEQUENCE = re.compile(r"第\s*一(?=\s*(?:[步节层条章段项]|部分|阶段))|最[后初近]")
ARTICLE_CLAIMS = re.compile(
    r"全网\s*第\s*一"
    r"|(?:提升|提高|增长|增加|节省|缩短|减少|降低|下降|提速)(?:[了约近达至]|\s)*"
    r"(?:\d+(?:\.\d+)?|[一二两三四五六七八九十百千万]+)\s*[%％倍成]"
    r"|(?:效率|转化率|销量|通过率|回购率|速度|效果)(?:直接)?(?:翻倍|翻番)"
    r"|(?:\d+|[一二两三四五六七八九十百千万]+)\s*(?:分钟|秒)见效"
)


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

## Bilibili

{title}

{body}

标签：{tag_line}

## 微信公众号

{title}

{body}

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


def build_article_draft(title, sections, audience="", cta="") -> str:
    """Turn narration into Markdown. Sections use title, narration (or text), and optional takeaways."""
    def clean(value):
        if not isinstance(value, str):
            raise ValueError("文章字段必须为文本。")
        return clean_script_text(value)["cleaned"]

    heading = " ".join(clean(title).splitlines())
    if not heading:
        raise ValueError("文章需要标题。")
    article = [f"# {heading}"]
    sources = [heading]
    if audience := clean(audience):
        article.append(f"适合读者：{audience}")
    count = 0
    for count, section in enumerate(sections, 1):
        if isinstance(section, str):
            section = {"narration": section}
        heading = " ".join(clean(section.get("title", f"第 {count} 节")).splitlines())
        narration = clean(section.get("narration", section.get("text", "")))
        takeaways = section.get("takeaways", section.get("bullets", []))
        if not isinstance(takeaways, (list, tuple)):
            raise ValueError("文章要点必须为列表。")
        bullets = [" ".join(clean(value).splitlines()) for value in takeaways]
        bullets = [re.sub(r"^[-*+]\s+", "", value) for value in bullets if value]
        sources.extend((heading, narration, *bullets))
        if not bullets and narration:
            sentences = re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", narration)
            last = next(fragment for fragment in reversed(sentences) if fragment)
            narration = narration[:narration.rfind(last)].rstrip()
            bullets = [" ".join(last.splitlines())]
        if not heading or not (narration or bullets):
            raise ValueError(f"文章第 {count} 节需要标题及内容。")
        article.append(f"## {heading}")
        if narration:
            article.append(narration)
        if bullets:
            article.append("\n".join(f"- {value}" for value in bullets))
    if not count:
        raise ValueError("文章至少需要一节。")
    if cta := clean(cta):
        article.append(cta)
    content = "\n\n".join(article) + "\n"
    if "\u625b" in content:
        raise ValueError("文章含禁用字符 U+625B。")
    supported = {_number_key(match.group()) for source in sources for match in NUMERIC.finditer(source)}
    # Mask only structural language for the shared gate. The original copy is kept in the draft.
    gate_text = ARTICLE_SEQUENCE.sub(lambda match: "序" * len(match.group()), content)
    if ARTICLE_CLAIMS.search(content) or _redline(gate_text, supported):
        raise ValueError("文章未通过极限词、虚数、隐私门禁。")
    return content


def write_article_draft(path: Path, title, sections, audience="", cta="") -> Path:
    content = build_article_draft(title, sections, audience, cta)
    path = Path(path)
    path.write_text(content, encoding="utf-8")
    return path
