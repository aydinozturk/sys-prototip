"""Cyclone DDS yardımcıları: katılımcı, topic ve QoS profilleri."""
import os
import re
import pathlib

from cyclonedds.core import Policy, Qos
from cyclonedds.domain import DomainParticipant
from cyclonedds.pub import DataWriter
from cyclonedds.sub import DataReader
from cyclonedds.topic import Topic
from cyclonedds.util import duration

from . import model

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOMAIN_ID = int(os.environ.get("CMS_DOMAIN_ID", "0"))

# Topic adları -> tip
TOPICS = {
    "RadarPlot": model.RadarPlot,
    "AisReport": model.AisReport,
    "TrackPicture": model.TrackPicture,
    "GroundTruth": model.GroundTruth,
    "ServiceStatus": model.ServiceStatus,
}

# QoS profilleri
QOS_SENSOR = Qos(  # ölçümler: kayıpsız, kısa tampon
    Policy.Reliability.Reliable(duration(milliseconds=100)),
    Policy.History.KeepLast(200),
)
QOS_STATE = Qos(  # durum resmi: sadece en güncel, geç katılan da alsın
    Policy.Reliability.Reliable(duration(milliseconds=100)),
    Policy.History.KeepLast(1),
    Policy.Durability.TransientLocal,
)


def ensure_dds_config() -> None:
    """Varsayılan: yalnız loopback, multicast kapalı (kurum LAN'ına DDS trafiği sızmasın)."""
    if "CYCLONEDDS_URI" not in os.environ:
        os.environ["CYCLONEDDS_URI"] = dds_config_inline()


def dds_config_inline() -> str:
    """XML'i satır içi verir (Windows'ta file:///C:/ URI'leri Cyclone tarafından okunamıyor)."""
    xml = (ROOT / "config" / "cyclonedds.xml").read_text(encoding="utf-8")
    xml = re.sub(r"<\?xml.*?\?>", "", xml)
    xml = re.sub(r"<!--.*?-->", "", xml, flags=re.S)
    return " ".join(xml.split())


class Bus:
    def __init__(self):
        ensure_dds_config()
        self.dp = DomainParticipant(DOMAIN_ID)
        self._topics: dict[str, Topic] = {}

    def topic(self, name: str) -> Topic:
        if name not in self._topics:
            self._topics[name] = Topic(self.dp, name, TOPICS[name])
        return self._topics[name]

    def writer(self, name: str, qos: Qos = QOS_SENSOR) -> DataWriter:
        return DataWriter(self.dp, self.topic(name), qos=qos)

    def reader(self, name: str, qos: Qos = QOS_SENSOR) -> DataReader:
        return DataReader(self.dp, self.topic(name), qos=qos)
