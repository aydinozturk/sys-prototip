"""AIS mesaj tipi 1 (Position Report Class A) — NMEA 0183 !AIVDM kodlayıcı/çözücü.

ITU-R M.1371 bit düzeni (168 bit). Üretimde pyais gibi olgun bir kütüphane
veya gerçek AIS alıcısı (AIS-catcher, kıyı istasyonu) kullanılmalı.
"""
from dataclasses import dataclass

# (alan, bit uzunluğu, işaretli mi)
LAYOUT = [
    ("type", 6, False), ("repeat", 2, False), ("mmsi", 30, False),
    ("status", 4, False), ("rot", 8, True), ("sog", 10, False),
    ("accuracy", 1, False), ("lon", 28, True), ("lat", 27, True),
    ("cog", 12, False), ("heading", 9, False), ("second", 6, False),
    ("maneuver", 2, False), ("spare", 3, False), ("raim", 1, False),
    ("radio", 19, False),
]


@dataclass
class AisPosition:
    mmsi: int
    lat: float
    lon: float
    sog_kn: float
    cog_deg: float
    heading: int = 511
    second: int = 60


def _checksum(body: str) -> str:
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"{cs:02X}"


def _armor(bits: str) -> str:
    bits += "0" * (-len(bits) % 6)
    out = []
    for k in range(0, len(bits), 6):
        v = int(bits[k:k + 6], 2)
        v += 48
        if v > 87:
            v += 8
        out.append(chr(v))
    return "".join(out)


def _dearmor(payload: str) -> str:
    bits = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        bits.append(f"{v:06b}")
    return "".join(bits)


def encode(p: AisPosition, channel: str = "A") -> str:
    vals = {
        "type": 1, "repeat": 0, "mmsi": p.mmsi, "status": 0, "rot": -128,
        "sog": min(int(round(p.sog_kn * 10)), 1022), "accuracy": 1,
        "lon": int(round(p.lon * 600000)), "lat": int(round(p.lat * 600000)),
        "cog": int(round((p.cog_deg % 360) * 10)), "heading": p.heading,
        "second": p.second, "maneuver": 0, "spare": 0, "raim": 0, "radio": 0,
    }
    bits = ""
    for name, n, signed in LAYOUT:
        v = vals[name]
        if signed and v < 0:
            v += 1 << n
        bits += f"{v:0{n}b}"
    body = f"AIVDM,1,1,,{channel},{_armor(bits)},0"
    return f"!{body}*{_checksum(body)}"


def decode(sentence: str) -> AisPosition | None:
    """Tek parçalı tip 1/2/3 cümlelerini çözer; diğerleri için None döner."""
    s = sentence.strip()
    if not s.startswith("!AIVDM") or "*" not in s:
        return None
    body, cs = s[1:].split("*", 1)
    if _checksum(body) != cs[:2].upper():
        raise ValueError("NMEA sağlama toplamı hatalı")
    f = body.split(",")
    if f[1] != "1":  # çok parçalı mesajlar bu prototipte desteklenmiyor
        return None
    bits = _dearmor(f[5])
    vals, i = {}, 0
    for name, n, signed in LAYOUT:
        v = int(bits[i:i + n], 2)
        if signed and v >= 1 << (n - 1):
            v -= 1 << n
        vals[name] = v
        i += n
    if vals["type"] not in (1, 2, 3):
        return None
    return AisPosition(
        mmsi=vals["mmsi"], lat=vals["lat"] / 600000.0, lon=vals["lon"] / 600000.0,
        sog_kn=vals["sog"] / 10.0, cog_deg=vals["cog"] / 10.0,
        heading=vals["heading"], second=vals["second"],
    )
