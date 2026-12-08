"""Kodlayıcı/çözücü gidiş-dönüş testleri:  .venv\\Scripts\\python -m pytest tests  (veya doğrudan çalıştırın)"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from cms import ais, asterix  # noqa: E402


def test_asterix_roundtrip():
    plots = [
        asterix.Cat048Plot(10, 1, 45296.5, 12345.0, 87.3),
        asterix.Cat048Plot(10, 1, 45296.5, 39000.0, 359.99),
        asterix.Cat048Plot(10, 1, 45296.5, 310.0, 0.0),
    ]
    out = asterix.decode_block(asterix.encode_block(plots))
    assert len(out) == 3
    for a, b in zip(plots, out):
        assert (a.sac, a.sic) == (b.sac, b.sic)
        assert abs(a.tod_s - b.tod_s) <= 1 / 128
        assert abs(a.range_m - b.range_m) <= asterix.NM / 256  # ~7.2 m çözünürlük
        assert abs(((a.azimuth_deg - b.azimuth_deg + 180) % 360) - 180) <= 360 / 65536
        assert b.simulated


def test_asterix_rejects_bad_length():
    blk = bytearray(asterix.encode_block([asterix.Cat048Plot(1, 1, 0, 1000, 10)]))
    blk[2] += 1
    try:
        asterix.decode_block(bytes(blk))
    except ValueError:
        return
    raise AssertionError("hatalı uzunluk kabul edildi")


def test_ais_roundtrip():
    p = ais.AisPosition(mmsi=271000001, lat=40.7123, lon=28.1234, sog_kn=12.3, cog_deg=101.4)
    s = ais.encode(p)
    assert s.startswith("!AIVDM,1,1,,A,")
    q = ais.decode(s)
    assert q.mmsi == p.mmsi
    assert abs(q.lat - p.lat) < 1e-5 and abs(q.lon - p.lon) < 1e-5
    assert abs(q.sog_kn - p.sog_kn) < 0.05 and abs(q.cog_deg - p.cog_deg) < 0.05


def test_ais_negative_coords_and_checksum():
    p = ais.AisPosition(mmsi=123456789, lat=-33.5, lon=-70.25, sog_kn=0.0, cog_deg=0.0)
    q = ais.decode(ais.encode(p))
    assert abs(q.lat + 33.5) < 1e-5 and abs(q.lon + 70.25) < 1e-5
    bad = ais.encode(p)[:-2] + "00"
    try:
        ais.decode(bad)
    except ValueError:
        return
    raise AssertionError("hatalı checksum kabul edildi")


def test_ais_known_sentence():
    # Kamuya açık örnek cümle (gpsd AIVDM belgelerinde geçen tip 1 örneği)
    q = ais.decode("!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C")
    assert q is not None and q.mmsi == 366053209


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
