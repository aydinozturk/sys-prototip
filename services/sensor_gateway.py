"""Sensör ağ geçidi (adaptör katmanı).

UDP ASTERIX CAT048 -> DDS RadarPlot
UDP NMEA !AIVDM    -> DDS AisReport

Gerçek SYS'lerde her sensör tipi için ayrı adaptör bulunur; SYS çekirdeği
sensörün tel protokolünü (ASTERIX, NMEA, üreticiye özel ICD) görmez, yalnız
ortak veri modelini görür. Yeni sensör = yeni adaptör, çekirdekte değişiklik yok.
"""
import json
import pathlib
import selectors
import socket
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from cms import ais, asterix, model  # noqa: E402
from cms.bus import Bus  # noqa: E402

RADAR_PORT = 4800
AIS_PORT = 10110


def tod_to_epoch(tod: float, now: float) -> float:
    day0 = now - (now % 86400.0)
    t = day0 + tod
    if t - now > 43200:
        t -= 86400
    elif now - t > 43200:
        t += 86400
    return t


def main():
    bus = Bus()
    w_plot = bus.writer("RadarPlot")
    w_ais = bus.writer("AisReport")
    w_status = bus.writer("ServiceStatus")

    sel = selectors.DefaultSelector()
    rs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rs.bind(("127.0.0.1", RADAR_PORT))
    as_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    as_.bind(("127.0.0.1", AIS_PORT))
    sel.register(rs, selectors.EVENT_READ, "radar")
    sel.register(as_, selectors.EVENT_READ, "ais")
    print(f"[gateway] dinliyor: radar udp/{RADAR_PORT}, ais udp/{AIS_PORT}", flush=True)

    scan_no = 0
    stats = {"blocks": 0, "plots": 0, "ais": 0, "errors": 0}
    last_status = 0.0
    while True:
        for key, _ in sel.select(timeout=0.5):
            data, _addr = key.fileobj.recvfrom(65535)
            now = time.time()
            try:
                if key.data == "radar":
                    plots = asterix.decode_block(data)
                    scan_no += 1  # prototip: bir veri bloğu = bir tarama
                    stats["blocks"] += 1
                    for p in plots:
                        w_plot.write(model.RadarPlot(
                            sensor_id=f"RDR-{p.sac}/{p.sic}", scan_no=scan_no, plots_in_scan=len(plots),
                            t_meas=tod_to_epoch(p.tod_s, now), range_m=p.range_m,
                            azimuth_deg=p.azimuth_deg, t_pub=time.time()))
                    stats["plots"] += len(plots)
                    if not plots:  # boş tarama da bildirilmeli (izleyici kayıp sayabilsin)
                        w_plot.write(model.RadarPlot("RDR-10/1", scan_no, 0, now, -1.0, 0.0, time.time()))
                else:
                    for line in data.decode("ascii", "replace").splitlines():
                        m = ais.decode(line)
                        if m:
                            w_ais.write(model.AisReport(m.mmsi, m.lat, m.lon, m.sog_kn, m.cog_deg, now))
                            stats["ais"] += 1
            except ValueError as e:
                stats["errors"] += 1
                print(f"[gateway] çözümleme hatası: {e}", flush=True)
        if time.time() - last_status > 1.0:
            last_status = time.time()
            w_status.write(model.ServiceStatus("sensor_gateway", last_status,
                                               "OK" if stats["errors"] == 0 else "DEGRADED", json.dumps(stats)))


if __name__ == "__main__":
    main()
