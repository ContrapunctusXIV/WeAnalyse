"""Synthetic legacy iOS demo dataset for WeAnalyse 2.0.

generate_demo(out_dir, seed=2025) creates a deterministic, entirely fictional
legacy iOS backup:

* MM.sqlite            — one Chat_<md5(wxid)> table per conversation
* WCDB_Contact.sqlite  — a Friend table whose dbContactRemark blobs follow the
                         WeAnalyse 1.0 basicTool.GetName byte layout
                         (blob[1] = UTF-8 byte length, blob[2:2+length] = name)

The story is intentionally "report-shaped": 20 friends, 6 group chats and 2
official accounts produce ~26,000 non-system messages over the whole of 2025,
with workday/weekend contrast, Spring Festival / National Day / year-end
peaks, one obvious peak day (Dec 31, ~430 messages), a 45-day streak
(Nov 17 – Dec 31), a 22–23h golden hour, late-night chatter, a clear top
contact (林夏), a clear top group speaker (周航 in 大学室友群), 40+ frequent
Chinese words, bracketed emoji and all 16 normalized message kinds.

Deterministic: the same seed always produces the same messages.  Nothing is
written outside out_dir.  Typical full-size generation takes ~1–3 seconds.
"""
from __future__ import annotations

import hashlib
import random
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

__all__ = ["generate_demo"]

TZ = ZoneInfo("Asia/Shanghai")
YEAR = 2025
DEFAULT_SEED = 2025
DEFAULT_TARGET_NON_SYSTEM = 26000
DEFAULT_SYSTEM_MESSAGES = 180

# ---------------------------------------------------------------------------
# Cast: 20 friends, 6 groups, 2 official accounts.  All names are fictional.
# The integer is the non-system message budget; relative weights derive from
# dividing by 26,000 so scale/days do not change the story proportions.
# ---------------------------------------------------------------------------

_FRIEND_SPECS: tuple[tuple[str, str, int], ...] = (
    ("林夏", "wxid_linxia2025", 5150),
    ("陈知远", "wxid_chenzhiyuan2025", 2000),
    ("苏晚", "wxid_suwan2025", 1300),
    ("周航", "wxid_zhouhang2025", 1200),
    ("许嘉树", "wxid_xujiashu2025", 1000),
    ("沈星", "wxid_shenxing2025", 800),
    ("宋予", "wxid_songyu2025", 700),
    ("唐棠", "wxid_tangtang2025", 600),
    ("叶青", "wxid_yeqing2025", 550),
    ("江禾", "wxid_jianghe2025", 500),
    ("陆沉", "wxid_luchen2025", 450),
    ("白露", "wxid_bailu2025", 400),
    ("程野", "wxid_chengye2025", 350),
    ("温言", "wxid_wenyan2025", 300),
    ("方糖", "wxid_fangtang2025", 260),
    ("小满", "wxid_xiaoman2025", 230),
    ("阿梨", "wxid_ali2025", 200),
    ("老赵", "wxid_laozhao2025", 180),
    ("夏至", "wxid_xiazhi2025", 160),
    ("顾南", "wxid_gunan2025", 140),
)

_GROUP_SPECS: tuple[tuple[str, str, int, tuple[tuple[str, float], ...]], ...] = (
    (
        "大学室友群",
        "10001@chatroom",
        2400,
        (("周航", 0.30), ("我", 0.22), ("许嘉树", 0.18), ("唐棠", 0.16), ("陈知远", 0.14)),
    ),
    (
        "项目冲刺小分队",
        "10002@chatroom",
        1900,
        (("许嘉树", 0.28), ("我", 0.24), ("陈知远", 0.20), ("苏晚", 0.16), ("陆沉", 0.12)),
    ),
    (
        "家人闲话群",
        "10003@chatroom",
        1500,
        (("妈妈", 0.33), ("爸爸", 0.25), ("我", 0.22), ("姐姐", 0.20)),
    ),
    (
        "高中同学会",
        "10004@chatroom",
        1300,
        (("沈星", 0.26), ("宋予", 0.23), ("我", 0.18), ("叶青", 0.18), ("江禾", 0.15)),
    ),
    (
        "周末羽毛球",
        "10005@chatroom",
        1100,
        (("周航", 0.30), ("程野", 0.25), ("我", 0.20), ("夏至", 0.15), ("顾南", 0.10)),
    ),
    (
        "城市漫游者",
        "10006@chatroom",
        900,
        (("沈星", 0.28), ("唐棠", 0.22), ("叶青", 0.20), ("白露", 0.16), ("我", 0.14)),
    ),
)

_OFFICIAL_SPECS: tuple[tuple[str, str, int], ...] = (
    ("城市天气", "gh_weather2025", 250),
    ("每日读诗", "gh_poem2025", 180),
)

_EXTRA_CONTACTS: tuple[tuple[str, str], ...] = (
    ("妈妈", "wxid_mama2025"),
    ("爸爸", "wxid_baba2025"),
    ("姐姐", "wxid_jiejie2025"),
)

# Zero-message days chosen so the longest active streak is exactly
# 2025-11-17 .. 2025-12-31 (45 days).  Everything else is active.
_OFF_DAYS: frozenset[tuple[int, int]] = frozenset({
    (1, 5), (1, 19), (2, 16), (2, 23), (3, 2), (3, 23), (4, 13), (5, 11),
    (5, 25), (6, 8), (6, 22), (7, 6), (7, 20), (8, 3), (8, 17), (9, 14),
    (9, 28), (10, 19), (10, 26), (11, 16),
})

# ---------------------------------------------------------------------------
# Text corpus: category word banks, sentence templates, curated lines, emoji.
# The weights were tuned against weanalyse.text.count_words so that jieba
# yields 40+ readable frequent Chinese words with "哈哈" on top.
# ---------------------------------------------------------------------------

_WORD_CATEGORIES: dict[str, dict[str, int]] = {
    "social": {
        "哈哈": 42, "笑死": 12, "离谱": 8, "绝了": 7, "不错": 8, "开心": 8,
        "太棒了": 6, "恭喜": 5, "期待": 6, "加油": 8, "谢谢": 8, "辛苦": 6,
        "早安": 5, "晚安": 10, "好久不见": 3, "约饭": 4, "感动": 3, "羡慕": 3,
        "牛啊": 3, "稳了": 2, "抱抱": 3,
    },
    "food": {
        "吃饭": 20, "火锅": 14, "奶茶": 14, "咖啡": 12, "烧烤": 8, "蛋糕": 7,
        "冰淇淋": 5, "聚餐": 8, "外卖": 8, "小龙虾": 4, "麻辣烫": 4, "水果": 4,
        "早餐": 6, "午饭": 5, "晚饭": 6, "夜宵": 4,
    },
    "work": {
        "项目": 14, "开会": 10, "加班": 14, "下班": 14, "方案": 8, "报告": 8,
        "数据": 7, "代码": 10, "上线": 7, "发布": 5, "版本": 5, "需求": 8,
        "设计": 5, "测试": 7, "评审": 5, "会议": 6, "出差": 4, "请假": 4,
        "报销": 4, "工资": 5, "年终奖": 4, "同事": 6, "老板": 6, "客户": 4,
        "复盘": 3, "排期": 3, "进度": 4,
    },
    "life": {
        "考试": 5, "论文": 7, "学习": 7, "复习": 5, "面试": 4, "毕业": 4,
        "结婚": 4, "爸妈": 7, "回家": 8, "睡觉": 12, "天气": 10, "下雨": 6,
        "生日": 6, "拍照": 6, "逛街": 5, "打球": 7, "游戏": 8, "追剧": 7,
        "健身": 6, "跑步": 5, "爬山": 5, "露营": 4, "旅行": 10, "火车": 4,
        "机票": 5, "酒店": 4, "周末": 16, "起床": 5, "早饭": 4, "散步": 3,
        "理发": 3, "买菜": 3,
    },
    "festival": {
        "新年": 8, "春节": 5, "红包": 10, "年夜饭": 4, "春晚": 4, "烟花": 5,
        "跨年": 6, "倒计时": 4, "愿望": 5, "祝福": 6, "健康": 6, "平安": 5,
        "顺遂": 3, "国庆": 5, "中秋": 4, "元旦": 4, "圣诞": 3, "团圆": 3,
        "拜年": 3, "压岁钱": 2,
    },
    "smalltalk": {
        "今天": 12, "明天": 12, "晚上": 12, "感觉": 8, "最近": 8, "下午": 6,
        "上午": 4, "中午": 6, "刚才": 4, "现在": 4, "有空": 5, "回头": 3,
        "改天": 3, "马上": 2, "等会": 3, "一会儿": 2,
    },
}

_TEMPLATES: dict[str, tuple[str, ...]] = {
    "social": (
        "{a}，{b}！", "哈哈哈，{a}，{b}。", "真的{a}，{b}。", "{a}！{b}！",
        "今天也是{a}的一天，{b}。", "{a}，{b}，你呢？", "感觉{a}，{b}。",
    ),
    "food": (
        "中午{a}，晚上{b}。", "今天{a}，{b}。", "周末{a}，{b}。", "{a}，{b}，约吗？",
        "想吃{a}，还想{b}。", "晚上{a}，{b}。", "刚点了{a}，{b}。",
    ),
    "work": (
        "今天{a}，{b}。", "{a}，{b}，忙完了。", "明天{a}，{b}。", "又在{a}，{b}了。",
        "{a}，{b}，加油。", "下午{a}，晚上{b}。", "这周{a}，{b}。",
    ),
    "life": (
        "今天{a}，{b}。", "明天{a}，{b}。", "周末{a}，{b}。", "{a}，{b}，一起吗？",
        "最近{a}，{b}。", "晚上{a}，{b}。", "听说{a}，{b}。",
    ),
    "festival": (
        "{a}快乐！{b}！", "祝大家{a}，{b}。", "今年{a}，{b}。",
        "{a}，{b}，新年快乐。", "一起{a}，{b}。",
    ),
    "smalltalk": (
        "{a}{b}，{c}。", "{a}，{b}，{c}。", "{a}{b}。", "{a}，{b}。",
        "感觉{b}，{a}{c}。",
    ),
}

_CATEGORY_DEFAULT: dict[str, float] = {
    "social": 0.34, "food": 0.14, "work": 0.12, "life": 0.19, "festival": 0.02, "smalltalk": 0.19,
}

_CATEGORY_WEIGHTS_BY_CONV: dict[str, dict[str, float]] = {
    "林夏": {"social": 0.40, "food": 0.16, "work": 0.05, "life": 0.21, "festival": 0.02, "smalltalk": 0.16},
    "陈知远": {"social": 0.36, "food": 0.14, "work": 0.15, "life": 0.16, "festival": 0.02, "smalltalk": 0.17},
    "苏晚": {"social": 0.34, "food": 0.14, "work": 0.10, "life": 0.24, "festival": 0.02, "smalltalk": 0.16},
    "周航": {"social": 0.38, "food": 0.15, "work": 0.08, "life": 0.20, "festival": 0.02, "smalltalk": 0.17},
    "许嘉树": {"social": 0.32, "food": 0.14, "work": 0.20, "life": 0.16, "festival": 0.02, "smalltalk": 0.16},
    "项目冲刺小分队": {"social": 0.22, "food": 0.14, "work": 0.40, "life": 0.06, "festival": 0.01, "smalltalk": 0.17},
    "家人闲话群": {"social": 0.30, "food": 0.18, "work": 0.04, "life": 0.25, "festival": 0.05, "smalltalk": 0.18},
    "大学室友群": {"social": 0.42, "food": 0.18, "work": 0.06, "life": 0.12, "festival": 0.03, "smalltalk": 0.19},
    "高中同学会": {"social": 0.40, "food": 0.14, "work": 0.08, "life": 0.14, "festival": 0.04, "smalltalk": 0.20},
    "周末羽毛球": {"social": 0.30, "food": 0.14, "work": 0.06, "life": 0.30, "festival": 0.02, "smalltalk": 0.18},
    "城市漫游者": {"social": 0.30, "food": 0.16, "work": 0.04, "life": 0.28, "festival": 0.03, "smalltalk": 0.19},
}

_EMOJI_WEIGHTS: dict[str, int] = {
    "[捂脸]": 28, "[强]": 14, "[玫瑰]": 11, "[破涕为笑]": 8, "[偷笑]": 7,
    "[旺柴]": 6, "[吃瓜]": 5, "[机智]": 4, "[呲牙]": 4, "[爱心]": 3,
    "[庆祝]": 3, "[烟花]": 2, "[红包]": 2, "[蛋糕]": 2, "[啤酒]": 2,
    "[苦涩]": 2, "[害羞]": 2, "[太阳]": 2, "[月亮]": 2, "[加油]": 2,
}

_CURATED_COMMON: tuple[str, ...] = (
    "今天加班到好晚，终于下班了[捂脸]", "刚到家，累死了，晚安。", "周末一起吃火锅吗？",
    "奶茶到了，快来拿。", "生日快乐！礼物已经准备好了。", "新年快乐，红包拿来[红包]",
    "今天天气不错，出去走走吧。", "论文终于写完了，开心！", "考试加油，你一定可以的。",
    "谢谢你的礼物，太喜欢了。", "没事，慢慢来，别着急。", "好久不见，最近怎么样？",
    "今晚的电影太好看了，强烈推荐。", "早上好，新的一天也要加油。", "这周的项目终于上线了，庆祝一下！",
    "刚刚看到你的照片，拍得真好看。", "下周去旅行，机票和酒店都订好了。", "回去路上注意安全，到了跟我说。",
    "哈哈哈哈哈，笑死我了[破涕为笑]", "明天开会别迟到，记得带电脑。", "晚上有空吗？一起吃饭。",
    "天冷了，多穿点衣服。", "中秋快乐！记得吃月饼。", "国庆打算回家看看爸妈。",
    "跨年倒计时，烟花准备好了吗？", "又下雨了，出门记得带伞。",
)

_CURATED_BY_CONV: dict[str, tuple[str, ...]] = {
    "林夏": (
        "周末一起去看电影吗？", "奶茶到了，快来拿。", "今晚的月亮好圆，拍给你看。",
        "刚到家，你也早点休息。", "明天早上叫我起床。", "下个月去旅行，机票订好了吗？",
        "你上次推荐的那家火锅，我们去试试。", "照片拍得真好看，发我一张。",
        "新年快乐，明年也要一起跨年。", "生日快乐！礼物已经准备好了。",
    ),
    "项目冲刺小分队": (
        "这周的需求评审改到明天上午。", "代码已经提交了，等测试通过。",
        "今晚又要加班了，大家辛苦了。", "版本明天发布，今天最后再检查一遍。",
        "方案我改完了，等会儿发群里。", "客户说要加一个小的改动。",
        "周末前把报告交一下。", "刚才的会议纪要发群里了。",
    ),
    "家人闲话群": (
        "周末回家吃饭吗？", "天气冷了，记得多穿点。", "今晚吃火锅，早点回来。",
        "你爸把菜都买好了。", "到家了记得说一声。", "春节的车票抢到了吗？",
        "年夜饭订在哪家？", "身体健康最重要。",
    ),
    "大学室友群": (
        "周末聚餐，老地方见。", "国庆一起回学校看看吧。", "上次那家烧烤真不错。",
        "过年回来聚一次。", "我请客，奶茶管够。", "跨年一起倒数，谁也别缺席。",
    ),
    "高中同学会": (
        "同学聚会定在下个月，大家有空吗？", "听说你要结婚了，恭喜！",
        "毕业十年了，时间真快。", "过年都回家吗？", "照片我发群里了。",
    ),
    "周末羽毛球": (
        "周六下午打球，来吗？", "场地订好了，三点开始。", "今天下雨，打球改期吧。",
        "记得带球拍和水。", "打完球一起去吃饭。",
    ),
    "城市漫游者": (
        "周末去爬山吗？", "发现一家很棒的咖啡店。", "一起去拍照吧。",
        "这条路线适合散步。", "露营的装备准备好了吗？", "秋天的落叶真好看。",
    ),
}

_OFFICIAL_TEXTS: dict[str, tuple[str, ...]] = {
    "城市天气": (
        "【城市天气】今天多云转晴，18～26℃，适合出门走走。",
        "【城市天气】今天有阵雨，记得带伞，路面湿滑注意安全。",
        "【城市天气】明日晴，气温 21～29℃，紫外线较强，注意防晒。",
        "【城市天气】冷空气来袭，明天降温 6℃，记得添衣。",
        "【城市天气】周末天气不错，适合郊游和拍照。",
        "【城市天气】今天空气质量优，适合户外运动。",
        "【城市天气】午后有雷阵雨，出行请提前安排。",
        "【城市天气】今天是晴天，最高气温 30℃，多喝水。",
        "【城市天气】今晚月色很好，适合散步。",
        "【城市天气】温馨提醒：昼夜温差大，早出晚归记得带件外套。",
    ),
    "每日读诗": (
        "【每日读诗】海上生明月，天涯共此时。 — 张九龄《望月怀远》",
        "【每日读诗】但愿人长久，千里共婵娟。 — 苏轼《水调歌头》",
        "【每日读诗】春风得意马蹄疾，一日看尽长安花。 — 孟郊《登科后》",
        "【每日读诗】山重水复疑无路，柳暗花明又一村。 — 陆游《游山西村》",
        "【每日读诗】长风破浪会有时，直挂云帆济沧海。 — 李白《行路难》",
        "【每日读诗】采菊东篱下，悠然见南山。 — 陶渊明《饮酒》",
        "【每日读诗】行到水穷处，坐看云起时。 — 王维《终南别业》",
        "【每日读诗】人间四月芳菲尽，山寺桃花始盛开。 — 白居易《大林寺桃花》",
        "【每日读诗】千淘万漉虽辛苦，吹尽狂沙始到金。 — 刘禹锡《浪淘沙》",
        "【每日读诗】不畏浮云遮望眼，自缘身在最高层。 — 王安石《登飞来峰》",
        "【每日读诗】莫愁前路无知己，天下谁人不识君。 — 高适《别董大》",
        "【每日读诗】一年好景君须记，最是橙黄橘绿时。 — 苏轼《赠刘景文》",
    ),
}

_STICKER_WEIGHTS: dict[str, int] = {
    "猫猫震惊": 20, "熊猫头": 16, "狗头保命": 14, "兔兔比心": 12, "柴犬微笑": 10,
    "青蛙叹气": 8, "小黄脸": 8, "猫咪鼓掌": 6, "仓鼠打滚": 5, "企鹅点头": 4,
}
_LINK_TITLES: tuple[str, ...] = (
    "周末去哪儿：城市散步地图", "十部适合假期重看的电影", "打工人午餐指南",
    "今年最值得去的五个小城", "秋季露营装备清单", "如何把一张照片拍好看",
    "新年计划：从早睡开始", "三月读书清单", "这份攻略请收好", "本地宝藏小店合集",
    "2025 年度歌单", "一周天气早知道",
)
_LOCATIONS: tuple[str, ...] = (
    "天河公园", "珠江新城", "白云山", "大学城", "北京路", "海心沙", "琶洲", "东山口", "沙面", "越秀公园",
)
_CARD_NAMES: tuple[str, ...] = ("林夏", "周航", "苏晚", "陈知远", "许嘉树", "唐棠")
_FILE_NAMES: tuple[str, ...] = (
    "周报.docx", "活动方案.pdf", "旅行清单.xlsx", "论文终稿.docx", "预算表.xlsx",
    "会议纪要.docx", "照片打包.zip",
)
_APPLET_NAMES: tuple[str, ...] = ("打车小程序", "电影购票", "点餐小程序", "共享单车", "快递查询")
_TRANSFER_AMOUNTS: tuple[str, ...] = ("¥52.00", "¥66.00", "¥88.00", "¥100.00", "¥120.00", "¥200.00")
_REDPACKET_TITLES: tuple[str, ...] = ("恭喜发财，大吉大利", "新年快乐", "生日快乐", "天天开心", "好运连连")
_QUOTE_TITLES: tuple[str, ...] = ("周末一起吃饭吗", "这个方案我觉得可以", "晚安，明天见", "刚到家", "哈哈哈哈", "奶茶到了")
_OTHER_TEXTS: tuple[str, ...] = ("视频号：城市夜晚的烟火气", "一条来自视频号的新消息", "收到了一个未知类型的消息")

_EMOJI_RE = re.compile(r"\[[^\[\]\s]{1,8}\]")

_KIND_WEIGHTS: dict[str, dict[str, float]] = {
    "friend": {
        "text": 0.84, "image": 0.055, "sticker": 0.045, "voice": 0.022, "video": 0.007,
        "link": 0.006, "location": 0.004, "call": 0.003, "transfer": 0.003, "redpacket": 0.002,
        "quote": 0.008, "file": 0.001, "applet": 0.001, "card": 0.001, "other": 0.001,
    },
    "group": {
        "text": 0.76, "image": 0.04, "sticker": 0.055, "voice": 0.012, "video": 0.006,
        "link": 0.022, "location": 0.008, "call": 0.005, "transfer": 0.003, "redpacket": 0.008,
        "quote": 0.045, "file": 0.012, "applet": 0.012, "card": 0.003, "other": 0.002,
    },
    "official": {"text": 0.90, "link": 0.07, "image": 0.02, "video": 0.01},
}

_TYPE_BY_KIND: dict[str, int] = {
    "text": 1, "image": 3, "voice": 34, "video": 43, "sticker": 47, "location": 48,
    "link": 49, "card": 42, "call": 50, "transfer": 49, "redpacket": 49, "quote": 49,
    "file": 49, "applet": 49, "other": 9999,
}

# Hour-of-day weights: late night 0–5 is ~8%, 22:00 is the single busiest
# hour and 22–23 together carry roughly 20% of all messages.
_HOUR_WEIGHTS: tuple[float, ...] = (
    0.032, 0.026, 0.018, 0.008, 0.004, 0.006,
    0.012, 0.026, 0.038, 0.032, 0.036, 0.044,
    0.054, 0.040, 0.040, 0.044, 0.050, 0.060,
    0.072, 0.080, 0.090, 0.118, 0.130, 0.100,
)


@dataclass(slots=True)
class _Conv:
    name: str
    username: str
    kind: str
    target: int
    table: str
    speakers: tuple[tuple[str, float], ...] = ()


@dataclass(slots=True)
class _Rec:
    ts: int
    conv: str
    conv_kind: str
    kind: str
    is_self: bool | None
    sender: str


# ---------------------------------------------------------------------------
# Small weighted-choice helpers (all deterministic with the shared Random).
# ---------------------------------------------------------------------------


def _weighted_pick(rng: random.Random, values: list, weights: list[float]):
    return rng.choices(values, weights=weights, k=1)[0]


def _md(day: date) -> tuple[int, int]:
    return day.month, day.day


def _chat_table(wxid: str) -> str:
    return "Chat_" + hashlib.md5(wxid.encode("utf-8")).hexdigest()


def _remark_blob(name: str) -> bytes:
    """Legacy dbContactRemark blob: byte 1 is the UTF-8 length; name follows."""
    raw = name.encode("utf-8")
    if len(raw) > 127:
        raise ValueError("demo contact name is too long for the legacy blob layout")
    return bytes([0x0A, len(raw)]) + raw


def _build_conversations() -> tuple[list[_Conv], list[tuple[str, str, str]]]:
    convs: list[_Conv] = []
    contacts: list[tuple[str, str, str]] = []
    for name, wxid, target in _FRIEND_SPECS:
        convs.append(_Conv(name=name, username=wxid, kind="friend", target=target, table=_chat_table(wxid)))
        contacts.append((wxid, name, "friend"))
    for name, wxid, target, speakers in _GROUP_SPECS:
        convs.append(
            _Conv(name=name, username=wxid, kind="group", target=target, table=_chat_table(wxid), speakers=speakers)
        )
        contacts.append((wxid, name, "group"))
    for name, wxid, target in _OFFICIAL_SPECS:
        convs.append(_Conv(name=name, username=wxid, kind="official", target=target, table=_chat_table(wxid)))
        contacts.append((wxid, name, "official"))
    for name, wxid in _EXTRA_CONTACTS:
        contacts.append((wxid, name, "friend"))
    known = {name for _wxid, name, _kind in contacts}
    for conv in convs:
        for speaker, _weight in conv.speakers:
            if speaker != "我" and speaker not in known:
                raise AssertionError("group speaker without a contact row: " + speaker)
    return convs, contacts


# ---------------------------------------------------------------------------
# Schedule: daily counts, holiday multipliers, special peaks.
# ---------------------------------------------------------------------------


def _holiday_multiplier(day: date) -> float:
    md = _md(day)
    m = 1.0
    if md == (1, 1):
        m *= 2.0
    if (1, 28) <= md <= (2, 4):
        m *= 2.0
    if md == (1, 28):
        m *= 1.25
    if md == (1, 29):
        m *= 1.15
    if md == (2, 12):
        m *= 1.45
    if md == (2, 14):
        m *= 1.6
    if md == (3, 8):
        m *= 1.15
    if md == (5, 1):
        m *= 1.9
    if (5, 2) <= md <= (5, 5):
        m *= 1.45
    if md == (5, 31) or md in ((6, 1), (6, 2)):
        m *= 1.4
    if md == (8, 18):
        m *= 2.2
    if md == (8, 29):
        m *= 1.7
    if md == (9, 10):
        m *= 1.15
    if md == (10, 1):
        m *= 2.2
    if (10, 2) <= md <= (10, 7):
        m *= 1.7
    if md == (11, 11):
        m *= 1.45
    if md == (12, 21):
        m *= 1.25
    if md == (12, 24):
        m *= 1.4
    if md == (12, 25):
        m *= 1.5
    if md == (12, 29):
        m *= 1.5
    if md == (12, 30):
        m *= 1.8
    return m


def _is_festival_period(day: date) -> bool:
    md = _md(day)
    return (
        (1, 20) <= md <= (2, 16)
        or (5, 18) <= md <= (5, 22)
        or (8, 15) <= md <= (8, 31)
        or (9, 25) <= md <= (10, 10)
        or (12, 20) <= md <= (12, 31)
    )


def _day_weight(day: date) -> float:
    base = 1.0 if day.weekday() < 5 else 0.78
    return base * _holiday_multiplier(day)


def _allocate(weights: list[float], total: int) -> list[int]:
    """Allocate integer counts summing to total, min 1 per day when possible."""
    n = len(weights)
    if n == 0 or total <= 0:
        return [0] * n
    if total < n:
        order = sorted(range(n), key=lambda index: weights[index], reverse=True)
        counts = [0] * n
        for index in order[:total]:
            counts[index] = 1
        return counts
    weight_sum = sum(weights) or 1.0
    raw = [total * weight / weight_sum for weight in weights]
    counts = [max(1, int(value)) for value in raw]
    while sum(counts) > total:
        largest = max(range(n), key=lambda index: counts[index])
        counts[largest] -= 1
    order = sorted(range(n), key=lambda index: raw[index] - int(raw[index]), reverse=True)
    cursor = 0
    while sum(counts) < total:
        counts[order[cursor % n]] += 1
        cursor += 1
    return counts


def _build_schedule(rng: random.Random, dates: list[date], scale: float) -> dict[date, int]:
    factor = scale * len(dates) / 365.0
    active = [day for day in dates if _md(day) not in _OFF_DAYS]
    specials: dict[date, int] = {}
    for day in active:
        if _md(day) == (12, 31):
            specials[day] = max(1, round(430 * factor))
        elif _md(day) == (5, 20):
            specials[day] = max(1, round(280 * factor))
    total = max(1, round(DEFAULT_TARGET_NON_SYSTEM * factor))
    if total < sum(specials.values()) + 1:
        total = sum(specials.values()) + 1
    non_special = [day for day in active if day not in specials]
    remaining = total - sum(specials.values())
    weights = [_day_weight(day) * rng.uniform(0.86, 1.14) for day in non_special]
    counts = _allocate(weights, remaining)
    schedule = {day: count for day, count in zip(non_special, counts) if count > 0}
    schedule.update(specials)
    return schedule


def _conversation_weights_for_day(day: date, convs: list[_Conv]) -> list[float]:
    index = {conv.name: i for i, conv in enumerate(convs)}
    weights = [conv.target / DEFAULT_TARGET_NON_SYSTEM for conv in convs]
    md = _md(day)
    holiday = _holiday_multiplier(day) > 1.05
    if holiday:
        for i, conv in enumerate(convs):
            if conv.kind == "group":
                weights[i] *= 1.6
        weights[index["家人闲话群"]] *= 2.0
        weights[index["林夏"]] *= 1.1
    elif day.weekday() >= 5:
        weights[index["周末羽毛球"]] *= 1.9
        weights[index["城市漫游者"]] *= 1.35
        weights[index["大学室友群"]] *= 1.15
        weights[index["项目冲刺小分队"]] *= 0.55
    else:
        weights[index["项目冲刺小分队"]] *= 1.45
    if md == (5, 20):
        weights[index["林夏"]] *= 2.3
        weights[index["陈知远"]] *= 1.3
    if md == (8, 18):
        weights[index["林夏"]] *= 2.2
    if md == (12, 31):
        weights[index["大学室友群"]] *= 3.2
        weights[index["高中同学会"]] *= 1.6
        weights[index["家人闲话群"]] *= 1.4
        weights[index["林夏"]] *= 1.05
        weights[index["项目冲刺小分队"]] *= 0.7
    if md in ((12, 29), (12, 30)):
        for i, conv in enumerate(convs):
            if conv.kind == "group":
                weights[i] *= 1.3
    return weights


def _hour_weights_for_day(day: date) -> list[float]:
    weights = list(_HOUR_WEIGHTS)
    if day.weekday() >= 5:
        weights[0] *= 1.25
        weights[1] *= 1.25
        weights[2] *= 1.15
        weights[7] *= 0.75
        weights[8] *= 0.75
        weights[9] *= 0.85
    return weights


# ---------------------------------------------------------------------------
# Text and payload builders
# ---------------------------------------------------------------------------


def _category_weights(conv: _Conv, day: date) -> dict[str, float]:
    base = _CATEGORY_WEIGHTS_BY_CONV.get(conv.name, _CATEGORY_DEFAULT)
    weights = dict(base)
    if _is_festival_period(day):
        weights["festival"] = weights.get("festival", 0.0) + 0.12
    return weights


def _make_text(rng: random.Random, conv: _Conv, day: date) -> str:
    if conv.kind == "official":
        return rng.choice(_OFFICIAL_TEXTS.get(conv.name) or ("今天也要开心。",))
    curated = _CURATED_BY_CONV.get(conv.name, ())
    if rng.random() < 0.18 and (curated or _CURATED_COMMON):
        if curated and rng.random() < 0.6:
            text = rng.choice(curated)
        else:
            text = rng.choice(_CURATED_COMMON)
        if "[" not in text and rng.random() < 0.25:
            text += _weighted_pick(rng, list(_EMOJI_WEIGHTS), list(_EMOJI_WEIGHTS.values()))
        return text
    weights = _category_weights(conv, day)
    category = _weighted_pick(rng, list(weights), list(weights.values()))
    template = rng.choice(_TEMPLATES[category])
    bank = _WORD_CATEGORIES[category]
    words = list(bank)
    word_weights = list(bank.values())
    text = template.format(
        a=_weighted_pick(rng, words, word_weights),
        b=_weighted_pick(rng, words, word_weights),
        c=_weighted_pick(rng, words, word_weights),
    )
    if rng.random() < 0.32:
        text += _weighted_pick(rng, list(_EMOJI_WEIGHTS), list(_EMOJI_WEIGHTS.values()))
    return text


def _random_hex(rng: random.Random, length: int = 32) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(length))


def _non_text_body(rng: random.Random, kind: str) -> str:
    if kind == "image":
        return '<msg><img md5="' + _random_hex(rng) + '" /></msg>'
    if kind == "voice":
        return '<msg><voicemsg voicelength="' + str(rng.randint(2, 45)) + '" /></msg>'
    if kind == "video":
        return '<msg><videomsg md5="' + _random_hex(rng) + '" /></msg>'
    if kind == "sticker":
        desc = _weighted_pick(rng, list(_STICKER_WEIGHTS), list(_STICKER_WEIGHTS.values()))
        return '<msg><emoji md5="' + _random_hex(rng) + '" desc="' + desc + '" /></msg>'
    if kind == "location":
        place = rng.choice(_LOCATIONS)
        return '<msg><location poiname="' + place + '" label="' + place + '" /></msg>'
    if kind == "call":
        return '<msg><voip voipType="' + rng.choice(["1", "2"]) + '" /></msg>'
    if kind == "card":
        return '<msg><card nickname="' + rng.choice(_CARD_NAMES) + '" /></msg>'
    if kind == "link":
        return (
            "<msg><appmsg><title>" + rng.choice(_LINK_TITLES) + "</title><type>5</type>"
            "<url>https://example.com/article/" + str(rng.randint(100, 999)) + "</url></appmsg></msg>"
        )
    if kind == "transfer":
        return (
            "<msg><appmsg><title>" + rng.choice(_TRANSFER_AMOUNTS) + "</title>"
            "<type>2000</type><des>转账给你</des></appmsg></msg>"
        )
    if kind == "redpacket":
        return (
            "<msg><appmsg><title>" + rng.choice(_REDPACKET_TITLES) + "</title>"
            "<type>2001</type></appmsg></msg>"
        )
    if kind == "quote":
        title = rng.choice(_QUOTE_TITLES)
        return (
            "<msg><appmsg><title>" + title + "</title><type>57</type>"
            "<refermsg><content>" + title + "</content></refermsg></appmsg></msg>"
        )
    if kind == "file":
        return (
            "<msg><appmsg><title>" + rng.choice(_FILE_NAMES) + "</title>"
            "<type>6</type></appmsg></msg>"
        )
    if kind == "applet":
        return (
            "<msg><appmsg><title>" + rng.choice(_APPLET_NAMES) + "</title>"
            "<type>33</type></appmsg></msg>"
        )
    if kind == "other":
        return rng.choice(_OTHER_TEXTS)
    return ""


def _legacy_type_for(rng: random.Random, kind: str) -> int:
    if kind == "video" and rng.random() < 0.15:
        return 62
    return _TYPE_BY_KIND.get(kind, 9999)


def _pick_kind(rng: random.Random, conv: _Conv) -> str:
    weights = _KIND_WEIGHTS[conv.kind]
    return _weighted_pick(rng, list(weights), list(weights.values()))


# ---------------------------------------------------------------------------
# Message generation
# ---------------------------------------------------------------------------


def _epoch(day: date, hour: int, minute: int, second: int) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=TZ).timestamp())


def _generate_messages(
    rng: random.Random,
    convs: list[_Conv],
    dates: list[date],
    scale: float,
) -> tuple[dict[str, list[tuple[int, int, str, int]]], list[_Rec], list[str], float]:
    factor = scale * len(dates) / 365.0
    schedule = _build_schedule(rng, dates, scale)
    name_to_wxid = {name: wxid for wxid, name, _kind in _build_conversations()[1]}
    rows_by_table: dict[str, list[tuple[int, int, str, int]]] = {conv.table: [] for conv in convs}
    records: list[_Rec] = []
    text_corpus: list[str] = []

    for day in sorted(schedule):
        count = schedule[day]
        if count <= 0:
            continue
        conv_weights = _conversation_weights_for_day(day, convs)
        chosen = rng.choices(range(len(convs)), weights=conv_weights, k=count)
        hours = rng.choices(range(24), weights=_hour_weights_for_day(day), k=count)
        for conv_index, hour in zip(chosen, hours):
            conv = convs[conv_index]
            ts = _epoch(day, hour, rng.randrange(60), rng.randrange(60))
            if conv.kind == "group":
                speaker = _weighted_pick(
                    rng, [name for name, _weight in conv.speakers], [weight for _name, weight in conv.speakers]
                )
                is_self = speaker == "我"
            elif conv.kind == "official":
                speaker = conv.name
                is_self = False
            else:
                is_self = rng.random() < 0.5
                speaker = "我" if is_self else conv.name

            kind = _pick_kind(rng, conv)
            if kind == "text":
                body = _make_text(rng, conv, day)
                text_corpus.append(body)
            else:
                body = _non_text_body(rng, kind)

            if conv.kind == "group" and not is_self:
                wxid = name_to_wxid.get(speaker, "")
                if kind == "text":
                    db_message = wxid + ":\n" + body
                elif body.startswith("<msg>"):
                    quote = '"' if rng.random() < 0.7 else "'"
                    db_message = body.replace("<msg>", "<msg fromusername=" + quote + wxid + quote, 1)
                else:
                    db_message = wxid + ":\n" + body
            else:
                db_message = body

            type_number = _legacy_type_for(rng, kind)
            des = 0 if is_self else 1
            rows_by_table[conv.table].append((type_number, ts, db_message, des))
            records.append(
                _Rec(ts=ts, conv=conv.name, conv_kind=conv.kind, kind=kind, is_self=is_self, sender=speaker)
            )

    _add_system_events(rng, convs, records, rows_by_table, factor)
    return rows_by_table, records, text_corpus, factor


def _add_system_events(
    rng: random.Random,
    convs: list[_Conv],
    records: list[_Rec],
    rows_by_table: dict[str, list[tuple[int, int, str, int]]],
    factor: float,
) -> None:
    total = int(round(DEFAULT_SYSTEM_MESSAGES * factor))
    if total <= 0:
        return
    by_name = {conv.name: conv for conv in convs}
    human = [rec for rec in records if rec.conv_kind != "official"]
    groups = [conv for conv in convs if conv.kind == "group"]
    group_records = [rec for rec in records if rec.conv_kind == "group"]
    if not human or not groups or not group_records:
        return
    n_recall = int(round(total * 0.55))
    n_join = int(round(total * 0.20))
    n_pat = int(round(total * 0.15))
    n_other = total - n_recall - n_join - n_pat

    def add(conv: _Conv, ts: int, type_number: int, text: str, des: int = 1) -> None:
        rows_by_table[conv.table].append((type_number, ts, text, des))
        records.append(
            _Rec(ts=ts, conv=conv.name, conv_kind=conv.kind, kind="system", is_self=None, sender="系统")
        )

    for _ in range(n_recall):
        rec = rng.choice(human)
        conv = by_name[rec.conv]
        if conv.kind == "group":
            others = [(name, weight) for name, weight in conv.speakers if name != "我"]
            who = _weighted_pick(rng, [n for n, _w in others], [w for _n, w in others])
        else:
            who = conv.name
        if rng.random() < 0.18:
            text = "你撤回了一条消息"
            des = 0
        else:
            text = who + "撤回了一条消息"
            des = 1
        add(conv, rec.ts, 10002, text, des)

    for _ in range(n_join):
        conv = rng.choice(groups)
        group_ts = [rec.ts for rec in group_records if rec.conv == conv.name]
        ts = rng.choice(group_ts) if group_ts else group_records[0].ts
        members = [name for name, _weight in conv.speakers if name != "我"]
        if len(members) >= 2:
            first, second = rng.sample(members, 2)
            text = first + "邀请" + second + "加入了群聊"
        else:
            text = "群聊成员有更新"
        add(conv, ts, 10000, text)

    for _ in range(n_pat):
        rec = rng.choice(human)
        conv = by_name[rec.conv]
        who = rec.sender if rec.sender != "我" else conv.name
        if rng.random() < 0.5:
            text = who + " 拍了拍 我"
        else:
            text = "我 拍了拍 " + who
        add(conv, rec.ts, 1000, text)

    for _ in range(n_other):
        rec = rng.choice(human)
        conv = by_name[rec.conv]
        if conv.kind == "group":
            text = "群公告：周末活动报名开始啦"
        else:
            text = "你已添加了" + conv.name + "，现在可以开始聊天了。"
        add(conv, rec.ts, 10000, text)


# ---------------------------------------------------------------------------
# SQLite writing
# ---------------------------------------------------------------------------


def _write_databases(
    out: Path,
    convs: list[_Conv],
    contacts: list[tuple[str, str, str]],
    rows_by_table: dict[str, list[tuple[int, int, str, int]]],
) -> tuple[Path, Path]:
    mm_path = out / "MM.sqlite"
    contact_path = out / "WCDB_Contact.sqlite"
    tmp_mm = out / "_MM.sqlite.tmp"
    tmp_contact = out / "_WCDB_Contact.sqlite.tmp"
    for path in (tmp_mm, tmp_contact):
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    connection = sqlite3.connect(tmp_mm)
    try:
        connection.execute("PRAGMA journal_mode = OFF")
        connection.execute("PRAGMA synchronous = OFF")
        for conv in convs:
            connection.execute(
                'CREATE TABLE "' + conv.table + '" ('
                "id INTEGER PRIMARY KEY AUTOINCREMENT, Type INTEGER, CreateTime INTEGER, "
                "Message TEXT, Des INTEGER)"
            )
            rows = sorted(rows_by_table.get(conv.table, []), key=lambda row: row[1])
            connection.executemany(
                'INSERT INTO "' + conv.table + '" (Type, CreateTime, Message, Des) VALUES (?, ?, ?, ?)',
                rows,
            )
        connection.commit()
    finally:
        connection.close()

    connection = sqlite3.connect(tmp_contact)
    try:
        connection.execute(
            "CREATE TABLE Friend (userName TEXT PRIMARY KEY, type INTEGER, dbContactRemark BLOB, "
            "dbContactProfile BLOB, dbContactChatRoom TEXT, dbContactNickname TEXT)"
        )
        contact_rows = []
        for wxid, name, kind in contacts:
            blob = _remark_blob(name)
            type_number = {"friend": 1, "group": 2, "official": 3}.get(kind, 1)
            contact_rows.append((wxid, type_number, blob, b"", "", name))
        connection.executemany(
            "INSERT INTO Friend (userName, type, dbContactRemark, dbContactProfile, dbContactChatRoom, "
            "dbContactNickname) VALUES (?, ?, ?, ?, ?, ?)",
            contact_rows,
        )
        connection.commit()
    finally:
        connection.close()

    tmp_mm.replace(mm_path)
    tmp_contact.replace(contact_path)
    return mm_path, contact_path


# ---------------------------------------------------------------------------
# Summary used for the console report (and for quick assertions in tests).
# ---------------------------------------------------------------------------


def _longest_streak(days: list[date]) -> tuple[date, date, int]:
    best_start = best_end = run_start = run_end = days[0]
    best_len = run_len = 1
    for current in days[1:]:
        if current == run_end + timedelta(days=1):
            run_end = current
            run_len += 1
        else:
            run_start = run_end = current
            run_len = 1
        if run_len > best_len:
            best_start, best_end, best_len = run_start, run_end, run_len
    return best_start, best_end, best_len


def _compute_stats(records: list[_Rec], convs: list[_Conv]) -> dict:
    non_system = [rec for rec in records if rec.kind != "system"]
    total = len(non_system)
    system_count = len(records) - total
    day_counts = Counter(datetime.fromtimestamp(rec.ts, TZ).date() for rec in non_system)
    days_sorted = sorted(day_counts)
    streak_start, streak_end, streak_len = _longest_streak(days_sorted)
    peak_day = max(days_sorted, key=lambda day: day_counts[day])
    hour_counts = Counter(datetime.fromtimestamp(rec.ts, TZ).hour for rec in non_system)
    busiest_hour = max(range(24), key=lambda hour: hour_counts.get(hour, 0))
    late_night = sum(hour_counts.get(hour, 0) for hour in range(6))
    golden = hour_counts.get(22, 0) + hour_counts.get(23, 0)
    friend_counts = Counter(rec.conv for rec in non_system if rec.conv_kind == "friend")
    group_counts = Counter(rec.conv for rec in non_system if rec.conv_kind == "group")
    official_counts = Counter(rec.conv for rec in non_system if rec.conv_kind == "official")
    top_contact = friend_counts.most_common(1)[0] if friend_counts else ("", 0)
    top_group = group_counts.most_common(1)[0] if group_counts else ("", 0)
    top_speaker = ("", 0)
    if top_group[0]:
        speaker_counts = Counter(rec.sender for rec in non_system if rec.conv == top_group[0])
        top_speaker = speaker_counts.most_common(1)[0]
    return {
        "total": total,
        "system": system_count,
        "all": len(records),
        "start": days_sorted[0].isoformat(),
        "end": days_sorted[-1].isoformat(),
        "active_days": len(day_counts),
        "streak_start": streak_start.isoformat(),
        "streak_end": streak_end.isoformat(),
        "streak_len": streak_len,
        "peak_day": peak_day.isoformat(),
        "peak_count": day_counts[peak_day],
        "busiest_hour": busiest_hour,
        "golden": golden,
        "late_night": late_night,
        "friends": len(friend_counts),
        "groups": len(group_counts),
        "official": len(official_counts),
        "top_contact": top_contact,
        "top_group": top_group,
        "top_speaker": top_speaker,
        "kinds": Counter(rec.kind for rec in non_system),
    }


def _print_stats(
    stats: dict,
    out: Path,
    text_corpus: list[str],
    elapsed: float,
    seed: int,
) -> None:
    total = stats["total"]
    print(f"已生成合成演示数据：{out}（seed={seed}）")
    print(f"  消息：{stats['all']:,} 条（非系统 {total:,} · 系统 {stats['system']:,}）")
    print(
        f"  时间：{stats['start']} → {stats['end']} · 活跃 {stats['active_days']} 天"
        f" · 最长连续 {stats['streak_len']} 天（{stats['streak_start']} → {stats['streak_end']}）"
    )
    print(
        f"  会话：{stats['friends'] + stats['groups'] + stats['official']} 个"
        f"（好友 {stats['friends']} · 群聊 {stats['groups']} · 公众号 {stats['official']}）"
    )
    print(
        f"  峰值日：{stats['peak_day']}（{stats['peak_count']:,} 条）"
        f" · 最忙小时：{stats['busiest_hour']:02d}:00"
        f" · 22–23 点占 {stats['golden'] / total:.1%}"
    )
    print(f"  深夜（0–5 点）：{stats['late_night']:,} 条 · 最常聊天：{stats['top_contact'][0]}（{stats['top_contact'][1]:,} 条）")
    print(
        f"  最活跃群聊：{stats['top_group'][0]}（{stats['top_group'][1]:,} 条）"
        f" · 群内发言人第一：{stats['top_speaker'][0]}（{stats['top_speaker'][1]:,} 条）"
    )
    kinds = stats["kinds"]
    print("  消息类型：" + " · ".join(f"{kind} {count}" for kind, count in kinds.most_common()))
    try:
        from .text import count_words

        word_result = count_words(text_corpus, max_words=8)
        if word_result.top_words:
            print("  高频词 Top 8：" + "、".join(f"{word} {count}" for word, count in word_result.top_words))
    except Exception:  # noqa: BLE001 - console summary is best-effort only
        pass
    emoji_counter: Counter[str] = Counter()
    for text in text_corpus:
        emoji_counter.update(_EMOJI_RE.findall(text))
    if emoji_counter:
        print("  表情 Top 5：" + "、".join(f"{name} ×{count}" for name, count in emoji_counter.most_common(5)))
    print(f"  文件：{out / 'MM.sqlite'} · {out / 'WCDB_Contact.sqlite'}")
    print(f"  耗时：{elapsed:.2f} 秒 · 全部内容为虚构合成数据，仅用于演示。")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def generate_demo(
    out_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    scale: float = 1.0,
    days: int | None = None,
    quiet: bool = False,
) -> Path:
    """Generate a deterministic synthetic legacy iOS backup inside out_dir.

    Parameters: seed (same seed -> identical data), scale (message budget
    multiplier; 1.0 is ~26,000 non-system messages), days (optional: only the
    first N days of 2025) and quiet (suppress the console summary).  Returns
    the output directory Path.
    """
    started = time.perf_counter()
    if scale <= 0:
        raise ValueError("scale 必须大于 0。")
    if days is not None and int(days) <= 0:
        raise ValueError("days 必须大于 0。")
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    all_dates = [date(YEAR, 1, 1) + timedelta(days=offset) for offset in range(365)]
    if days is not None:
        all_dates = all_dates[: min(365, int(days))]
    convs, contacts = _build_conversations()
    rows_by_table, records, text_corpus, _factor = _generate_messages(rng, convs, all_dates, scale)
    _write_databases(out, convs, contacts, rows_by_table)
    stats = _compute_stats(records, convs)
    elapsed = time.perf_counter() - started
    if not quiet:
        _print_stats(stats, out.resolve(), text_corpus, elapsed, seed)
    return out.resolve()
