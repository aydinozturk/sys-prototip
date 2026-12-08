"""DDS veri modeli (IDL karşılığı Python dataclass'ları).

Gerçek bir SYS'de bu model OMG IDL olarak yazılır ve tüm dillerde (C++/Java/Python)
koddan üretilir. Burada OARIS/UMAA kavramlarından esinlenen, sadeleştirilmiş bir
model kullanılıyor. Eşdeğer IDL: ../idl/cms.idl

Zaman alanları: UNIX epoch saniye (float64). Dağıtık kurulumda tüm düğümler
PTP (IEEE 1588) ile senkron olmalı; aksi halde gecikme ölçümü anlamsızdır.
"""
from dataclasses import dataclass, field

from cyclonedds.idl import IdlStruct
from cyclonedds.idl.types import sequence

# ---- Sensör katmanı ---------------------------------------------------------


@dataclass
class RadarPlot(IdlStruct, typename="cms.RadarPlot"):
    """Radar ham tespiti (ASTERIX CAT048 kaydından çözülmüş)."""
    sensor_id: str
    scan_no: int
    plots_in_scan: int
    t_meas: float          # ölçüm zamanı (radar zamanı)
    range_m: float
    azimuth_deg: float     # kuzeyden saat yönü
    t_pub: float           # ağ geçidinin yayın zamanı


@dataclass
class AisReport(IdlStruct, typename="cms.AisReport"):
    """AIS konum raporu (NMEA !AIVDM, mesaj tip 1/2/3)."""
    mmsi: int
    lat: float
    lon: float
    sog_kn: float
    cog_deg: float
    t_rx: float


# ---- Taktik resim katmanı ---------------------------------------------------


@dataclass
class SystemTrack(IdlStruct, typename="cms.SystemTrack"):
    track_id: str
    lat: float
    lon: float
    x_m: float
    y_m: float
    course_deg: float
    speed_kn: float
    pos_sigma_m: float
    domain: str            # SURFACE | AIR
    identity: str          # PENDING | NEUTRAL | UNKNOWN | SUSPECT | HOSTILE (APP-6 kimlikleri)
    mmsi: int              # 0 = AIS korelasyonu yok
    cpa_m: float
    tcpa_s: float
    threat_score: float    # 0..1
    threat_level: str      # NONE | LOW | MEDIUM | HIGH
    weapon_recommendation: str  # "" veya ör. "SAM" (yalnız ÖNERİ, operatör onayı gerekir)
    n_updates: int
    motion_model: str      # IMM'de en olası hareket modu: DÜZ | SOLA DÖNÜŞ | SAĞA DÖNÜŞ | MANEVRA (CV: "CV")
    motion_prob: float     # o modun olasılığı (μ)


@dataclass
class TrackPicture(IdlStruct, typename="cms.TrackPicture"):
    """Her taramada yayınlanan tam taktik resim anlık görüntüsü.

    Tasarım notu: Gerçek sistemlerde genellikle iz başına anahtarlı (keyed) topic
    + dispose kullanılır. Prototipte basitlik için tam anlık görüntü yayınlanıyor.
    """
    scan_no: int
    t_meas: float          # bu resmi üreten radar taramasının ölçüm zamanı
    t_out: float           # izleyici çıkış zamanı
    tracks: sequence[SystemTrack] = field(default_factory=list)


# ---- Teşhis / değerlendirme (yalnız simülasyon) -----------------------------


@dataclass
class TruthPoint(IdlStruct, typename="cms.TruthPoint"):
    truth_id: str
    kind: str
    x_m: float
    y_m: float
    detectable: bool


@dataclass
class GroundTruth(IdlStruct, typename="cms.GroundTruth"):
    """Simülatörün yer gerçeği — YALNIZCA metrik hesabı ve HMI hata ayıklama için."""
    scan_no: int
    t: float
    points: sequence[TruthPoint] = field(default_factory=list)


@dataclass
class ServiceStatus(IdlStruct, typename="cms.ServiceStatus"):
    """Servis sağlık / metrik kalp atışı."""
    service: str
    t: float
    state: str             # OK | DEGRADED | FAIL
    info: str              # kısa JSON metni (metrikler)
