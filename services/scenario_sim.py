"""Senaryo üreteci + sensör uyarıcıları (stimulator).

- Yer gerçeğini (hedef kinematiği) gerçek zamanlı yürütür.
- Radar: her taramada ASTERIX CAT048 veri bloğunu UDP ile gönderir (Pd, gürültü, kargaşa/clutter).
- AIS: AIS'li gemiler için NMEA !AIVDM cümlelerini UDP ile gönderir.
- Yer gerçeğini (yalnız metrik için) DDS GroundTruth topic'ine yayınlar.

Gerçek laboratuvarda bu rolü VR-Forces/MAK gibi bir CGF + radar/AIS uyarıcıları üstlenir.
"""
import argparse
import json
import math
import pathlib
import random
import socket
import sys
import time
from dataclasses import dataclass, field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from cms import ais, asterix, geo, model  # noqa: E402
from cms.bus import QOS_STATE, Bus  # noqa: E402

RADAR_ADDR = ("127.0.0.1", 4800)
AIS_ADDR = ("127.0.0.1", 10110)
SCAN_PERIOD = 2.0          # s (30 rpm)
SCENARIO_LEN = 600.0       # s, sonra senaryo baştan başlar
AIS_PERIOD = 10.0          # s
RADAR_MIN_RANGE = 300.0
SIGMA_R = 20.0             # m
SIGMA_AZ = 0.25            # derece
CLUTTER_PER_SCAN = 4.0     # Poisson ortalaması
CLUTTER_MAX_RANGE = 30_000.0


@dataclass
class Target:
    tid: str
    kind: str              # MERCHANT, FISHING, FAC, HELO, AIRLINER, ASM
    x: float
    y: float
    course: float
    speed_kn: float
    mmsi: int = 0          # 0 => AIS yayını yok
    t_start: float = 0.0
    max_range: float = 40_000.0
    pd: float = 0.92
    turns: list = field(default_factory=list)  # [(t, yeni_rota)]
    alive: bool = True
    ais_phase: float = 0.0

    def course_to_origin(self):
        return (math.degrees(math.atan2(-self.x, -self.y)) + 360) % 360


def build_scenario(rng=random) -> list[Target]:
    t = [
        Target("M1", "MERCHANT", -15000, 8000, 100, 12, mmsi=271000001),
        Target("M2", "MERCHANT", 12000, 15000, 200, 14, mmsi=271000002),
        Target("M3", "MERCHANT", 5000, -18000, 10, 10, mmsi=636000003),
        Target("M4", "MERCHANT", -20000, -5000, 70, 16, mmsi=248000004),
        Target("M5", "MERCHANT", 18000, -6000, 290, 9, mmsi=538000005),
        Target("F1", "FISHING", -6000, -7000, 45, 4, max_range=15_000, pd=0.8),
        Target("H1", "HELO", -25000, 20000, 120, 110, pd=0.85),
        Target("A1", "AIRLINER", -34000, -26000, 45, 440, pd=0.9),
        Target("S1", "FAC", 16000, 10000, 0, 38, t_start=60, max_range=20_000, pd=0.85),
        Target("X1", "ASM", 6000, 21000, 0, 560, t_start=240, max_range=25_000, pd=0.9),
    ]
    for tg in t:
        if tg.kind in ("FAC", "ASM"):  # eve (kendi gemiye) yönelen tehditler
            tg.course = tg.course_to_origin()
        tg.ais_phase = rng.uniform(0, AIS_PERIOD)
    # FAC önce yaklaşır, sonra manevra yapıp yeniden yönelir
    s1 = next(x for x in t if x.tid == "S1")
    s1.turns = [(150.0, (s1.course + 50) % 360), (200.0, None)]  # None => tekrar kendi gemiye yönel
    return t


def step(tg: Target, t_sim: float, dt: float):
    for tt, c in list(tg.turns):
        if t_sim >= tt:
            tg.course = tg.course_to_origin() if c is None else c
            tg.turns.remove((tt, c))
    vx, vy = geo.velocity(tg.course, tg.speed_kn)
    tg.x += vx * dt
    tg.y += vy * dt
    if tg.kind == "ASM" and math.hypot(tg.x, tg.y) < 800:
        tg.alive = False  # prototip: angajman simüle edilmez, hedef sahneden çıkar


def active(tg: Target, t_sim: float) -> bool:
    return tg.alive and t_sim >= tg.t_start


def detectable(tg: Target) -> bool:
    r = math.hypot(tg.x, tg.y)
    return RADAR_MIN_RANGE <= r <= tg.max_range


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--duration", type=float, default=0, help="saniye; 0 = sürekli (senaryo döngüsü)")
    args = ap.parse_args()
    random.seed(args.seed)

    bus = Bus()
    w_truth = bus.writer("GroundTruth", QOS_STATE)
    w_status = bus.writer("ServiceStatus")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    t_wall0 = time.time()
    scen_t0 = t_wall0
    targets = build_scenario()
    t_prev = 0.0
    scan_no = 0
    next_scan = t_wall0
    print(f"[sim] başladı: radar→udp://{RADAR_ADDR[0]}:{RADAR_ADDR[1]}  ais→udp://{AIS_ADDR[0]}:{AIS_ADDR[1]}", flush=True)

    while True:
        now = time.time()
        if args.duration and now - t_wall0 > args.duration:
            break
        if now < next_scan:
            time.sleep(min(0.05, next_scan - now))
            continue
        next_scan += SCAN_PERIOD

        t_sim = now - scen_t0
        if t_sim > SCENARIO_LEN:  # senaryo döngüsü
            scen_t0, t_sim, t_prev = now, 0.0, 0.0
            targets = build_scenario()
            print("[sim] senaryo yeniden başladı", flush=True)
        dt = t_sim - t_prev
        t_prev = t_sim
        for tg in targets:
            if active(tg, t_sim):
                step(tg, t_sim, dt)

        # --- Radar taraması -> ASTERIX CAT048 ---
        scan_no += 1
        tod = now % 86400.0
        polar, n_clutter = radar_scan(targets, t_sim, random)
        plots = [asterix.Cat048Plot(10, 1, tod, r, az) for r, az, _ in polar]
        sock.sendto(asterix.encode_block(plots), RADAR_ADDR)

        # --- AIS ---
        for tg in targets:
            if tg.mmsi and active(tg, t_sim):
                k_prev = math.floor((t_sim - dt - tg.ais_phase) / AIS_PERIOD)
                k_now = math.floor((t_sim - tg.ais_phase) / AIS_PERIOD)
                if k_now > k_prev or scan_no == 1:
                    lat, lon = geo.enu_to_latlon(tg.x, tg.y)
                    sentence = ais.encode(ais.AisPosition(
                        tg.mmsi, lat, lon, tg.speed_kn, tg.course, int(tg.course), int(now % 60)))
                    sock.sendto((sentence + "\r\n").encode("ascii"), AIS_ADDR)

        # --- Yer gerçeği (metrik) ---
        pts = [model.TruthPoint(tg.tid, tg.kind, tg.x, tg.y, detectable(tg))
               for tg in targets if active(tg, t_sim)]
        w_truth.write(model.GroundTruth(scan_no=scan_no, t=now, points=pts))
        w_status.write(model.ServiceStatus("scenario_sim", time.time(), "OK", json.dumps({
            "t_sim": round(t_sim, 1), "scan": scan_no, "plots": len(plots), "clutter": n_clutter})))


def radar_scan(targets, t_sim, rng=random):
    """Bir radar taraması: [(menzil_m, kerteriz_derece, kaynak_id veya None)], kargaşa sayısı"""
    out = []
    for tg in targets:
        if active(tg, t_sim) and detectable(tg) and rng.random() < tg.pd:
            r = math.hypot(tg.x, tg.y) + rng.gauss(0, SIGMA_R)
            az = (math.degrees(math.atan2(tg.x, tg.y)) + rng.gauss(0, SIGMA_AZ)) % 360
            out.append((r, az, tg.tid))
    n_clutter = _poisson(CLUTTER_PER_SCAN, rng)
    for _ in range(n_clutter):
        r = math.sqrt(rng.uniform(RADAR_MIN_RANGE**2, CLUTTER_MAX_RANGE**2))  # alanda düzgün
        out.append((r, rng.uniform(0, 360), None))
    rng.shuffle(out)
    return out, n_clutter


def _poisson(lam: float, rng=random) -> int:
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


if __name__ == "__main__":
    main()
