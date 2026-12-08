"""四维可解释规则门禁。先评分，修复后按同一规则独立复评。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .models import SCRIPT_ROLES, JsonModel, ProductBrief, StrategyReport, json_text
from .strategy_engine import local_strategy, storyboard_text


WEIGHTS = {
    "黄金 3 秒与产品视觉重心": 30,
    "人群 × 场景 × 买点": 25,
    "去 AI 味与真实物理": 25,
    "广告法与文本合规": 20,
}
HOOK, MATCH, REALISM, COMPLIANCE = WEIGHTS
ABSOLUTES = re.compile(r"彻底|根治|100\s*[%％]|绝对|唯一|顶级|首选|稳赚|颠覆|第一|最")
VAGUE = re.compile(r"年轻漂亮(?:的)?(?:女生|女孩|女性)|高颜值美女|精致美女|女神级颜值|高级感大片")
PRIVACY = re.compile(
    r"(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{17}[\dXx](?!\w)"
    r"|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?:https?|file)://[^\s，。；、）”\"']+"
    r"|(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^\s，。；、）”\"']+"
    r"|(?:真实姓名|孩子姓名|学生姓名|姓名|校名|学校|班级|地址|住址|微信号|群号|联系电话|电话|手机号|身份证号)\s*[:：]\s*[^\s，。；、！\"']+"
    r"|(?:[\u4e00-\u9fff]{2,12}(?:小学|中学|幼儿园)(?=[一二三四五六七八九\d]年级|[一二三四五六七八九\d]班))"
)
NUMERIC = re.compile(
    r"(?:\d+(?:\.\d+)?|[一二两三四五六七八九十百千万]+)\s*(?:[%％]|倍|折|元|块钱|天内|万件|万人|人(?:复购|推荐|购买|好评|验证|试用)|分钟(?:见效|搞定|完成)|秒(?:见效|搞定|识别))"
    r"|(?:效率|转化率|销量|通过率|回购率|速度|效果)(?:直接)?(?:翻倍|翻番)"
    r"|(?:提升|提高|节省|减少|降低)[一二两三四五六七八九十]成"
)
THEMES = re.compile(r"「(重生|穿越|霸总|爽文|恐吓|擦边)」题材")


@dataclass
class DimensionScore(JsonModel):
    name: str
    score: int
    weight: int
    issues: list[str]


@dataclass
class RoundScore(JsonModel):
    score: int
    dimensions: list[DimensionScore]


@dataclass
class RubricResult(JsonModel):
    round1_score: int
    round2_score: int
    round1: RoundScore
    round2: RoundScore
    repair_log: list[str]
    passed: bool


@dataclass
class Assessment:
    scorecard: RoundScore
    sections: dict[str, set[str]]
    scripts: list[set[str]]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _number_key(value: str) -> str:
    return re.sub(r"^一(?=秒识别)", "1", re.sub(r"\s+", "", value).replace("％", "%"))


def _supported_numbers(brief: ProductBrief) -> set[str]:
    return {_number_key(match.group()) for source in [brief.price_mechanism, *brief.selling_points]
            for match in NUMERIC.finditer(source) if not (ABSOLUTES.search(source) or PRIVACY.search(source))}


def _redline(value, supported: set[str]) -> bool:
    return any(ABSOLUTES.search(line) or PRIVACY.search(line) or
               any(_number_key(match.group()) not in supported for match in NUMERIC.finditer(line))
               for line in _strings(value))


def public_brief(brief: ProductBrief, *, keep_references: bool = False) -> ProductBrief:
    """移除可识别的文本隐私与极限词，保留本地资产选择。"""
    def clean(text):
        return ABSOLUTES.sub("", PRIVACY.sub("（已脱敏）", text)).strip(" ，。；！")

    references = []
    if keep_references:
        for value in brief.competitor_references:
            if re.fullmatch(r"https?://[^\s]+", value) and not re.search(r"[@?#]", value):
                references.append(value)
            else:
                references.append(clean(value))
    points = []
    for value in brief.selling_points:
        if ABSOLUTES.search(value) or PRIVACY.search(value):
            value = clean(NUMERIC.sub("", value))
            if not re.search(r"[\u4e00-\u9fffA-Za-z]", value) or value == "（已脱敏）":
                value = "以产品实物演示确认使用方式"
        points.append(value)
    return replace(brief, product_name=clean(brief.product_name) or "产品",
                   category=clean(brief.category), audience_hint=clean(brief.audience_hint),
                   price_mechanism="" if ABSOLUTES.search(brief.price_mechanism) or PRIVACY.search(brief.price_mechanism)
                   else brief.price_mechanism, selling_points=points, competitor_references=references,
                   story_timestamps=[clean(label) or "时间待核" for label in brief.story_timestamps])


def _opening_checks(script) -> list[tuple[bool, str]]:
    opening = script.beats[0]
    first_phrase = re.split(r"[，。？！；,.?!;]", opening.dialogue, maxsplit=1)[0]
    spoken = re.sub(r"[\W_]", "", first_phrase if script.uses_direct_timeline or script.uses_story_contrast_timeline
                    else opening.dialogue)
    lengths = [len(re.sub(r"[\W_]", "", beat.dialogue)) for beat in script.beats]
    if script.uses_direct_timeline:
        # The 30-second windows are for picture planning. Voiced shots follow the recorded narration.
        dialogue_fits = sum(lengths) / 5 + 1.35 <= 45
    else:
        dialogue_fits = all(length <= (beat.end - beat.start) * 5
                            for beat, length in zip(script.beats, lengths, strict=True))
    checks = [
        (script.product_in_center_0_3s and bool(re.search(r"(?:产品|手机|物件|包装|屏幕).{0,12}(?:居中|正中央|画面中心|中轴|视觉重心)", opening.visual_action))
         and not re.search(r"(?:没有|没|不|未)(?:把|让|放)?(?:产品)?居中", opening.visual_action),
         "0–3s 缺少可核验的产品居中动作"),
        (4 <= len(spoken) <= 15 and not re.match(r"大家好|今天|欢迎|我是|这款产品", spoken),
         "0–3s 需要直接开口的短钩子"),
        (dialogue_fits and all(lengths) and all(beat.visual_action.strip() for beat in script.beats),
         "分段缺少可执行动作或口播超出对应时长预算"),
    ]
    if script.uses_story_contrast_timeline:
        checks.append((all(len(clause) <= 15 for beat in script.beats for clause in
                           re.findall(r"[^，。？！；、：]+[，。？！；、：]?", re.sub(r"\s+", "", beat.dialogue))),
                       "故事稿的字幕子句含标点须在 15 字内"))
    return checks


def _realism_checks(script) -> list[tuple[bool, str]]:
    prompt = script.prompt
    return [
        ("9:16" in prompt.basic_attributes and re.search(rf"\b{script.duration_seconds}\s*秒", prompt.basic_attributes)
         and re.search(r"手持|手拍", prompt.basic_attributes) and re.search(r"(仅|只).{0,5}[一1]\s*(名|位|个).{0,5}人", prompt.shooting_relation)
         and re.search(r"俯拍|主镜头|肩侧|机位", prompt.shooting_relation) and "自然光" in prompt.scene,
         "基础属性、单人机位或自然光缺失"),
        (not VAGUE.search(json_text(script.to_dict())) and all(
            re.search(group, prompt.character) for group in (r"发丝|碎发|发缝|发梢", r"淡妆|素颜|眉形|妆容", r"衣|袖|棉", r"中近景|特写|半身")),
         "人物描述泛化或缺少发丝、妆容、衣着和景别"),
        (all(re.search(group, prompt.realism_and_physics) for group in (
            r"压缩|码率", r"承托|支撑", r"形变|受力", r"衣着|衣袖", r"一致|连续"))
         and all(re.search(group, prompt.negative_constraints) for group in (
             r"禁止|不得", r"第二人|他人", r"多余手指|多余肢体", r"产品变形", r"比例漂移", r"乱码")),
         "缺少物理连续性、压缩质感或明确负面约束"),
        (all(beat.timecode in prompt.storyboard_and_dialogue and beat.dialogue in prompt.storyboard_and_dialogue
             and beat.visual_action in prompt.storyboard_and_dialogue for beat in script.beats),
         "提示词分镜与脚本分秒不一致"),
    ]


def assess(brief: ProductBrief, report: StrategyReport) -> Assessment:
    supported = _supported_numbers(brief)
    themes = THEMES.findall(" ".join(report.audience.mismatch_warnings))
    sections = {name: set() for name in ("selling_points_5d", "audience", "scenes", "sell_to_buy", "content_matrix")}
    keys = report.to_dict()
    observations: dict[str, list[tuple[bool, str]]] = {name: [] for name in WEIGHTS}

    def record(dimension, checks, target, label):
        for valid, message in checks:
            observations[dimension].append((bool(valid), f"{label} · {message}"))
            if not valid:
                target.add(dimension)

    for name, issues in sections.items():
        value = keys[report.json_keys[name]]
        record(COMPLIANCE, [(not _redline(value, supported), "含极限词、无出处数字或可识别隐私")], issues, name)
    for name, checks in {
        "selling_points_5d": [(all(keys["01_selling_points_5d"].values()), "五维卖点有空缺")],
        "audience": [(all(person.name and person.age and person.city and person.identity and person.pain_points
                          for person in (report.audience.primary, report.audience.secondary)), "画像字段有空缺"),
                     (bool(report.audience.mismatch_warnings), "缺少题材错配检查")],
        "scenes": [(all(scene.name and scene.situation and scene.action and scene.evidence for scene in report.scenes), "场景或证据动作有空缺")],
        "sell_to_buy": [([item.sell_point for item in report.sell_to_buy] == brief.selling_points
                         and all(item.buy_point and item.consumer_voice for item in report.sell_to_buy), "卖点与买点未逐项对应")],
        "content_matrix": [(all(item.opening_line and item.direction for item in report.content_matrix)
                            and not any(theme in json_text(keys["05_content_matrix"]) for theme in themes), "矩阵有空缺或引入已拦截题材")],
    }.items():
        record(MATCH, checks, sections[name], name)

    scripts = []
    scene_names = {scene.name for scene in report.scenes}
    buying_points = {item.buy_point for item in report.sell_to_buy}
    for index, script in enumerate(report.scripts, 1):
        label = f"脚本 {index:02d}"
        issues = set()
        record(HOOK, _opening_checks(script), issues, label)
        record(MATCH, [
            (script.audience == report.audience.primary.name and script.scene in scene_names and script.buy_point in buying_points,
             "脚本未对准主攻人群、报告场景或可追溯买点"),
            (not any(theme in script.to_json() for theme in themes), "脚本使用了已拦截题材"),
        ], issues, label)
        expected_roles = SCRIPT_ROLES.get(script.duration_seconds) if script.duration_seconds != 30 or script.uses_direct_timeline else None
        if expected_roles:
            roles = tuple(beat.visual_role for beat in script.beats)
            record(MATCH, [
                (roles == expected_roles or (script.duration_seconds == 25 and not any(roles)), "分镜缺少对应的声画角色"),
                (bool(re.search(r"评论区留[^，。]+，领[^。！？]+", script.beats[-1].dialogue)), "末幕缺少可执行的评论口令"),
            ], issues, label)
        if script.uses_direct_timeline:
            opening, comparison, workflow, result, close = script.beats
            record(MATCH, [
                ("三个" in opening.dialogue and "直接" in opening.dialogue and "真正的坑" in comparison.dialogue,
                 "开场缺少三个明确问题或旧做法的原因"),
                (re.search(r"一(?:不用|解决).+二(?:不用|解决)", workflow.dialogue) and
                 re.match(r"三(?:不怕|解决)", result.dialogue) and "解放" in close.dialogue,
                 "口播未按一、二、三交代解决方案并说清谁得到解放"),
                ([len(beat.value_capsule) for beat in script.beats] == [2, 2, 1, 1, 1] and
                 all(value.strip() for beat in script.beats for value in beat.value_capsule),
                 "五幕缺少直白价值标牌"),
            ], issues, label)
        record(REALISM, _realism_checks(script), issues, label)
        record(COMPLIANCE, [(not _redline(script.to_dict(), supported), "含极限词、无出处数字或可识别隐私")],
               issues, label)
        scripts.append(issues)

    dimensions = [DimensionScore(name, round(weight * sum(valid for valid, _ in observations[name]) /
                                             len(observations[name])), weight,
                                 [issue for valid, issue in observations[name] if not valid])
                  for name, weight in WEIGHTS.items()]
    return Assessment(RoundScore(sum(d.score for d in dimensions), dimensions), sections, scripts)


def evaluate(brief: ProductBrief, draft: StrategyReport) -> tuple[StrategyReport, RubricResult]:
    first = assess(brief, draft)
    safe = public_brief(brief, keep_references=True)
    baseline = local_strategy(safe)
    changes = {}
    log = []
    for name, issues in first.sections.items():
        if issues:
            changes[name] = getattr(baseline, name)
            log.append(f"{draft.json_keys[name]} · {'、'.join(key for key in WEIGHTS if key in issues)}，用简报事实补齐。")
    revised = replace(draft, **changes)
    revised.audience = replace(revised.audience, mismatch_warnings=list(dict.fromkeys(
        [*baseline.audience.mismatch_warnings, *revised.audience.mismatch_warnings])))

    scripts = []
    for index, (script, issues) in enumerate(zip(revised.scripts, first.scripts, strict=True)):
        backup = baseline.scripts[min(index, len(baseline.scripts) - 1)]
        if script.audience != revised.audience.primary.name or script.scene not in {s.name for s in revised.scenes} or (
                script.buy_point not in {p.buy_point for p in revised.sell_to_buy}):
            issues = issues | {MATCH}
        if ({MATCH, COMPLIANCE} & issues or
                (HOOK in issues and (script.uses_direct_timeline or script.uses_story_contrast_timeline)) or
                (issues and script.timeline != backup.timeline)):
            scene = next((s.name for s in revised.scenes if s.name == backup.scene), revised.scenes[0].name)
            buy_point = next((p.buy_point for p in revised.sell_to_buy if p.buy_point == backup.buy_point),
                             revised.sell_to_buy[0].buy_point)
            prompt = replace(backup.prompt, scene=revised.scenes[0].situation) if scene != backup.scene else backup.prompt
            script = replace(backup, audience=revised.audience.primary.name, scene=scene, buy_point=buy_point, prompt=prompt)
        elif issues:
            if HOOK in issues:
                beats = [replace(beat, **({"visual_action": fallback.visual_action} if i == 0 else {}),
                                 dialogue=fallback.dialogue if i == 0 or not beat.dialogue.strip() or
                                 len(re.sub(r"[\W_]", "", beat.dialogue)) > (beat.end - beat.start) * 5 else beat.dialogue)
                         if beat.visual_action.strip() else fallback
                         for i, (beat, fallback) in enumerate(zip(script.beats, backup.beats, strict=True))]
                script = replace(script, beats=beats, product_in_center_0_3s=True)
            prompt = backup.prompt if REALISM in issues else script.prompt
            script = replace(script, prompt=replace(prompt, storyboard_and_dialogue=storyboard_text(script.beats)))
        if issues:
            log.append(f"脚本 {index + 1:02d} · {'、'.join(key for key in WEIGHTS if key in issues)}，已改写并同步提示词时间轴。")
        scripts.append(script)
    revised = replace(revised, scripts=scripts)
    second = assess(safe, revised).scorecard
    passed = all(item.score / item.weight >= 0.8 for item in second.dimensions) and all(
        not item.issues for item in second.dimensions if item.name in {HOOK, MATCH, REALISM, COMPLIANCE})
    return revised, RubricResult(first.scorecard.score, second.score, first.scorecard, second,
                                 log or ["首轮命中全部规则，第二轮独立复核通过。"], passed)
