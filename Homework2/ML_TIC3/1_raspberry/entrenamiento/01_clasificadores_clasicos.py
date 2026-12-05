"""
=====================================================================
 01 - CLASIFICADORES CLÁSICOS PARA ACELERACIÓN TRIAXIAL
=====================================================================
Template para alumnos. Pensado para ejecutarse en una Raspberry Pi.

¿QUÉ HACE ESTE SCRIPT?
  1. Carga un archivo CSV o JSON con columnas: ax, ay, az, label
  2. Corta la señal en VENTANAS de tamaño fijo (ej. 2 segundos)
  3. A cada ventana le calcula CARACTERÍSTICAS (media, desviación,
     energía, frecuencia dominante, etc.). Los modelos clásicos NO
     entienden la señal cruda: necesitan un vector de números.
  4. Entrena varios clasificadores: Naive Bayes, Random Forest,
     SVM, KNN y Árbol de Decisión.
  5. Divide las ventanas en ENTRENAMIENTO / VALIDACIÓN / TEST (70/15/15).
  6. Compara los modelos en validación (accuracy, precision, recall, F1),
     elige el mejor y mide su desempeño final en test.
  7. Guarda gráficos de métricas y los modelos entrenados.

FORMATO DE ENTRADA
  CSV:
      ax,ay,az,label
      0.12,-0.98,0.05,caminar
      ...
  JSON (cualquiera de estas dos formas):
      [{"ax":0.12,"ay":-0.98,"az":0.05,"label":"caminar"}, ...]
      {"data": [{"ax":..., "ay":..., "az":..., "label":...}, ...]}

  Si el archivo no existe, se generan datos SINTÉTICOS para probar.

CÓMO EJECUTAR
  python3 01_clasificadores_clasicos.py
  python3 01_clasificadores_clasicos.py mis_datos.csv

DEPENDENCIAS
  pip install numpy pandas scikit-learn matplotlib joblib
=====================================================================
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import joblib
import matplotlib
matplotlib.use("Agg")          # Sin pantalla: guarda gráficos como PNG (útil en Raspberry)
import matplotlib.pyplot as plt

from sklearn.base import clone
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.naive_bayes import GaussianNB
from sklearn.ensemble import RandomForestClassifier
from sklearn.svm import SVC
from sklearn.neighbors import KNeighborsClassifier
from sklearn.tree import DecisionTreeClassifier
from sklearn.metrics import (accuracy_score, f1_score, precision_score, recall_score,
                             classification_report, confusion_matrix,
                             ConfusionMatrixDisplay)

# Corrección de orientación (Tarea 2). La carpeta de este script se agrega al
# path para que el import funcione también cuando 04 o 05 cargan este archivo.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from orientacion import REPRESENTACION, transformar_ventana  # noqa: E402


# =====================================================================
# 1. CONFIGURACIÓN  ->  ¡Modifica estos valores para tus experimentos!
# =====================================================================
RUTA_DATOS = sys.argv[1] if len(sys.argv) > 1 else "datos_acelerometro.csv"

# Tarea 2: los datos se grabaron a 200 Hz. La ventana de 2 s y una predicción
# por segundo están fijadas por el enunciado:  N = fs * T = 200 * 2 = 400.
FS = 200              # Frecuencia de muestreo del acelerómetro [Hz]
TAM_VENTANA = 400     # Muestras por ventana (400 muestras a 200 Hz = 2 s)
PASO = 200            # Desplazamiento entre ventanas (200 = 1 s = 50 % de traslape)
PUREZA_MIN = 0.8      # Descarta ventanas donde la etiqueta mayoritaria < 80 %

# División de las ventanas (deben sumar 1.0):
#   - ENTRENAMIENTO: el modelo aprende con estos datos.
#   - VALIDACIÓN:    se usa para COMPARAR modelos y elegir el mejor.
#   - TEST (prueba): se usa UNA sola vez al final, para medir el
#                    desempeño real del modelo elegido.
PORC_TRAIN = 0.70
PORC_VAL = 0.15
PORC_TEST = 0.15
SEMILLA = 42          # Fija el azar para que los resultados sean repetibles

# Tarea 2 (RF6): además de la división al azar, evaluar POR SUJETO
# (leave-one-subject-out): se entrena con todas las personas menos una y se
# prueba con la que quedó fuera; se repite para cada persona.
EVALUAR_POR_SUJETO = True

# Una carpeta por representación, para comparar sin sobrescribir resultados
CARPETA_SALIDA = Path(f"salidas_clasicos_{REPRESENTACION}")


# =====================================================================
# 2. CARGA DE DATOS
# =====================================================================
# Nombres alternativos aceptados para cada columna (por si tu archivo
# usa otros nombres). Se renombran todos a: ax, ay, az, label
ALIAS_COLUMNAS = {
    "ax": ["ax", "acc_x", "accel_x", "x", "acc x"],
    "ay": ["ay", "acc_y", "accel_y", "y", "acc y"],
    "az": ["az", "acc_z", "accel_z", "z", "acc z"],
    "label": ["label", "etiqueta", "clase", "class", "actividad", "activity"],
}
# Columnas opcionales (Tarea 2): si existen se conservan, para cortar las
# ventanas sin mezclar sesiones y para evaluar por sujeto.
ALIAS_OPCIONALES = {
    "sujeto": ["sujeto", "subject", "persona"],
    "sesion": ["sesion", "session", "sesión"],
}


def normalizar_nombres(df):
    """Renombra las columnas del archivo a: ax, ay, az, label (+ sujeto, sesion)."""
    columnas_minus = {c.lower().strip(): c for c in df.columns}
    renombres = {}
    for nombre_final, alias in ALIAS_COLUMNAS.items():
        for a in alias:
            if a in columnas_minus:
                renombres[columnas_minus[a]] = nombre_final
                break
        else:
            raise ValueError(f"No encontré la columna '{nombre_final}'. "
                             f"Columnas del archivo: {list(df.columns)}")
    for nombre_final, alias in ALIAS_OPCIONALES.items():
        for a in alias:
            if a in columnas_minus:
                renombres[columnas_minus[a]] = nombre_final
                break
    df = df.rename(columns=renombres)
    if "sujeto" not in df.columns:
        df["sujeto"] = "S?"                      # un solo sujeto desconocido
    if "sesion" not in df.columns:
        df["sesion"] = df["sujeto"]              # sin sesiones: una por sujeto
    df["sujeto"] = df["sujeto"].astype(str)
    df["sesion"] = df["sesion"].astype(str)
    return df[["ax", "ay", "az", "label", "sujeto", "sesion"]]


def generar_datos_sinteticos(n_segmentos=60, seed=SEMILLA):
    """Crea datos falsos de 4 actividades para poder probar el código."""
    rng = np.random.default_rng(seed)
    # actividad: (frecuencia del movimiento [Hz], amplitud [g])
    actividades = {"quieto": (0.0, 0.02), "caminar": (2.0, 0.4),
                   "correr": (3.0, 1.2), "saltar": (1.2, 2.0)}
    filas = []
    for _ in range(n_segmentos):
        nombre = rng.choice(list(actividades))
        f, amp = actividades[nombre]
        n = rng.integers(5 * FS, 15 * FS)              # segmento de 5 a 15 s
        t = np.arange(n) / FS
        fase = rng.uniform(0, 2 * np.pi, 3)
        ax = amp * np.sin(2 * np.pi * f * t + fase[0])
        ay = -1 + amp * 0.7 * np.sin(2 * np.pi * f * t + fase[1])   # -1 g = gravedad
        az = amp * 0.5 * np.sin(2 * np.pi * 2 * f * t + fase[2])
        ruido = rng.normal(0, 0.05, (n, 3))
        datos = np.column_stack([ax, ay, az]) + ruido
        filas.append(pd.DataFrame({"ax": datos[:, 0], "ay": datos[:, 1],
                                   "az": datos[:, 2], "label": nombre}))
    return pd.concat(filas, ignore_index=True)


def cargar_datos(ruta):
    """Lee un CSV o JSON. Si no existe, usa datos sintéticos."""
    ruta = Path(ruta)
    if not ruta.exists():
        print(f"[AVISO] No existe '{ruta}'. Usando datos SINTÉTICOS de ejemplo.\n")
        return generar_datos_sinteticos()

    if ruta.suffix.lower() == ".csv":
        df = pd.read_csv(ruta)
    elif ruta.suffix.lower() == ".json":
        with open(ruta, encoding="utf-8") as f:
            contenido = json.load(f)
        if isinstance(contenido, dict):
            # Caso {"data": [ {...}, {...} ]}  o  {"ax": [...], "ay": [...], ...}
            lista = next((v for v in contenido.values()
                          if isinstance(v, list) and v and isinstance(v[0], dict)), None)
            df = pd.DataFrame(lista if lista is not None else contenido)
        else:
            df = pd.DataFrame(contenido)
    else:
        raise ValueError("Formato no soportado. Usa .csv o .json")

    df = normalizar_nombres(df).dropna()
    print(f"Datos cargados desde '{ruta}': {len(df)} muestras")
    return df


# =====================================================================
# 3. VENTANEO: cortar la señal continua en trozos
# =====================================================================
def crear_ventanas_con_sujetos(df, tam, paso):
    """
    Corta cada SESIÓN por separado (una ventana nunca mezcla dos sesiones ni
    dos personas) y devuelve también el sujeto de cada ventana:
      X (n, tam, 3), y (n,), sujetos (n,)
    """
    if "sesion" not in df.columns:               # datos sintéticos
        X, y = _ventanas_de(df, tam, paso)
        return X, y, np.array(["S?"] * len(y))
    Xs, ys, gs = [], [], []
    for (suj, _), parte in df.groupby(["sujeto", "sesion"], sort=False):
        if len(parte) < tam:
            continue
        X, y = _ventanas_de(parte, tam, paso)
        if len(y):
            Xs.append(X), ys.append(y), gs.append(np.array([suj] * len(y)))
    return np.concatenate(Xs), np.concatenate(ys), np.concatenate(gs)


def crear_ventanas(df, tam, paso):
    """Igual que crear_ventanas_con_sujetos, sin los sujetos (lo usa el script 05)."""
    X, y, _ = crear_ventanas_con_sujetos(df, tam, paso)
    return X, y


def _ventanas_de(df, tam, paso):
    """
    Devuelve:
      X -> arreglo (n_ventanas, tam, 3)   cada ventana ya transformada según
                                          REPRESENTACION (ver orientacion.py)
      y -> arreglo (n_ventanas,)          etiqueta mayoritaria de la ventana
    """
    senal = df[["ax", "ay", "az"]].to_numpy(dtype=np.float32)
    etiquetas = df["label"].astype(str).to_numpy()

    X, y = [], []
    for ini in range(0, len(df) - tam + 1, paso):
        valores, cuentas = np.unique(etiquetas[ini:ini + tam], return_counts=True)
        if cuentas.max() / tam < PUREZA_MIN:
            continue                        # ventana con mezcla de actividades
        X.append(transformar_ventana(senal[ini:ini + tam]))
        y.append(valores[cuentas.argmax()])
    if not X:
        return np.empty((0, tam, 3), np.float32), np.array([])
    return np.stack(X), np.array(y)


# =====================================================================
# 4. EXTRACCIÓN DE CARACTERÍSTICAS (feature engineering)
# =====================================================================
def extraer_caracteristicas(ventana):
    """
    Convierte UNA ventana (tam, 3) en un diccionario de características.
    Se calculan para cada eje (x, y, z) y para la magnitud total.
    ¡Los alumnos pueden agregar o quitar características aquí!
    """
    magnitud = np.linalg.norm(ventana, axis=1)          # sqrt(ax²+ay²+az²)
    canales = {"x": ventana[:, 0], "y": ventana[:, 1],
               "z": ventana[:, 2], "mag": magnitud}

    c = {}
    for nombre, s in canales.items():
        # --- Dominio del tiempo ---
        c[f"{nombre}_media"] = s.mean()
        c[f"{nombre}_std"] = s.std()
        c[f"{nombre}_min"] = s.min()
        c[f"{nombre}_max"] = s.max()
        c[f"{nombre}_rango"] = s.max() - s.min()
        c[f"{nombre}_rms"] = np.sqrt(np.mean(s ** 2))
        # --- Dominio de la frecuencia (FFT) ---
        espectro = np.abs(np.fft.rfft(s - s.mean()))
        frecuencias = np.fft.rfftfreq(len(s), d=1 / FS)
        c[f"{nombre}_frec_dom"] = frecuencias[espectro.argmax()]
        c[f"{nombre}_energia"] = np.sum(espectro ** 2) / len(s)

    # --- Correlación entre ejes ---
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.nan_to_num(np.corrcoef(ventana.T))
    c["corr_xy"], c["corr_xz"], c["corr_yz"] = corr[0, 1], corr[0, 2], corr[1, 2]
    return c


def tabla_caracteristicas(X_ventanas):
    """Aplica extraer_caracteristicas a todas las ventanas -> DataFrame."""
    return pd.DataFrame([extraer_caracteristicas(v) for v in X_ventanas])


# =====================================================================
# 5. MODELOS A COMPARAR
# =====================================================================
# Cada modelo va dentro de un Pipeline con StandardScaler: así la
# normalización queda guardada junto al modelo y se aplica sola al predecir.
# Comenta/descomenta modelos o cambia sus hiperparámetros.
MODELOS = {
    "Naive Bayes": GaussianNB(),
    "Random Forest": RandomForestClassifier(n_estimators=100, max_depth=None,
                                            n_jobs=-1, random_state=SEMILLA),
    # probability=True: además de la clase, da probabilidades (la "confianza"
    # que muestra la GUI en inferencia). Entrena un poco más lento.
    "SVM (RBF)": SVC(kernel="rbf", C=10, gamma="scale", probability=True,
                     random_state=SEMILLA),
    "KNN (k=5)": KNeighborsClassifier(n_neighbors=5),
    "Arbol de Decision": DecisionTreeClassifier(max_depth=10, random_state=SEMILLA),
}


def calcular_metricas(y_real, y_pred, sufijo):
    """
    Métricas de clasificación (promedio 'macro' = todas las clases pesan igual):
      accuracy : % de ventanas bien clasificadas
      precision: de lo que el modelo dijo que era clase X, cuánto era X
      recall   : de todo lo que realmente era X, cuánto encontró el modelo
      f1       : equilibrio entre precision y recall (la métrica principal)
    """
    return {
        f"accuracy_{sufijo}": accuracy_score(y_real, y_pred),
        f"precision_{sufijo}": precision_score(y_real, y_pred, average="macro", zero_division=0),
        f"recall_{sufijo}": recall_score(y_real, y_pred, average="macro", zero_division=0),
        f"f1_{sufijo}": f1_score(y_real, y_pred, average="macro", zero_division=0),
    }


def evaluar_modelos(X_train, X_val, y_train, y_val):
    """Entrena cada modelo con TRAIN y lo compara en VALIDACIÓN."""
    resultados = []
    entrenados = {}
    for nombre, modelo in MODELOS.items():
        pipe = Pipeline([("escalador", StandardScaler()), ("modelo", modelo)])

        t0 = time.perf_counter()
        pipe.fit(X_train, y_train)
        t_entrenar = time.perf_counter() - t0

        t0 = time.perf_counter()
        y_pred_val = pipe.predict(X_val)
        t_predecir_ms = (time.perf_counter() - t0) / len(X_val) * 1000

        fila = {"modelo": nombre}
        fila.update(calcular_metricas(y_train, pipe.predict(X_train), "train"))
        fila.update(calcular_metricas(y_val, y_pred_val, "val"))
        fila.update({"t_entrenamiento_s": t_entrenar,
                     "t_inferencia_ms_por_ventana": t_predecir_ms})
        resultados.append(fila)
        entrenados[nombre] = pipe
        print(f"  {nombre:<20} F1 train={fila['f1_train']:.3f}  "
              f"F1 val={fila['f1_val']:.3f}  ({t_entrenar:.2f} s)")

    # Se ordena por F1 en VALIDACIÓN (nunca elegir el modelo mirando el test)
    tabla = pd.DataFrame(resultados).sort_values("f1_val", ascending=False)
    return tabla, entrenados


def evaluar_por_sujeto(X, y, sujetos):
    """
    Leave-one-subject-out: para cada persona s, entrena cada modelo con las
    DEMÁS personas y lo prueba con s. Así ninguna ventana de prueba se parece
    a una de entrenamiento (no hay fuga por traslape) y se mide cómo
    funciona el modelo con alguien que nunca vio.
    El escalador se ajusta dentro de cada ronda, solo con el entrenamiento.
    Devuelve:
      f1_sujetos  DataFrame modelo x sujeto con el F1 de cada ronda (+ media)
      agrupado    {modelo: (y_real, y_pred)} con las predicciones de todas
                  las rondas juntas (para métricas globales y matriz de confusión)
    """
    personas = np.unique(sujetos)
    f1s = {nombre: {} for nombre in MODELOS}
    agrupado = {nombre: ([], []) for nombre in MODELOS}
    for s in personas:
        te = sujetos == s
        print(f"  Prueba con {s} ({te.sum()} ventanas), entrenando con el resto...")
        for nombre, modelo in MODELOS.items():
            # clone(): un modelo NUEVO; no se toca el que se guarda al final
            pipe = Pipeline([("escalador", StandardScaler()), ("modelo", clone(modelo))])
            pipe.fit(X[~te], y[~te])
            pred = pipe.predict(X[te])
            # F1 macro de esta persona, solo con las clases que ella grabó
            f1s[nombre][s] = f1_score(y[te], pred, average="macro",
                                      labels=np.unique(y[te]), zero_division=0)
            agrupado[nombre][0].append(y[te])
            agrupado[nombre][1].append(pred)
    tabla = pd.DataFrame(f1s).T
    tabla["media"] = tabla.mean(axis=1)
    agrupado = {n: (np.concatenate(a), np.concatenate(b)) for n, (a, b) in agrupado.items()}
    return tabla, agrupado


def graficar_matriz_confusion_pred(y_real, y_pred, nombre, ruta, titulo):
    """Matriz de confusión a partir de etiquetas reales y predichas."""
    clases = np.unique(np.concatenate([y_real, y_pred]))
    cm = confusion_matrix(y_real, y_pred, labels=clases)
    fig, ax = plt.subplots(figsize=(6, 5))
    ConfusionMatrixDisplay(cm, display_labels=clases).plot(ax=ax, cmap="Blues", colorbar=False)
    ax.set_title(f"{titulo} - {nombre}")
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)


# =====================================================================
# 6. GRÁFICOS
# =====================================================================
def graficar_matriz_confusion(modelo, X_test, y_test, nombre, ruta):
    clases = modelo.classes_
    cm = confusion_matrix(y_test, modelo.predict(X_test), labels=clases)
    fig, ax = plt.subplots(figsize=(6, 5))
    ConfusionMatrixDisplay(cm, display_labels=clases).plot(ax=ax, cmap="Blues", colorbar=False)
    ax.set_title(f"Matriz de confusión - {nombre}")
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)


def graficar_metricas(tabla, ruta):
    """
    Barras agrupadas: accuracy, precision, recall y F1 de cada modelo en
    VALIDACIÓN, más una comparación de F1 en train vs validación.
    Si F1 train es mucho mayor que F1 val -> el modelo está sobreajustando.
    """
    metricas = ["accuracy_val", "precision_val", "recall_val", "f1_val"]
    etiquetas = ["Accuracy", "Precision", "Recall", "F1"]
    modelos = tabla["modelo"].tolist()
    x = np.arange(len(modelos))
    ancho = 0.2

    fig, axes = plt.subplots(1, 2, figsize=(14, 5), gridspec_kw={"width_ratios": [2, 1]})

    # --- Panel 1: todas las métricas en validación ---
    ax = axes[0]
    for i, (m, et) in enumerate(zip(metricas, etiquetas)):
        barras = ax.bar(x + (i - 1.5) * ancho, tabla[m], ancho, label=et)
        if m == "f1_val":                       # escribe el valor sobre las barras de F1
            ax.bar_label(barras, fmt="%.2f", fontsize=8, padding=2)
    ax.set_xticks(x, modelos, rotation=20, ha="right")
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("valor (1 = perfecto)")
    ax.set_title("Métricas por modelo (validación)")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.22), fontsize=9)
    ax.grid(axis="y", alpha=0.3)

    # --- Panel 2: F1 train vs validación (detecta sobreajuste) ---
    ax = axes[1]
    ax.barh(x - 0.2, tabla["f1_train"], 0.4, label="F1 train")
    ax.barh(x + 0.2, tabla["f1_val"], 0.4, label="F1 validación")
    ax.set_yticks(x, modelos)
    ax.invert_yaxis()
    ax.set_xlim(0, 1.05)
    ax.set_title("F1: entrenamiento vs validación")
    ax.legend(ncol=2, loc="upper center", bbox_to_anchor=(0.5, -0.12), fontsize=9)
    ax.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)


def graficar_f1_por_clase(modelo, X_test, y_test, nombre, ruta):
    """F1 de cada clase en TEST: muestra qué actividades cuestan más."""
    reporte = classification_report(y_test, modelo.predict(X_test),
                                    output_dict=True, zero_division=0)
    clases = [c for c in modelo.classes_]
    f1s = [reporte[c]["f1-score"] for c in clases]
    fig, ax = plt.subplots(figsize=(7, 4))
    barras = ax.bar(clases, f1s)
    ax.bar_label(barras, fmt="%.2f", padding=2)
    ax.axhline(reporte["macro avg"]["f1-score"], color="gray", ls="--",
               label=f"F1 macro = {reporte['macro avg']['f1-score']:.2f}")
    ax.set_ylim(0, 1.1)
    ax.set_ylabel("F1-score")
    ax.set_title(f"F1 por clase en TEST - {nombre}")
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)


def graficar_importancia(rf_pipe, nombres_features, ruta, top=15):
    """Random Forest permite ver qué características son más útiles."""
    importancias = rf_pipe.named_steps["modelo"].feature_importances_
    orden = np.argsort(importancias)[::-1][:top]
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.barh([nombres_features[i] for i in orden][::-1], importancias[orden][::-1])
    ax.set_title("Random Forest - características más importantes")
    fig.tight_layout()
    fig.savefig(ruta, dpi=120)
    plt.close(fig)


# =====================================================================
# 7. PREDICCIÓN CON UN MODELO GUARDADO (ejemplo de uso en tiempo real)
# =====================================================================
def predecir_ventana(ruta_modelo, ventana):
    """
    Ejemplo de cómo usar el modelo guardado con datos nuevos del sensor.
    ventana: arreglo (TAM_VENTANA, 3) con ax, ay, az CRUDOS en g.
    Se le aplica la MISMA transformación de orientación que en el entrenamiento.
    """
    modelo = joblib.load(ruta_modelo)
    ventana = transformar_ventana(np.asarray(ventana))
    features = pd.DataFrame([extraer_caracteristicas(ventana)])
    return modelo.predict(features)[0]


# =====================================================================
# 8. PROGRAMA PRINCIPAL
# =====================================================================
def main():
    CARPETA_SALIDA.mkdir(exist_ok=True)

    # --- 1) Datos ---
    df = cargar_datos(RUTA_DATOS)
    print("Muestras por clase:\n", df["label"].value_counts(), "\n")

    # --- 2) Ventanas ---
    X_ventanas, y, sujetos = crear_ventanas_con_sujetos(df, TAM_VENTANA, PASO)
    print(f"Ventanas creadas: {len(X_ventanas)} de {TAM_VENTANA} muestras "
          f"({TAM_VENTANA / FS:.1f} s cada una) | representación: {REPRESENTACION}")

    # --- 3) Características ---
    X = tabla_caracteristicas(X_ventanas)
    print(f"Características por ventana: {X.shape[1]}\n")

    # --- 4) División entrenamiento / validación / test ---
    assert abs(PORC_TRAIN + PORC_VAL + PORC_TEST - 1) < 1e-6, "Los % deben sumar 1"
    # stratify mantiene la proporción de clases en los tres conjuntos.
    # Paso A: separar el TEST.  Paso B: del resto, separar VALIDACIÓN.
    # OJO: con traslape entre ventanas, ventanas vecinas son parecidas y
    # el resultado puede ser optimista. Lo ideal es separar por sesión/persona.
    X_resto, X_test, y_resto, y_test = train_test_split(
        X, y, test_size=PORC_TEST, stratify=y, random_state=SEMILLA)
    X_train, X_val, y_train, y_val = train_test_split(
        X_resto, y_resto, test_size=PORC_VAL / (PORC_TRAIN + PORC_VAL),
        stratify=y_resto, random_state=SEMILLA)
    print(f"Ventanas -> train={len(X_train)}  val={len(X_val)}  test={len(X_test)}\n")

    # --- 5) Entrenar y comparar en VALIDACIÓN ---
    print("Entrenando modelos...")
    tabla, entrenados = evaluar_modelos(X_train, X_val, y_train, y_val)
    print("\n=== RESUMEN EN VALIDACIÓN (ordenado por F1) ===")
    columnas = ["modelo", "accuracy_val", "precision_val", "recall_val", "f1_val",
                "f1_train", "t_entrenamiento_s", "t_inferencia_ms_por_ventana"]
    print(tabla[columnas].to_string(index=False, float_format="%.4f"))
    graficar_metricas(tabla, CARPETA_SALIDA / "metricas_modelos.png")

    # --- 6) Evaluación FINAL en TEST (una sola vez, todos los modelos) ---
    for nombre, pipe in entrenados.items():
        m = calcular_metricas(y_test, pipe.predict(X_test), "test")
        for k, v in m.items():
            tabla.loc[tabla["modelo"] == nombre, k] = v
    tabla.to_csv(CARPETA_SALIDA / "comparacion_modelos.csv", index=False)

    mejor_nombre = tabla.iloc[0]["modelo"]
    mejor = entrenados[mejor_nombre]
    fila = tabla.iloc[0]
    print(f"\nMejor modelo (según validación): {mejor_nombre}")
    print(f"Resultado en TEST -> accuracy={fila['accuracy_test']:.3f}  "
          f"F1={fila['f1_test']:.3f}\n")
    print(classification_report(y_test, mejor.predict(X_test), zero_division=0))

    graficar_matriz_confusion(mejor, X_test, y_test, mejor_nombre,
                              CARPETA_SALIDA / "matriz_confusion_mejor.png")
    graficar_f1_por_clase(mejor, X_test, y_test, mejor_nombre,
                          CARPETA_SALIDA / "f1_por_clase_mejor.png")
    graficar_importancia(entrenados["Random Forest"], list(X.columns),
                         CARPETA_SALIDA / "importancia_random_forest.png")

    # --- 6b) Evaluación POR SUJETO (RF6) ---
    n_personas = len(np.unique(sujetos))
    if EVALUAR_POR_SUJETO and n_personas >= 2:
        print(f"\n=== EVALUACIÓN POR SUJETO ({n_personas} personas, leave-one-subject-out) ===")
        f1_sujetos, agrupado = evaluar_por_sujeto(X, y, sujetos)
        f1_sujetos.to_csv(CARPETA_SALIDA / "f1_por_sujeto.csv", float_format="%.4f")
        print("\nF1 de cada persona cuando queda fuera del entrenamiento:")
        print(f1_sujetos.to_string(float_format="%.3f"))
        for nombre, (y_real, y_pred) in agrupado.items():
            m = calcular_metricas(y_real, y_pred, "sujeto")       # todas las rondas juntas
            m["f1_sujeto_media"] = f1_sujetos.loc[nombre, "media"]
            for k, v in m.items():
                tabla.loc[tabla["modelo"] == nombre, k] = v
            graficar_matriz_confusion_pred(
                y_real, y_pred, nombre,
                CARPETA_SALIDA / f"matriz_confusion_por_sujeto_{nombre.split()[0].lower()}.png",
                "Matriz de confusión POR SUJETO")
        tabla.to_csv(CARPETA_SALIDA / "comparacion_modelos.csv", index=False)
        print("\n=== AL AZAR vs POR SUJETO (F1 macro) ===")
        print(tabla[["modelo", "f1_test", "f1_sujeto", "f1_sujeto_media"]]
              .rename(columns={"f1_test": "F1 al azar (test)",
                               "f1_sujeto": "F1 por sujeto (global)",
                               "f1_sujeto_media": "F1 por sujeto (media)"})
              .to_string(index=False, float_format="%.3f"))
    elif EVALUAR_POR_SUJETO:
        print("\n[AVISO] Hay una sola persona en los datos: no se puede evaluar por sujeto.")

    # --- 7) Guardar modelos ---
    for nombre, pipe in entrenados.items():
        joblib.dump(pipe, CARPETA_SALIDA / f"modelo_{nombre.split()[0].lower()}.joblib")
    ruta_mejor = CARPETA_SALIDA / "mejor_modelo.joblib"
    joblib.dump(mejor, ruta_mejor)
    # Parámetros que la inferencia debe repetir exactamente
    config = {"FS": FS, "TAM_VENTANA": TAM_VENTANA, "PASO": PASO,
              "REPRESENTACION": REPRESENTACION, "caracteristicas": list(X.columns),
              "clases": [str(c) for c in mejor.classes_]}
    with open(CARPETA_SALIDA / "preprocesamiento.json", "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
    print(f"Modelos y gráficos guardados en '{CARPETA_SALIDA}/'")

    # --- 8) Prueba de predicción con una ventana CRUDA (como llegaría del sensor) ---
    cruda = df[["ax", "ay", "az"]].to_numpy(dtype=np.float32)[:TAM_VENTANA]
    pred = predecir_ventana(ruta_mejor, cruda)
    print(f"\nEjemplo: la primera ventana se predice como '{pred}' "
          f"(real: '{df['label'].iloc[0]}')")


if __name__ == "__main__":
    main()
