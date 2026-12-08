"""Kural tabanlı Tehdit Değerlendirme ve Silah Atama (TEWA) — DEMO.

Bu modül yalnızca ÖNERİ üretir; angajman kararı operatördedir (human-in-the-loop).
Gerçek sistemlerde TEWA; doktrin, angajman kuralları (ROE), silah performans
zarfları, Pk modelleri ve emniyet kilitleri içerir ve MIL-STD-882E kapsamında
emniyet-kritik yazılım olarak ele alınır. Buradaki ağırlıklar keyfidir.
"""
import math
from dataclasses import dataclass

# Silah kanalları: (ad, min menzil m, maks menzil m, hedef alanları, eşzamanlı kanal)
WEAPONS = [
    ("SAM", 2_000, 15_000, {"AIR"}, 2),
    ("GUN76", 500, 12_000, {"SURFACE", "AIR"}, 1),
    ("CIWS", 300, 2_000, {"AIR", "SURFACE"}, 1),
]
AIR_SPEED_KN = 60.0


@dataclass
class TrackKin:
    key: str
    x: float
    y: float
    vx: float
    vy: float
    domain: str
    has_ais: bool


@dataclass
class Assessment:
    cpa_m: float
    tcpa_s: float
    score: float
    level: str
    identity: str
    weapon: str = ""


def cpa_tcpa(x, y, vx, vy) -> tuple[float, float]:
    """Kendi gemi orijinde ve sabit kabul edilir."""
    v2 = vx * vx + vy * vy
    if v2 < 1e-6:
        return math.hypot(x, y), float("inf")
    tcpa = -(x * vx + y * vy) / v2
    if tcpa < 0:
        return math.hypot(x, y), tcpa
    return math.hypot(x + vx * tcpa, y + vy * tcpa), tcpa


def assess(t: TrackKin) -> Assessment:
    cpa, tcpa = cpa_tcpa(t.x, t.y, t.vx, t.vy)
    speed = math.hypot(t.vx, t.vy)
    score = 0.0
    if 0 <= tcpa < 900:  # yaklaşıyor ve 15 dk içinde
        w_cpa = max(0.0, 1.0 - cpa / 2_000.0)
        w_time = max(0.0, 1.0 - tcpa / 300.0)
        w_speed = min(1.0, speed / 250.0)
        score = 0.45 * w_cpa + 0.35 * w_time + 0.20 * w_speed
        if t.has_ais:
            score *= 0.4  # kendini tanıtan ticari trafik
        if w_cpa == 0:
            score *= 0.3  # yakın geçiş yok
    level = "HIGH" if score >= 0.7 else "MEDIUM" if score >= 0.4 else "LOW" if score >= 0.15 else "NONE"
    if t.has_ais:
        identity = "NEUTRAL"
    elif level == "HIGH" and t.domain == "AIR" and speed > 150:
        identity = "HOSTILE"  # demo varsayımı: IFF yanıtsız, yüksek hızlı, kendi gemiye yönelen
    elif level in ("HIGH", "MEDIUM"):
        identity = "SUSPECT"
    else:
        identity = "UNKNOWN"
    return Assessment(cpa, tcpa, score, level, identity)


def assign_weapons(items: list[tuple[TrackKin, Assessment]]) -> None:
    """Açgözlü atama: en yüksek tehditten başla, menzil/alan uyan ve kanalı boş ilk silah."""
    free = {w[0]: w[4] for w in WEAPONS}
    for t, a in sorted(items, key=lambda ta: -ta[1].score):
        if a.level not in ("HIGH", "MEDIUM") or a.identity == "NEUTRAL":
            continue
        rng = math.hypot(t.x, t.y)
        for name, rmin, rmax, domains, _ in WEAPONS:
            if free[name] > 0 and t.domain in domains and rmin <= rng <= rmax:
                a.weapon = name
                free[name] -= 1
                break
