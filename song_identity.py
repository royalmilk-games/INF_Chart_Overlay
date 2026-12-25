"""Conservative fallback identity for SP titles."""
import re
import unicodedata
from functools import lru_cache

OLD = str.maketrans("氣驅劍國戀櫻龍眞鐵廣學樂藥萬圓關黑點靈靜殘滿燒獨獸發禮經繪繼續聲聽舊藝覺變轉邊澤濱",
                    "気駆剣国恋桜竜真鉄広学楽薬万円関黒点霊静残満焼独獣発礼経絵継続声聴旧芸覚変転辺沢浜")

VARIANTS = str.maketrans(
    "“”‘’〜舊體國學樂龍櫻變氣戀會當與眞髙﨑雙禮劍亂黑臺廣實戰靑萬壹貳參圓圖聲點寶應燈螢靈壓邊澤鐵獨覺歸戲氣處",
    "\"\"''~旧体国学楽竜桜変気恋会当与真高崎双礼剣乱黒台広実戦青万壱弐参円図声点宝応灯蛍霊圧辺沢鉄独覚帰戯気処",
)


OLD.update(VARIANTS)

_SUFFIX = re.compile(r"\s*(?:†|\[\s*LEGGENDARIA\s*\])\s*$", re.I)


def base_title(title):
    return _SUFFIX.sub("", title.strip()).rstrip()


@lru_cache(maxsize=16384)
def loose(title):
    text = base_title(unicodedata.normalize("NFKC", title)).translate(OLD).casefold()
    return "".join(c for c in text if c.isalnum())


def candidates(title, names, leg=False):
    target = loose(title)
    if len(target) < 6:
        return []
    return [n for n in names if (leg or base_title(n) == n.strip()) and loose(n) == target]


def unique(title, names, leg=False):
    hits = candidates(title, names, leg)
    return hits[0] if len(hits) == 1 else None
