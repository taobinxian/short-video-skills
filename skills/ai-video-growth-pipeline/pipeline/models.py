"""流水线输入、策略产物和稳定的 JSON 契约。"""

from __future__ import annotations

import base64
import json
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from types import UnionType
from typing import ClassVar, Self, get_args, get_origin, get_type_hints
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


TEMPLATES = ("痛点型", "机制促销型", "证据型", "场景型", "种草型", "剧情型")
HOOKS = ("猎奇揭秘", "放大痛点", "情感共鸣", "直观效果", "人群圈定", "背书承诺",
         "场景激发", "剧情引入", "促销优惠", "国货情怀")
TIMELINES = {
    15: ((0, 3), (3, 8), (8, 15)),
    24: ((0, 3), (3, 7), (7, 13), (13, 18), (18, 24)),
    25: ((0, 3), (3, 8), (8, 18), (18, 25)),
    30: ((0, 4), (4, 9), (9, 17), (17, 23), (23, 30)),
    80: ((0, 10), (10, 22), (22, 33), (33, 38), (38, 50), (50, 62), (62, 72), (72, 80)),
}
LEGACY_30_TIMELINE = ((0, 3), (3, 8), (8, 15), (15, 22), (22, 30))
DIRECT_ROLES = ("pain_scene", "comparison_mg", "workflow_demo", "result_evidence", "lifestyle_cta")
STORY_ROLES = ("story_hook", "real_proof", "story_pain", "story_bridge", "real_chat_scroll", "real_diagnosis",
               "real_split_compare", "story_payoff_cta")
VISUAL_ROLES = DIRECT_ROLES + STORY_ROLES
SCRIPT_ROLES = {24: DIRECT_ROLES, 25: DIRECT_ROLES[:2] + DIRECT_ROLES[3:], 30: DIRECT_ROLES, 80: STORY_ROLES}
VIDEO_MODES = {
    "product_direct": {"title": "直白功能拆解模式", "duration": "45 秒", "use_case": "批量快测、投流与新卖点验证"},
    "story_contrast": {"title": "故事 + 实拍对比模式", "duration": "75–100 秒（主推稿 80 秒）",
                       "use_case": "个人 IP 主力推荐，适用于视频号、小红书和抖音起号与主推片"},
}
STORY_IMAGE_FIELDS = ("story_hook_image", "story_pain_image", "story_build_image", "story_payoff_image",
                      "real_proof_image", "real_proof_closeup_image", "real_chat_image")
PROMPT_LABELS = (
    ("basic_attributes", "基础属性"),
    ("shooting_relation", "拍摄关系"),
    ("scene", "场景"),
    ("character", "人物"),
    ("storyboard_and_dialogue", "分镜与口播"),
    ("realism_and_physics", "真实感与物理"),
    ("negative_constraints", "负面约束"),
)


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def write_json(path: Path, value) -> Path:
    path.write_text(json_text(value) + "\n", encoding="utf-8")
    return path


def strict_json(text: str):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 含重复字段 {key}")
            result[key] = value
        return result

    def nonfinite(_token):
        raise ValueError("JSON 数字必须有限")

    return json.loads(text, object_pairs_hook=unique, parse_constant=nonfinite)


def _decode(value, expected, path):
    origin = get_origin(expected)
    if origin is list and isinstance(value, list):
        return [_decode(item, get_args(expected)[0], f"{path}[{i}]") for i, item in enumerate(value)]
    if origin is UnionType:
        for option in get_args(expected):
            try:
                return _decode(value, option, path)
            except ValueError:
                continue
    elif isinstance(expected, type) and issubclass(expected, JsonModel):
        return expected.from_dict(value)
    elif expected is float and type(value) in (int, float):
        return float(value)
    elif not origin and type(value) is expected:
        return value
    raise ValueError(f"{path} 字段类型不符合约定")


class JsonModel:
    json_keys: ClassVar[dict[str, str]] = {}

    def to_dict(self) -> dict:
        return {self.json_keys.get(key, key): value for key, value in asdict(self).items()}

    def to_json(self) -> str:
        return json_text(self.to_dict())

    @classmethod
    def from_json(cls, value: str) -> Self:
        return cls.from_dict(strict_json(value))

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        if not isinstance(data, dict):
            raise ValueError(f"{cls.__name__} 必须是 JSON 对象")
        names = {cls.json_keys.get(field.name, field.name): field.name for field in fields(cls)}
        if set(data) - set(names):
            raise ValueError(f"{cls.__name__} 含未知 JSON 字段")
        hints = get_type_hints(cls)
        try:
            return cls(**{names[key]: _decode(value, hints[names[key]], key) for key, value in data.items()})
        except TypeError:
            raise ValueError(f"{cls.__name__} 缺少必填字段") from None


@dataclass
class ProductBrief(JsonModel):
    product_name: str
    category: str = "通用消费"
    price_mechanism: str = ""
    selling_points: list[str] = field(default_factory=list)
    audience_hint: str = ""
    product_images: list[str] = field(default_factory=list)
    reference_character_image: str | None = None
    portrait_image: str = ""
    portrait_cutout_image: str = ""
    competitor_references: list[str] = field(default_factory=list)
    video_mode: str = "product_direct"
    story_hook_image: str = ""
    story_pain_image: str = ""
    story_build_image: str = ""
    story_payoff_image: str = ""
    real_proof_image: str = ""
    real_proof_closeup_image: str = ""
    real_chat_image: str = ""
    real_proof_highlight_box: list[float] = field(default_factory=list)
    real_proof_closeup_box: list[float] = field(default_factory=list)
    story_timestamps: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.product_name = self.product_name.strip()
        self.category = self.category.strip() or "通用消费"
        self.price_mechanism = self.price_mechanism.strip()
        self.audience_hint = self.audience_hint.strip()
        for name in ("selling_points", "product_images", "competitor_references"):
            values = getattr(self, name) or []
            setattr(self, name, [value.strip() for value in values if value.strip()])
        if self.reference_character_image is not None:
            self.reference_character_image = self.reference_character_image.strip() or None
        for name in ("portrait_image", "portrait_cutout_image", *STORY_IMAGE_FIELDS):
            setattr(self, name, getattr(self, name).strip())
        if not isinstance(self.video_mode, str) or self.video_mode not in VIDEO_MODES:
            raise ValueError("video_mode 须为 product_direct 或 story_contrast")
        for name in ("real_proof_highlight_box", "real_proof_closeup_box"):
            box = getattr(self, name)
            if box and (len(box) != 4 or not all(type(value) in (int, float) and 0 <= value <= 100 for value in box)
                        or box[2] <= 0 or box[3] <= 0 or box[0] + box[2] > 100 or box[1] + box[3] > 100):
                raise ValueError(f"{name} 须为图内的四个百分比坐标，宽高须大于零")
        self.story_timestamps = [label.strip() for label in self.story_timestamps]
        if self.story_timestamps and (len(self.story_timestamps) != 3 or not all(self.story_timestamps)):
            raise ValueError("story_timestamps 须为开场、搭工具、收尾的三条时间标签")
        if not self.product_name or not self.selling_points:
            raise ValueError("请提供产品名和至少一条原始卖点")

    def resolve_images(self, base: Path) -> Self:
        def absolute(value):
            return str((base / Path(value).expanduser()).resolve())

        reference = self.reference_character_image
        optional = ("portrait_image", "portrait_cutout_image", *STORY_IMAGE_FIELDS)
        return replace(self, product_images=[absolute(p) for p in self.product_images],
                       reference_character_image=absolute(reference) if reference else None,
                       **{name: absolute(value) for name in optional if (value := getattr(self, name))})


@dataclass
class SellingPoints5D(JsonModel):
    function: str
    effect: str
    emotion: str
    trust: str
    differentiation: str


@dataclass
class Persona(JsonModel):
    name: str
    age: str
    city: str
    identity: str
    pain_points: list[str]


@dataclass
class Audience(JsonModel):
    primary: Persona
    secondary: Persona
    mismatch_warnings: list[str]


@dataclass
class Scene(JsonModel):
    name: str
    situation: str
    action: str
    evidence: str


@dataclass
class BuyPoint(JsonModel):
    sell_point: str
    buy_point: str
    consumer_voice: str


@dataclass
class MatrixCombination(JsonModel):
    template: str
    hook: str
    priority: str
    status: str
    opening_line: str
    direction: str


@dataclass
class Beat(JsonModel):
    start: int
    end: int
    dialogue: str
    visual_action: str
    visual_role: str = ""
    value_capsule: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.visual_role and self.visual_role not in VISUAL_ROLES:
            raise ValueError("分镜 visual_role 不符合约定")

    @property
    def timecode(self) -> str:
        return f"{self.start}-{self.end}s"


@dataclass
class ModularVideoPrompt(JsonModel):
    basic_attributes: str
    shooting_relation: str
    scene: str
    character: str
    storyboard_and_dialogue: str
    realism_and_physics: str
    negative_constraints: str

    def to_prompt_text(self) -> str:
        return "\n\n".join(f"{index:02d} {label}\n{getattr(self, key)}"
                           for index, (key, label) in enumerate(PROMPT_LABELS, 1))


@dataclass
class VideoScript(JsonModel):
    title: str
    template: str
    hook: str
    duration_seconds: int
    audience: str
    scene: str
    buy_point: str
    product_in_center_0_3s: bool
    beats: list[Beat]
    prompt: ModularVideoPrompt

    @property
    def timeline(self) -> tuple[tuple[int, int], ...]:
        return tuple((beat.start, beat.end) for beat in self.beats)

    @property
    def uses_direct_timeline(self) -> bool:
        return self.duration_seconds == 30 and self.timeline == TIMELINES[30]

    @property
    def uses_story_contrast_timeline(self) -> bool:
        return self.duration_seconds == 80 and self.timeline == TIMELINES[80]


@dataclass
class StrategyReport(JsonModel):
    selling_points_5d: SellingPoints5D
    audience: Audience
    scenes: list[Scene]
    sell_to_buy: list[BuyPoint]
    content_matrix: list[MatrixCombination]
    scripts: list[VideoScript]

    json_keys = {
        "selling_points_5d": "01_selling_points_5d",
        "audience": "02_audience",
        "scenes": "03_scenes",
        "sell_to_buy": "04_sell_to_buy",
        "content_matrix": "05_content_matrix",
        "scripts": "06_scripts",
    }

    def __post_init__(self):
        expected = {(template, hook) for template in TEMPLATES for hook in HOOKS}
        actual = {(item.template, item.hook) for item in self.content_matrix}
        if actual != expected or len(self.content_matrix) != len(expected):
            raise ValueError("内容矩阵必须完整覆盖 6×10 组合，每格一条")
        for item in self.content_matrix:
            if item.priority != template_priority(item.template) or item.status not in {"推荐", "可测试", "素材待补"}:
                raise ValueError("矩阵母版优先级或素材状态不符合约定")
        if not self.scenes or not self.sell_to_buy or len(self.scripts) < 3:
            raise ValueError("策略须包含场景、买点翻译和至少三套脚本")
        for script in self.scripts:
            allowed = (TIMELINES.get(script.duration_seconds),)
            if script.duration_seconds == 30:
                allowed += (LEGACY_30_TIMELINE,)
            if (script.template not in TEMPLATES or script.hook not in HOOKS or
                    script.timeline not in allowed):
                raise ValueError("脚本母版、开头技巧或时间轴不符合约定")


def template_priority(template: str) -> str:
    return "主力跑量" if template in TEMPLATES[:2] else "辅助种草"


def image_data_uri(path: Path, max_bytes: int = 8 * 1024 * 1024) -> str:
    with path.open("rb") as image:
        data = image.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("参考图超出单图体积限制")
    if data.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        kind = "webp"
    else:
        raise ValueError("参考图须为 JPEG、PNG 或 WebP")
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def request_json(url: str, headers: dict, payload: dict) -> dict:
    request = Request(url, data=json_text(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError
        result = strict_json(raw.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError
        return result
    except HTTPError as exc:
        raise RuntimeError(f"服务返回 HTTP {exc.code}，请核对接口、凭证和模型权限") from None
    except (URLError, OSError, ValueError):
        raise RuntimeError("服务连接失败或没有返回有效 JSON") from None
