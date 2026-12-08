"""İzleme (tracking) + AIS korelasyonu + TEWA servisi.

Girdi : DDS RadarPlot, AisReport, (yalnız metrik için) GroundTruth
Çıktı : DDS TrackPicture (her taramada), ServiceStatus (metrikler)

İzleyici (cms/tracking.py): Stone Soup bileşenleri + IMM-EKF (4 model: düz seyir,
sola/sağa dönüş, manevra), Mahalanobis kapılama, GNN (2B atama), 3 ölçümle iz
başlatma, 3 tarama kayıpta iz silme. CMS_TRACKER=cv ile tek modelli taban çizgisi.
Değerlendirme: GOSPA (Stone Soup).

Bilinçli basitleştirmeler (gerçek sistemde farklı):
- 2B (irtifa yok).
- AIS ölçüm olarak füzyona girmez; yalnız kimlik korelasyonu yapılır.
- Kendi gemi sabit (gerçekte INS'ten kendi gemi hareketi kompanse edilir).
"""
import csv
import json
import os
import pathlib
import sys
import time

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from stonesoup.measures import Euclidean  # noqa: E402
from stonesoup.metricgenerator.ospametric import GOSPAMetric  # noqa: E402
from stonesoup.types.state import State  # noqa: E402

from cms import model  # noqa: E402
from cms.picture import PictureBuilder  # noqa: E402
from cms.bus import QOS_STATE, Bus  # noqa: E402

# ---- Ayarlar ----------------------------------------------------------------
TRACKER_KIND = os.environ.get("CMS_TRACKER", "imm")
SCAN_TIMEOUT_S = 1.0
GOSPA_C, GOSPA_P = 500.0, 1


class TrackerService:
    def __init__(self):
        self.bus = Bus()
        self.r_plot = self.bus.reader("RadarPlot")
        self.r_ais = self.bus.reader("AisReport")
        self.r_truth = self.bus.reader("GroundTruth", QOS_STATE)
        self.w_pic = self.bus.writer("TrackPicture", QOS_STATE)
        self.w_status = self.bus.writer("ServiceStatus")
        self.pic = PictureBuilder(TRACKER_KIND)
        self.truth: dict[int, model.GroundTruth] = {}  # scan zamanı ile eşleşecek
        self.pending: dict[int, list[model.RadarPlot]] = {}
        self.pending_since: dict[int, float] = {}
        self.gospa = GOSPAMetric(p=GOSPA_P, c=GOSPA_C, measure=Euclidean(mapping=(0, 2)))
        mdir = pathlib.Path(__file__).resolve().parent.parent / "metrics"
        mdir.mkdir(exist_ok=True)
        self.csv_path = mdir / f"run_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        self.csv = open(self.csv_path, "w", newline="", encoding="utf-8")
        self.csvw = csv.writer(self.csv)
        self.csvw.writerow(["scan", "t_meas", "n_plots", "n_tracks", "n_truth_det", "gospa",
                            "gospa_loc", "gospa_missed", "gospa_false", "proc_ms", "latency_ms"])
        self.last_metrics = {}

    # -- tarama işleme --
    def process_scan(self, scan_no: int, plots: list[model.RadarPlot]):
        t0 = time.perf_counter()
        t_meas = plots[0].t_meas
        polar = [(p.range_m, p.azimuth_deg) for p in plots if p.range_m > 0]
        out = self.pic.build(polar, t_meas)
        t_out = time.time()
        self.w_pic.write(model.TrackPicture(scan_no=scan_no, t_meas=t_meas, t_out=t_out, tracks=out))
        proc_ms = (time.perf_counter() - t0) * 1000
        self.metrics(scan_no, t_meas, len(polar), out, proc_ms, (t_out - t_meas) * 1000)

    def metrics(self, scan_no, t_meas, n_plots, out, proc_ms, latency_ms):
        truth = min(self.truth.values(), key=lambda g: abs(g.t - t_meas), default=None)
        g = {}
        if truth and abs(truth.t - t_meas) < 0.5:
            tstates = [State(np.array([[p.x_m], [0], [p.y_m], [0]])) for p in truth.points if p.detectable]
            mstates = [State(np.array([[s.x_m], [0], [s.y_m], [0]])) for s in out]
            m, _ = self.gospa.compute_gospa_metric(mstates, tstates)
            g = {k: float(v) for k, v in m.value.items() if k in ("distance", "localisation", "missed", "false")}
            g["n_truth_det"] = len(tstates)
        self.last_metrics = {
            "scan": scan_no, "n_plots": n_plots, "n_tracks": len(out),
            "gospa": round(g.get("distance", float("nan")), 1),
            "gospa_missed": round(g.get("missed", float("nan")), 1),
            "gospa_false": round(g.get("false", float("nan")), 1),
            "n_truth_det": g.get("n_truth_det", -1),
            "proc_ms": round(proc_ms, 1), "latency_ms": round(latency_ms, 1),
            "high_threats": sum(1 for s in out if s.threat_level == "HIGH"),
            "filter": TRACKER_KIND,
        }
        self.csvw.writerow([scan_no, f"{t_meas:.3f}", n_plots, len(out), g.get("n_truth_det", ""),
                            g.get("distance", ""), g.get("localisation", ""), g.get("missed", ""),
                            g.get("false", ""), f"{proc_ms:.2f}", f"{latency_ms:.2f}"])
        self.csv.flush()
        self.w_status.write(model.ServiceStatus("tracker", time.time(), "OK", json.dumps(self.last_metrics)))

    def run(self):
        print(f"[tracker] başladı (filtre={TRACKER_KIND}); metrik dosyası: {self.csv_path}", flush=True)
        while True:
            for r in self.r_ais.take(N=200):
                self.pic.add_ais(r)
            for g in self.r_truth.take(N=50):
                self.truth[g.scan_no] = g
            if len(self.truth) > 20:
                for k in sorted(self.truth)[:-20]:
                    del self.truth[k]
            for p in self.r_plot.take(N=500):
                self.pending.setdefault(p.scan_no, []).append(p)
                self.pending_since.setdefault(p.scan_no, time.time())
            for sn in sorted(self.pending):
                plots = self.pending[sn]
                complete = len(plots) >= max(plots[0].plots_in_scan, 1)
                newer = any(k > sn for k in self.pending)
                if complete or newer or time.time() - self.pending_since[sn] > SCAN_TIMEOUT_S:
                    del self.pending[sn], self.pending_since[sn]
                    self.process_scan(sn, plots)
            time.sleep(0.005)


if __name__ == "__main__":
    TrackerService().run()
