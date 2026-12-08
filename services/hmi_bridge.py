"""HMI köprüsü: DDS -> WebSocket (JSON) + statik web arayüzü.

Tarayıcı DDS konuşamadığı için bu servis, taktik resmi ve servis durumunu
WebSocket ile iter. Gerçek konsollarda HMI genellikle doğrudan DDS'e bağlı
yerel uygulamadır (Qt/C++); web HMI eğitim/uzak izleme için yaygınlaşıyor.
"""
import argparse
import asyncio
import json
import math
import pathlib
import sys
import time

from aiohttp import WSMsgType, web

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from cms import geo  # noqa: E402
from cms.bus import QOS_STATE, Bus  # noqa: E402

WEB = pathlib.Path(__file__).resolve().parent.parent / "hmi"


class Bridge:
    def __init__(self):
        bus = Bus()
        self.r_pic = bus.reader("TrackPicture", QOS_STATE)
        self.r_truth = bus.reader("GroundTruth", QOS_STATE)
        self.r_plot = bus.reader("RadarPlot")
        self.r_status = bus.reader("ServiceStatus")
        self.clients: set[web.WebSocketResponse] = set()
        self.status: dict[str, dict] = {}
        self.plots: dict[int, list] = {}

    async def pump(self):
        while True:
            msgs = []
            for p in self.r_plot.take(N=500):
                if p.range_m > 0:
                    x = p.range_m * math.sin(math.radians(p.azimuth_deg))
                    y = p.range_m * math.cos(math.radians(p.azimuth_deg))
                    self.plots.setdefault(p.scan_no, []).append(geo.enu_to_latlon(x, y))
            for s in self.r_status.take(N=100):
                self.status[s.service] = {"t": s.t, "state": s.state, "info": json.loads(s.info or "{}")}
            for g in self.r_truth.take(N=10):
                msgs.append({"type": "truth", "t": g.t, "points": [
                    {"id": p.truth_id, "kind": p.kind, "det": p.detectable,
                     "ll": geo.enu_to_latlon(p.x_m, p.y_m)} for p in g.points]})
            for pic in self.r_pic.take(N=10):
                now = time.time()
                plots = []
                if self.plots:
                    latest = max(self.plots)
                    plots = self.plots[latest]
                    self.plots = {k: v for k, v in self.plots.items() if k >= latest}
                msgs.append({
                    "type": "picture", "scan": pic.scan_no, "t_meas": pic.t_meas, "t_out": pic.t_out,
                    "bridge_latency_ms": round((now - pic.t_meas) * 1000, 1),
                    "tracks": [{f: getattr(t, f) for f in t.__dataclass_fields__} for t in pic.tracks], "plots": plots,
                    "status": {k: v | {"age_s": round(now - v["t"], 1)} for k, v in self.status.items()},
                })
            for m in msgs:
                data = json.dumps(m, default=float)
                for ws in list(self.clients):
                    try:
                        await ws.send_str(data)
                    except ConnectionError:
                        self.clients.discard(ws)
            await asyncio.sleep(0.02)

    async def ws_handler(self, request):
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        self.clients.add(ws)
        await ws.send_str(json.dumps({"type": "hello", "origin": [geo.ORIGIN_LAT, geo.ORIGIN_LON]}))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    # Operatör eylemleri (onay/ret) burada yalnız günlüğe yazılır; angajman YOK.
                    print(f"[hmi] operatör eylemi: {msg.data}", flush=True)
        finally:
            self.clients.discard(ws)
        return ws


async def main_async(port: int):
    br = Bridge()
    app = web.Application()
    app.router.add_get("/ws", br.ws_handler)
    app.router.add_get("/", lambda r: web.FileResponse(WEB / "index.html"))
    app.router.add_static("/static/", WEB)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"[hmi] http://127.0.0.1:{port}", flush=True)
    await br.pump()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    asyncio.run(main_async(ap.parse_args().port))
