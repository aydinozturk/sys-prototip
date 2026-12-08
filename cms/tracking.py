"""İzleme çekirdeği: Stone Soup bileşenleri + IMM (Interacting Multiple Model).

İki filtre seçeneği:
  "cv"  : tek model Sabit Hız (CV) + EKF (önceki taban çizgisi)
  "imm" : IMM-EKF. Modeller:
            1) CV düşük gürültü (düz seyir; yavaş hedeflerde hız tahmini kararlı)
            2) Bilinen dönüş hızı +ω (sola dönüş)
            3) Bilinen dönüş hızı −ω (sağa dönüş)
            4) CV yüksek gürültü (ani hız değişimi / ivmelenme)

Stone Soup 1.9.1 hazır bir IMM sınıfı içermediği için IMM tahminci ve güncelleyici
burada, Stone Soup'un Predictor/Updater arayüzüne uyumlu olarak yazıldı. Böylece
DistanceHypothesiser (Mahalanobis kapılama), GNN 2B atama, MultiMeasurementInitiator
ve UpdateTimeStepsDeleter aynen kullanılabiliyor.

IMM adımları (Blom & Bar-Shalom 1988):
  1. Karıştırma: c_j = Σ_i p_ij μ_i,  μ_i|j = p_ij μ_i / c_j,  x0_j = Σ_i μ_i|j x_i
  2. Model bazlı Kalman tahmini (her model kendi geçiş modeliyle)
  3. Model bazlı EKF güncellemesi ve olabilirlik Λ_j = N(ν_j; 0, S_j)
  4. Mod olasılıkları: μ_j ∝ Λ_j c_j
  5. Çıktı: moment eşleştirmeli birleşik ortalama/kovaryans
Kapılama, birleşik (moment eşleştirmeli) tahmin üzerinden yapılır (yaygın yaklaşım).
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np

from stonesoup.base import Property
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeStepsDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange
from stonesoup.models.transition.linear import (
    CombinedLinearGaussianTransitionModel, ConstantVelocity, KnownTurnRate)
from stonesoup.predictor.base import Predictor
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.angle import Bearing
from stonesoup.types.detection import Detection
from stonesoup.types.prediction import GaussianStatePrediction
from stonesoup.types.state import GaussianState
from stonesoup.types.update import GaussianStateUpdate
from stonesoup.updater.base import Updater
from stonesoup.updater.kalman import ExtendedKalmanUpdater

# ---- Ortak ayarlar ----------------------------------------------------------
SIGMA_R, SIGMA_AZ_DEG = 25.0, 0.3   # sensör modelinden biraz şişirilmiş (nicemleme payı)
GATE = 4.0                          # Mahalanobis kapı eşiği
INIT_MIN_POINTS = 3
DELETE_AFTER_MISSES = 3
INIT_VEL_SIGMA = 200.0              # m/s — füze dahil tüm hedefleri yakalayacak geniş önsel

# CV taban çizgisi
Q_CV = 4.0

# IMM ayarları (tools/evaluate.py ile seçildi; README'deki tabloya bakın)
IMM_Q_LOW = 0.02
IMM_Q_HIGH = 3.0
IMM_TURN_DEG_S = 3.0
IMM_Q_TURN = 0.3
IMM_P_STAY = 0.97                   # model değiştirmeme olasılığı (2 s tarama için)
IMM_MU0 = np.array([0.55, 0.1, 0.1, 0.25])


# ---- IMM durumu ---------------------------------------------------------------
# Stone Soup tip hiyerarşisi (CreatableFromState) yeni Prediction/Update alt sınıflarına
# izin vermediği için IMM bileşenleri standart Gauss tahmin/güncelleme nesnelerine
# öznitelik olarak eklenir: .components (model bazlı durumlar), .mode_probs (μ).
def _imm_state(cls, x, P, components, mode_probs, **kw):
    st_ = cls(x, P, **kw)
    st_.components = components
    st_.mode_probs = mode_probs
    return st_


def _combine(means, covs, w):
    x = sum(wj * m for wj, m in zip(w, means))
    P = sum(wj * (c + (m - x) @ (m - x).T) for wj, m, c in zip(w, means, covs))
    return x, 0.5 * (P + P.T)


class IMMPredictor(Predictor):
    models: list = Property(doc="Model başına doğrusal Gauss geçiş modeli")
    transition_probs: np.ndarray = Property(doc="Markov geçiş matrisi p_ij (satır: i -> sütun: j)")
    initial_mode_probs: np.ndarray = Property(doc="Yeni izler için başlangıç mod olasılıkları")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._fq = {}      # (model, dt) -> (F, Q): tarama periyodu sabit olduğundan nadiren yeniden hesaplanır
        self._cache = {}   # (id(durum), zaman) -> tahmin; hipotezleyici her tespit için predict çağırır

    def clear_cache(self):
        self._cache.clear()

    def _FQ(self, j, dts):
        key = (j, round(dts, 4))
        if key not in self._fq:
            m = self.models[j]
            td = dt.timedelta(seconds=dts)
            self._fq[key] = (np.asarray(m.matrix(time_interval=td), float),
                             np.asarray(m.covar(time_interval=td), float))
        return self._fq[key]

    def predict(self, prior, timestamp=None, **kwargs):
        state = prior.state if hasattr(prior, "states") else prior
        ck = (id(state), timestamp)
        hit = self._cache.get(ck)
        if hit is not None and hit[0] is state:
            return hit[1]
        M = len(self.models)
        comps = getattr(state, "components", None)
        mu = getattr(state, "mode_probs", None)
        if comps is None or mu is None:  # başlatıcıdan gelen sade Gauss durumu
            xs = [np.asarray(state.state_vector, float)] * M
            Ps = [np.asarray(state.covar, float)] * M
            mu = self.initial_mode_probs
        else:
            xs, Ps = comps
        Pm = self.transition_probs
        c = np.maximum(Pm.T @ mu, 1e-12)
        dts = (timestamp - state.timestamp).total_seconds()
        px, pP = [], []
        for j in range(M):
            x0, P0 = _combine(xs, Ps, Pm[:, j] * mu / c[j])
            F, Q = self._FQ(j, dts)
            px.append(F @ x0)
            pP.append(F @ P0 @ F.T + Q)
        x, P = _combine(px, pP, c)
        out = _imm_state(GaussianStatePrediction, x, P, (px, pP), c,
                         timestamp=timestamp, transition_model=self.transition_model)
        self._cache[ck] = (state, out)
        return out


class IMMUpdater(Updater):
    updaters: list = Property(doc="Model başına EKF güncelleyici")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cache = {}

    def clear_cache(self):
        self._cache.clear()

    def predict_measurement(self, predicted_state, measurement_model=None, **kwargs):
        # Kapılama için birleşik tahmin kullanılır (tahmin başına bir kez hesaplanır)
        ck = (id(predicted_state), id(measurement_model))
        hit = self._cache.get(ck)
        if hit is not None and hit[0] is predicted_state:
            return hit[1]
        gs = GaussianStatePrediction(predicted_state.state_vector, predicted_state.covar,
                                     timestamp=predicted_state.timestamp)
        out = self.updaters[0].predict_measurement(gs, measurement_model, **kwargs)
        self._cache[ck] = (predicted_state, out)
        return out

    def update(self, hypothesis, **kwargs):
        pred = hypothesis.prediction
        det = hypothesis.measurement
        mm = det.measurement_model or self.measurement_model
        comps = getattr(pred, "components", None)
        c = getattr(pred, "mode_probs", None)
        if comps is None:  # IMM dışı tahmin (olmamalı) — tek model gibi güncelle
            return self.updaters[0].update(hypothesis, **kwargs)
        z = np.asarray(det.state_vector, float)
        R = np.asarray(mm.covar(), float)
        ux, uP, lik = [], [], []
        for x, P in zip(*comps):
            zp = np.asarray(mm.function(GaussianState(x, P)), float)
            H = np.asarray(mm.jacobian(GaussianState(x, P)), float)
            S = H @ P @ H.T + R
            nu = z - zp
            nu[0, 0] = (nu[0, 0] + math.pi) % (2 * math.pi) - math.pi  # kerteriz sarımı
            K = P @ H.T @ np.linalg.inv(S)
            ux.append(x + K @ nu)
            Pn = (np.eye(4) - K @ H) @ P
            uP.append(0.5 * (Pn + Pn.T))
            d2 = (nu.T @ np.linalg.solve(S, nu)).item()
            lik.append(math.exp(-0.5 * d2) / math.sqrt(np.linalg.det(2 * math.pi * S)))
        mu = np.asarray(lik) * c
        mu = mu / mu.sum() if mu.sum() > 0 else c
        x, P = _combine(ux, uP, mu)
        return _imm_state(GaussianStateUpdate, x, P, (ux, uP), mu,
                          hypothesis=hypothesis, timestamp=pred.timestamp)


# ---- Fabrika ------------------------------------------------------------------
def measurement_model() -> CartesianToBearingRange:
    return CartesianToBearingRange(
        ndim_state=4, mapping=(0, 2),
        noise_covar=np.diag([math.radians(SIGMA_AZ_DEG) ** 2, SIGMA_R ** 2]))


def _cv(q):
    return CombinedLinearGaussianTransitionModel([ConstantVelocity(q), ConstantVelocity(q)])


def build(filter_kind: str = "imm", **over):
    """(meas_model, updater, associator, deleter, initiator) döndürür."""
    mm = measurement_model()
    if filter_kind == "cv":
        predictor = KalmanPredictor(_cv(over.get("q_cv", Q_CV)))
        updater = ExtendedKalmanUpdater(mm)
    elif filter_kind == "imm":
        w = math.radians(over.get("turn_deg_s", IMM_TURN_DEG_S))
        qt = over.get("q_turn", IMM_Q_TURN)
        models = [
            _cv(over.get("q_low", IMM_Q_LOW)),
            KnownTurnRate(turn_noise_diff_coeffs=np.array([qt, qt]), turn_rate=w),
            KnownTurnRate(turn_noise_diff_coeffs=np.array([qt, qt]), turn_rate=-w),
            _cv(over.get("q_high", IMM_Q_HIGH)),
        ]
        M = len(models)
        p = over.get("p_stay", IMM_P_STAY)
        Pm = np.full((M, M), (1 - p) / (M - 1))
        np.fill_diagonal(Pm, p)
        predictor = IMMPredictor(transition_model=models[0], models=models,
                                 transition_probs=Pm, initial_mode_probs=np.asarray(over.get("mu0", IMM_MU0)))
        updater = IMMUpdater(measurement_model=mm, updaters=[ExtendedKalmanUpdater(mm) for _ in models])
    else:
        raise ValueError(filter_kind)

    def hyp():
        return DistanceHypothesiser(predictor, updater, measure=Mahalanobis(), missed_distance=GATE)

    initiator = MultiMeasurementInitiator(
        prior_state=GaussianState(np.zeros((4, 1)), np.diag([0, INIT_VEL_SIGMA ** 2, 0, INIT_VEL_SIGMA ** 2])),
        measurement_model=mm, deleter=UpdateTimeStepsDeleter(time_steps_since_update=2),
        data_associator=GNNWith2DAssignment(hyp()), updater=updater, min_points=INIT_MIN_POINTS)
    return mm, updater, GNNWith2DAssignment(hyp()), UpdateTimeStepsDeleter(DELETE_AFTER_MISSES), initiator


class TrackerCore:
    """Tarama bazlı çok hedefli izleyici (taşıma katmanından bağımsız)."""

    def __init__(self, filter_kind: str = "imm", **over):
        self.kind = filter_kind
        self.mm, self.updater, self.assoc, self.deleter, self.initiator = build(filter_kind, **over)
        self.predictor = self.assoc.hypothesiser.predictor
        self.tracks = set()
        self._ids: dict[str, str] = {}
        self._next = 1

    def short_id(self, track) -> str:
        if track.id not in self._ids:
            self._ids[track.id] = f"T{self._next:04d}"
            self._next += 1
        return self._ids[track.id]

    def process(self, polar: list[tuple[float, float]], t_meas: float):
        """polar: [(menzil_m, kerteriz_derece_kuzeyden_saat_yönü)]"""
        ts = dt.datetime.fromtimestamp(t_meas, dt.timezone.utc).replace(tzinfo=None)
        dets = {Detection(np.array([[Bearing(math.radians(90.0 - az))], [r]]), timestamp=ts,
                          measurement_model=self.mm) for r, az in polar if r > 0}
        for obj in (self.predictor, self.updater):
            if hasattr(obj, "clear_cache"):
                obj.clear_cache()
        hyps = self.assoc.associate(self.tracks, dets, ts)
        used = set()
        for track, h in hyps.items():
            if h:
                track.append(self.updater.update(h))
                used.add(h.measurement)
            else:
                track.append(h.prediction)
        self.tracks -= self.deleter.delete_tracks(self.tracks)
        self.tracks |= self.initiator.initiate(dets - used, ts)
        return self.tracks

    @staticmethod
    def kinematics(track):
        sv = track.state_vector
        x, vx, y, vy = (float(sv[i, 0]) for i in range(4))
        P = np.asarray(track.covar, float)[np.ix_([0, 2], [0, 2])]
        mu = getattr(track.state, "mode_probs", None)
        return x, vx, y, vy, float(math.sqrt(max(np.linalg.eigvalsh(P)))), (None if mu is None else list(map(float, mu)))
