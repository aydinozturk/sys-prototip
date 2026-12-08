"""Asgari ASTERIX CAT048 (Monoradar Target Reports) kodlayıcı/çözücü.

Desteklenen veri öğeleri (UAP FRN 1-4):
  I048/010  Data Source Identifier (SAC/SIC)          2 bayt
  I048/140  Time of Day (LSB 1/128 s)                 3 bayt
  I048/020  Target Report Descriptor (1 oktet, FX=0)  1 bayt
  I048/040  Measured Position in Polar Coordinates    4 bayt
            RHO LSB 1/256 NM, THETA LSB 360/2^16 derece

Gerçek radarlar ayrıca I048/070, 090, 130, 220, 161 vb. gönderir; üretim
kullanımında olgun bir çözücü (ör. CroatiaControlLtd/asterix, jASTERIX)
tercih edilmeli. Bu modül, ağ geçidi deseninin gösterimi içindir.
"""
import struct
from dataclasses import dataclass

CAT = 48
NM = 1852.0
FSPEC = 0xF0  # FRN1..FRN4 dolu, FX=0
TYP_SINGLE_PSR = 0x20
SIM_BIT = 0x10  # I048/020 SIM: simüle edilmiş hedef raporu


@dataclass
class Cat048Plot:
    sac: int
    sic: int
    tod_s: float       # gün içi saniye (UTC)
    range_m: float
    azimuth_deg: float
    simulated: bool = True


def encode_block(plots: list[Cat048Plot]) -> bytes:
    recs = bytearray()
    for p in plots:
        tod = int(round(p.tod_s * 128)) % (86400 * 128)
        rho = min(int(round(p.range_m / NM * 256)), 0xFFFF)
        theta = int(round((p.azimuth_deg % 360.0) / 360.0 * 65536)) % 65536
        i020 = TYP_SINGLE_PSR | (SIM_BIT if p.simulated else 0)
        recs += bytes([FSPEC, p.sac, p.sic]) + tod.to_bytes(3, "big") + bytes([i020])
        recs += struct.pack(">HH", rho, theta)
    return bytes([CAT]) + struct.pack(">H", 3 + len(recs)) + bytes(recs)


def decode_block(data: bytes) -> list[Cat048Plot]:
    if len(data) < 3 or data[0] != CAT:
        raise ValueError("CAT048 veri bloğu değil")
    (length,) = struct.unpack(">H", data[1:3])
    if length != len(data):
        raise ValueError(f"uzunluk uyumsuz: başlık {length}, gelen {len(data)}")
    out, i = [], 3
    while i < length:
        fspec = data[i]
        i += 1
        if fspec & 0x01:
            raise ValueError("FSPEC uzantısı (FX) bu asgari çözücüde desteklenmiyor")
        sac = sic = 0
        tod = 0.0
        rng = az = float("nan")
        sim = False
        if fspec & 0x80:  # I010
            sac, sic = data[i], data[i + 1]
            i += 2
        if fspec & 0x40:  # I140
            tod = int.from_bytes(data[i:i + 3], "big") / 128.0
            i += 3
        if fspec & 0x20:  # I020 (uzantısız varsayımı)
            b = data[i]
            sim = bool(b & SIM_BIT)
            i += 1
            while b & 0x01:  # FX uzantı oktetlerini atla
                b = data[i]
                i += 1
        if fspec & 0x10:  # I040
            rho, theta = struct.unpack(">HH", data[i:i + 4])
            rng = rho / 256.0 * NM
            az = theta * 360.0 / 65536.0
            i += 4
        if fspec & 0x0E:
            raise ValueError("desteklenmeyen veri öğesi (FRN5-7)")
        out.append(Cat048Plot(sac, sic, tod, rng, az, sim))
    return out
