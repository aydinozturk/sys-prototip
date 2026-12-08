"""Yerel ENU (doğu/kuzey, metre) <-> enlem/boylam dönüşümü.

Prototip için düz-dünya yaklaşımı (40 km yarıçapta hata < ~10 m). Gerçek sistemde
WGS-84 / geodezik dönüşüm (ör. pyproj, GeographicLib) kullanılmalı.
"""
import math

# Kendi gemi referans noktası: Marmara Denizi (genel, temsili bir konum)
ORIGIN_LAT = 40.70
ORIGIN_LON = 28.30

M_PER_DEG_LAT = 111_320.0
KN = 0.514444  # 1 knot = 0.514444 m/s
NM = 1852.0


def enu_to_latlon(x_east: float, y_north: float) -> tuple[float, float]:
    lat = ORIGIN_LAT + y_north / M_PER_DEG_LAT
    lon = ORIGIN_LON + x_east / (M_PER_DEG_LAT * math.cos(math.radians(ORIGIN_LAT)))
    return lat, lon


def latlon_to_enu(lat: float, lon: float) -> tuple[float, float]:
    y = (lat - ORIGIN_LAT) * M_PER_DEG_LAT
    x = (lon - ORIGIN_LON) * M_PER_DEG_LAT * math.cos(math.radians(ORIGIN_LAT))
    return x, y


def course_speed(vx: float, vy: float) -> tuple[float, float]:
    """(rota derece [kuzeyden saat yönü], hız knot)"""
    course = (math.degrees(math.atan2(vx, vy)) + 360.0) % 360.0
    return course, math.hypot(vx, vy) / KN


def velocity(course_deg: float, speed_kn: float) -> tuple[float, float]:
    v = speed_kn * KN
    c = math.radians(course_deg)
    return v * math.sin(c), v * math.cos(c)
