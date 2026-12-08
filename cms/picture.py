"""Taktik resim üretimi: izleyici + AIS kimlik korelasyonu + TEWA → SystemTrack listesi.

Taşıma katmanından (DDS) bağımsızdır; hem services/tracker_service.py hem de
statik tekrar oynatma kaydı (tools/record_replay.py) aynı kodu kullanır.
"""
from __future__ import annotations

import math

import numpy as np

from . import geo, model, tewa
from .tracking import TrackerCore

AIS_GATE_M, AIS_SPEED_GATE_KN, AIS_KEEP_M = 600.0, 6.0, 1500.0
AIS_MAX_AGE_S = 60.0
MOTION_NAMES = ["DÜZ", "SOLA DÖNÜŞ", "SAĞA DÖNÜŞ", "MANEVRA"]


class PictureBuilder:
    def __init__(self, filter_kind: str = "imm", **over):
        self.kind = filter_kind
        self.core = TrackerCore(filter_kind, **over)
        self.ais: dict[int, model.AisReport] = {}
        self.track_mmsi: dict[str, int] = {}

    def add_ais(self, r: model.AisReport):
        self.ais[r.mmsi] = r

    def correlate_ais(self, kin: dict[str, tewa.TrackKin], t_now: float):
        """Açgözlü, yapışkan (sticky) AIS–iz eşleştirmesi; yalnız su üstü izler."""
        cands = []
        for mmsi, r in self.ais.items():
            age = t_now - r.t_rx
            if age > AIS_MAX_AGE_S:
                continue
            ax, ay = geo.latlon_to_enu(r.lat, r.lon)
            avx, avy = geo.velocity(r.cog_deg, r.sog_kn)
            ax, ay = ax + avx * age, ay + avy * age
            for tid, k in kin.items():
                if k.domain != "SURFACE":
                    continue
                d = math.hypot(k.x - ax, k.y - ay)
                dv = math.hypot(k.vx - avx, k.vy - avy) / geo.KN
                keep = self.track_mmsi.get(tid) == mmsi
                if (d < AIS_GATE_M and dv < AIS_SPEED_GATE_KN) or (keep and d < AIS_KEEP_M):
                    cands.append((d - (1000 if keep else 0), tid, mmsi))
        used_t, used_m, new = set(), set(), {}
        for _, tid, mmsi in sorted(cands):
            if tid not in used_t and mmsi not in used_m:
                new[tid] = mmsi
                used_t.add(tid)
                used_m.add(mmsi)
        self.track_mmsi = new

    def build(self, polar: list[tuple[float, float]], t_meas: float) -> list[model.SystemTrack]:
        tracks = self.core.process(polar, t_meas)
        kin, extra = {}, {}
        for tr in tracks:
            x, vx, y, vy, sig, mu = TrackerCore.kinematics(tr)
            speed_kn = math.hypot(vx, vy) / geo.KN
            tid = self.core.short_id(tr)
            kin[tid] = tewa.TrackKin(tid, x, y, vx, vy, "AIR" if speed_kn > tewa.AIR_SPEED_KN else "SURFACE", False)
            if mu is not None:
                j = int(np.argmax(mu))
                motion, mprob = MOTION_NAMES[j], float(mu[j])
            else:
                motion, mprob = "CV", 1.0
            extra[tid] = (sig, motion, mprob, sum(1 for s_ in tr.states if hasattr(s_, "hypothesis")))
        self.correlate_ais(kin, t_meas)
        assessed = []
        for tid, k in kin.items():
            k.has_ais = tid in self.track_mmsi
            assessed.append((k, tewa.assess(k)))
        tewa.assign_weapons(assessed)

        out = []
        for k, a in assessed:
            sig, motion, mprob, nupd = extra[k.key]
            lat, lon = geo.enu_to_latlon(k.x, k.y)
            course, speed = geo.course_speed(k.vx, k.vy)
            out.append(model.SystemTrack(
                track_id=k.key, lat=lat, lon=lon, x_m=k.x, y_m=k.y, course_deg=course, speed_kn=speed,
                pos_sigma_m=sig, domain=k.domain,
                identity=a.identity, mmsi=self.track_mmsi.get(k.key, 0),
                cpa_m=a.cpa_m, tcpa_s=a.tcpa_s if math.isfinite(a.tcpa_s) else -1.0,
                threat_score=a.score, threat_level=a.level, weapon_recommendation=a.weapon,
                n_updates=nupd, motion_model=motion, motion_prob=mprob))
        return out
