"""Inference (Homework 2): the models trained in ML_TIC3, used live.

Three pieces, used by acquisition.py:

  Motor           loads ONE model (one of the six) and classifies a window.
                  Same preprocessing as the training: the window goes through
                  orientacion.transformar_ventana() and then the features
                  (script 01) or the GAF image / normalized sequence (script 02).
  InferenceFeed   a consumer (like LiveFeed): keeps the last 2 s of samples and,
                  every 1 s, sends the window to a worker THREAD that runs the
                  model. The acquisition thread never waits for the model.
  PredictionLog   one CSV per inference session in sensores/, with every
                  prediction (where, model, class, confidence, time).

The models come from ML_TIC3/1_raspberry/entrenamiento/salidas_*_<REPRESENTACION>/
(REPRESENTACION: environment variable, 'invariante' by default).
"""
import csv
import importlib.util
import json
import os
import queue
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from protocol import G, MODEL_IDS

BASE_DIR = Path(__file__).resolve().parent
ENTRENAMIENTO = BASE_DIR.parent / "ML_TIC3" / "1_raspberry" / "entrenamiento"
MODELOS_ESP32 = BASE_DIR.parent / "ML_TIC3" / "2_esp32" / "modelos_bin"
REPRESENTACION = os.environ.get("REPRESENTACION", "invariante")
UMBRAL_CONFIANZA = 0.5          # below this, the page shows the class in grey

# key -> (name on the page, family, file inside its salidas_* folder)
CATALOGO = {
    'svm':      ("SVM",           'clasico', "modelo_svm.joblib"),
    'naive':    ("Naive Bayes",   'clasico', "modelo_naive.joblib"),
    'random':   ("Random Forest", 'clasico', "modelo_random.joblib"),
    'cnn':      ("CNN (GAF)",     'deep',    "modelo_cnn.keras"),
    'lstm':     ("LSTM",          'deep',    "modelo_lstm.keras"),
    'stacking': ("CNN + LSTM",    'deep',    "modelo_stacking.keras"),
}
assert set(CATALOGO) == set(MODEL_IDS)


def carpeta_de(familia):
    nombre = "salidas_clasicos" if familia == 'clasico' else "salidas_deep"
    return ENTRENAMIENTO / f"{nombre}_{REPRESENTACION}"


def leer_preprocesamiento(clave):
    """The preprocessing parameters saved next to the model (json)."""
    _, familia, _ = CATALOGO[clave]
    ruta = carpeta_de(familia) / "preprocesamiento.json"
    if not ruta.exists():
        raise ValueError(f"No trained models in {ruta.parent.name}/ "
                         f"(train first with REPRESENTACION={REPRESENTACION})")
    return json.loads(ruta.read_text(encoding="utf-8"))


def importar_script(nombre):
    """Import a training script (01, 02) as a module, to reuse ITS functions:
    if the features or the GAF change there, inference changes with them."""
    sys.path.insert(0, str(ENTRENAMIENTO))          # for 'import orientacion'
    ruta = ENTRENAMIENTO / nombre
    argv = sys.argv
    sys.argv = [str(ruta)]                          # the scripts read sys.argv[1]
    try:
        spec = importlib.util.spec_from_file_location("m_" + ruta.stem, ruta)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
    finally:
        sys.argv = argv
    return modulo


def softmax(z):
    z = np.asarray(z, dtype=np.float64) - np.max(z)
    e = np.exp(z)
    return e / e.sum()


class Motor:
    """One model loaded on the RPi, ready to classify windows."""

    def __init__(self):
        self.lock = threading.Lock()     # the worker predicts while the web may load
        self.info = None                 # what the page shows about the active model
        self._predecir = None

    def cargar(self, clave):
        """Load one of the six models. Returns its info, or raises ValueError."""
        if clave not in CATALOGO:
            raise ValueError(f"Unknown model '{clave}'")
        nombre, familia, archivo = CATALOGO[clave]
        pre = leer_preprocesamiento(clave)
        ruta = carpeta_de(familia) / archivo
        if not ruta.exists():
            raise ValueError(f"Missing {ruta.parent.name}/{ruta.name}: train it first")

        s01 = importar_script("01_clasificadores_clasicos.py")
        transformar = s01.transformar_ventana        # the same function as in training
        modo = pre["REPRESENTACION"]

        if familia == 'clasico':
            import joblib
            import pandas as pd
            pipe = joblib.load(ruta)
            clases = [str(c) for c in pipe.classes_]
            extraer = s01.extraer_caracteristicas

            def predecir(ventana_g):
                X = pd.DataFrame([extraer(transformar(ventana_g, modo))])
                if hasattr(pipe, "predict_proba") and getattr(
                        pipe.named_steps["modelo"], "probability", True):
                    p = pipe.predict_proba(X)[0]
                else:                    # SVC without probability=True: softmax of its scores
                    p = softmax(pipe.decision_function(X)[0])
                return p
        else:
            import tensorflow as tf
            from tensorflow import keras
            s02 = importar_script("02_clasificadores_deep.py")
            red = keras.models.load_model(ruta, compile=False)
            fn = tf.function(lambda x: red(x, training=False), reduce_retracing=True)
            clases = list(pre["clases"])
            limites = pre["limites_gaf"]
            media, desv = np.array(pre["media"]), np.array(pre["desv"])
            nombres = [t.name.split(":")[0] for t in red.inputs]

            def predecir(ventana_g):
                v = transformar(ventana_g, modo)
                entradas = {"imagen": s02.ventana_a_imagen(v, limites),
                            "secuencia": ((v - media) / desv).astype(np.float32)}
                if len(nombres) == 1:
                    x = next(e for k, e in entradas.items() if k in nombres[0])[None]
                else:
                    x = [entradas["imagen" if "imagen" in n else "secuencia"][None]
                         for n in nombres]
                return fn(x).numpy()[0]

        # First prediction outside the session: TensorFlow builds its graph now
        predecir(np.tile([1.0, 0.0, 0.0], (pre["TAM_VENTANA"], 1)).astype(np.float32))

        with self.lock:
            self._predecir = predecir
            self.clases = clases
            self.info = {
                'clave': clave, 'nombre': nombre, 'donde': 'rpi',
                'bytes': ruta.stat().st_size, 'representacion': modo,
                'clases': clases, 'tam_ventana': pre["TAM_VENTANA"],
                'paso': pre.get("PASO", pre["TAM_VENTANA"] // 2),
                'cargado': datetime.now().strftime("%H:%M:%S"),
            }
        print(f"Model loaded on the RPi: {nombre} ({modo}, {self.info['bytes']} bytes)")
        return self.info

    def predecir(self, ventana_g):
        """ventana_g: (N, 3) in g -> (class, confidence, ms)."""
        with self.lock:
            t0 = time.perf_counter()
            p = self._predecir(ventana_g)
            ms = (time.perf_counter() - t0) * 1000
            i = int(np.argmax(p))
            return self.clases[i], float(p[i]), ms


REPRESENTACIONES_BIN = {0: "cruda", 1: "alineada", 2: "invariante"}


def info_esp32(clave, payload=None):
    """What the page shows about a model sent to the ESP32. A real .bin
    (script 05) carries its own class list and representation in the header
    (ml_runtime.h), so those are the ones the ESP32 really uses. Otherwise
    (the fake --test payload) they come from the RPi training."""
    nombre, _, _ = CATALOGO[clave]
    if payload is not None and payload[:4] == b"TIC3" and len(payload) >= 164:
        n_clases, rep = payload[6], payload[7]
        clases = [payload[36 + 16 * i: 52 + 16 * i].split(b"\0")[0].decode()
                  for i in range(n_clases)]
        return {'clave': clave, 'nombre': nombre, 'donde': 'esp32',
                'representacion': REPRESENTACIONES_BIN.get(rep, "?"), 'clases': clases}
    pre = leer_preprocesamiento(clave)
    return {'clave': clave, 'nombre': nombre, 'donde': 'esp32',
            'representacion': pre["REPRESENTACION"], 'clases': clases_de(pre)}


def clases_de(pre):
    """The class order of the training. Models trained before 'clases' was
    saved in salidas_clasicos/preprocesamiento.json don't have it: then the
    order is the alphabetical one (what scikit-learn and LabelEncoder use)."""
    if "clases" in pre:
        return list(pre["clases"])
    otro = carpeta_de('deep') / "preprocesamiento.json"
    if otro.exists():
        return list(json.loads(otro.read_text(encoding="utf-8"))["clases"])
    return ["caminar", "correr", "saltar", "trotar"]


def payload_esp32(clave, prueba=False):
    """The bytes of the model exported for the ESP32 (sent with LOAD).
    With prueba=True (server started with --test), a missing file is replaced
    by a small fake payload, so the flow can be tested with esp_test.py."""
    ruta = MODELOS_ESP32 / f"{clave}.bin"
    if ruta.exists():
        return ruta.read_bytes()
    if prueba:
        return f"TEST MODEL {clave}".encode() * 8
    raise ValueError(f"Missing {ruta.relative_to(BASE_DIR.parent)}: "
                     "export the ESP32 models first (script 05)")


class InferenceFeed:
    """Consumer of one session: windows of the last 2 s, one every 1 s, are
    classified by a worker thread. on_result(clase, confianza, ms) is called
    from that thread."""

    def __init__(self, motor, on_result):
        info = motor.info
        self.motor = motor
        self.on_result = on_result
        self.tam = info['tam_ventana']
        self.paso = info['paso']
        self.buffer = deque(maxlen=self.tam)   # the last 2 s, in g
        self.nuevas = 0
        self.cola = queue.Queue(maxsize=2)    # if the model falls behind, old windows are dropped
        self.hilo = threading.Thread(target=self._trabajar, daemon=True)
        self.hilo.start()

    def add(self, sample):
        if sample.late:
            return                             # out of order: it belongs to the past
        self.buffer.append((sample.ax / G, sample.ay / G, sample.az / G))
        self.nuevas += 1
        if len(self.buffer) == self.tam and self.nuevas >= self.paso:
            self.nuevas = 0
            ventana = np.array(self.buffer, dtype=np.float32)
            try:
                self.cola.put_nowait(ventana)
            except queue.Full:
                print("WARNING: the model is slower than 1 prediction/s, a window was skipped")

    def _trabajar(self):
        while True:
            ventana = self.cola.get()
            if ventana is None:
                return
            try:
                self.on_result(*self.motor.predecir(ventana))
            except Exception as e:             # noqa: BLE001 - keep the session alive
                print(f"Inference error: {e}")

    def close(self, stats=None):
        """Finisher: stop the worker once the queued windows are done."""
        self.cola.put(None)
        self.hilo.join(timeout=5)


class PredictionLog:
    """CSV with every prediction of one inference session, plus counters."""

    COLUMNAS = ("timestamp", "t_s", "donde", "modelo", "clase", "confianza", "inferencia_ms")

    def __init__(self, folder, donde, clave):
        inicio = datetime.now()
        folder.mkdir(exist_ok=True)
        self.path = folder / f"inferencia_{inicio:%Y%m%d_%H%M%S}_{donde}_{clave}.csv"
        self.file = open(self.path, "w", newline="")
        self.writer = csv.writer(self.file)
        self.writer.writerow(self.COLUMNAS)
        self.t0 = time.monotonic()
        self.donde, self.clave = donde, clave
        self.lock = threading.Lock()
        self.n = self.bajas = 0
        self.suma_ms = self.max_ms = 0.0

    def registrar(self, clase, confianza, ms):
        """Save one prediction; returns the counters for the page."""
        with self.lock:
            self.n += 1
            self.bajas += confianza < UMBRAL_CONFIANZA
            self.suma_ms += ms
            self.max_ms = max(self.max_ms, ms)
            self.writer.writerow([datetime.now().isoformat(timespec="milliseconds"),
                                  round(time.monotonic() - self.t0, 3), self.donde,
                                  self.clave, clase, round(confianza, 4), round(ms, 3)])
            self.file.flush()
            return {'n': self.n, 'bajas': self.bajas,
                    'media_ms': self.suma_ms / self.n, 'max_ms': self.max_ms}

    def close(self, stats=None):
        with self.lock:
            self.file.close()
        print(f"Saved {self.path.parent.name}/{self.path.name} ({self.n} predictions)")
