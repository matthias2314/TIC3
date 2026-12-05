"""
preparar_dataset.py - Junta todas las grabaciones en UN archivo con el formato
de los scripts de entrenamiento.

Entrada: una carpeta (se revisan también sus subcarpetas) con grabaciones en
cualquiera de estos dos formatos:

  A) Formato de nuestro servidor (Tarea 1 + selector de actividad):
       session_..._<label>_<sujeto>.csv    muestras (t_s, ax, ay, az en m/s^2, ...)
       session_..._<label>_<sujeto>.json   config + label + sujeto + estadísticas

  B) Formato "CSV simple" (p. ej. los datos de otros grupos):
       cualquier otro .csv con columnas  timestamp, sujeto, ax, ay, az, label
       timestamp en ms y aceleración en g (si parece estar en m/s^2, se convierte)

Salida:
  ML_TIC3/datos/mis_datos.csv con columnas
  timestamp_ms, sujeto, sesion, ax, ay, az, label        (aceleración en g)
  a FS_OBJETIVO Hz.

La ORIENTACIÓN del sensor NO se corrige aquí: se corrige ventana por ventana en
los scripts de entrenamiento (orientacion.py), igual que se hará en inferencia.

Uso:
  python preparar_dataset.py                              # TCP_server/sensores/
  python preparar_dataset.py TCP_server/sensores_test prueba.csv   # probar con esp_test.py
                                                                  # sin pisar el dataset real
"""

import json
import sys
from pathlib import Path

import pandas as pd

CARPETA_SESIONES = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else Path("TCP_server/sensores")
)
RUTA_SALIDA = (
    Path(sys.argv[2])
    if len(sys.argv) > 2
    else Path("ML_TIC3/datos/mis_datos.csv")
)
if RUTA_SALIDA.is_dir():
    RUTA_SALIDA = RUTA_SALIDA / "mis_datos.csv"

G = 9.80665  # [m/s^2] por cada g
RECORTE_S = 2.0  # Segundos que se descartan al inicio y al final de cada sesión
# Frecuencia de salida [Hz]. Grabamos a 200 Hz y los scripts de entrenamiento
# están configurados a 200 Hz (ventana de 2 s = 400 muestras).
# Si alguna grabación viene a una fs mayor y múltiplo (400, 800...), se promedia.
# None = no submuestrear (dejar la fs con que se grabó).
FS_OBJETIVO = 200
COLUMNAS_SALIDA = ["timestamp_ms", "sujeto", "sesion", "ax", "ay", "az", "label"]

# Clases que entran al dataset (las 4 obligatorias del enunciado). "quieto" es
# opcional y no lo grabamos: solo lo tenían 2 de 4 personas (~80 s), muy por
# debajo de 3 min/persona, y las redes no aprendían a reconocerlo.
# None = aceptar cualquier clase.
CLASES = {"caminar", "trotar", "correr", "saltar"}

# "stopped" = se apretó Stop: los datos hasta ese momento son válidos.
# "failed" / "interrupted" vienen de un error o de una conexión perdida.
RESULTADOS_VALIDOS = {"completed", "stopped"}
UMBRAL_MOVIMIENTO_G = 0.05  # std mínima [g] para considerar que hubo movimiento
EJES = ["ax", "ay", "az"]


# ---------------------------------------------------------------------------
# PASO 1: encontrar las grabaciones (en la carpeta y sus subcarpetas)
# ---------------------------------------------------------------------------
def listar_grabaciones(carpeta):
    """
    Devuelve (jsons, csvs_simples):
      jsons         los session_*.json (formato A)
      csvs_simples  los demás .csv que no son el CSV de una sesión (formato B)
    """
    if not carpeta.is_dir():
        sys.exit(f"ERROR: la carpeta '{carpeta}' no existe.")
    jsons = sorted(carpeta.rglob("session_*.json"))
    csvs = sorted(r for r in carpeta.rglob("*.csv") if not r.name.startswith("session_"))
    if not jsons and not csvs:
        sys.exit(f"ERROR: no hay grabaciones en '{carpeta}'.")
    return jsons, csvs


# ---------------------------------------------------------------------------
# PASO 2A: leer una sesión de NUESTRO servidor (.json + .csv)
# ---------------------------------------------------------------------------
def leer_metadatos(ruta_json):
    """
    Devuelve un dict con: label, sujeto, fs, csv (ruta al CSV de la sesión),
    o None si la sesión no sirve (por ejemplo, no tiene label).
    """
    with open(ruta_json, encoding="utf-8") as f:
        info = json.load(f)

    # Sesiones antiguas (sin label o sujeto) no sirven para clasificar
    if not info.get("label") or not info.get("sujeto"):
        print(f"  AVISO: {ruta_json.name} no tiene label/sujeto -> se omite")
        return None

    ruta_csv = ruta_json.parent / info["csv_file"]
    if not ruta_csv.exists():
        print(f"  AVISO: {ruta_json.name}: no existe {ruta_csv.name} -> se omite")
        return None

    resultado = info.get("stats", {}).get("result")
    if resultado not in RESULTADOS_VALIDOS:
        print(f"  AVISO: {ruta_json.name} terminó con result={resultado!r} -> se omite")
        return None

    return {
        "label": normalizar_label(info["label"]),
        "sujeto": str(info["sujeto"]),
        "fs": float(info["config"]["rate_hz"]),
        "csv": ruta_csv,
        "sesion": ruta_json.stem,  # nombre del archivo sin extensión
    }


def leer_muestras(ruta_csv):
    """Devuelve un DataFrame solo con t_s, ax, ay, az (aceleración en m/s^2)."""
    # En UDP, una muestra atrasada (late = 1) se escribe cuando llega, fuera de
    # orden. Las ventanas de los clasificadores asumen orden temporal: ordenar.
    return pd.read_csv(ruta_csv, usecols=["t_s", *EJES]).sort_values(
        "t_s", ignore_index=True
    )


def leer_sesion_servidor(ruta_json):
    """Formato A -> (meta, df con t_s y ax, ay, az en g), o None si no sirve."""
    meta = leer_metadatos(ruta_json)
    if meta is None:
        return None
    df = a_g(leer_muestras(meta["csv"]))
    return meta, df


# ---------------------------------------------------------------------------
# PASO 2B: leer un CSV simple (timestamp, sujeto, ax, ay, az, label)
# ---------------------------------------------------------------------------
COLUMNAS_SIMPLE = {"timestamp", "sujeto", "ax", "ay", "az", "label"}


def leer_csv_simple(ruta):
    """
    Formato B -> (meta, df con t_s y ax, ay, az en g), o None si no sirve.
    Un archivo = una sesión: debe tener un solo sujeto y un solo label.
    """
    df = pd.read_csv(ruta)
    df.columns = [c.strip().lower() for c in df.columns]
    faltan = COLUMNAS_SIMPLE - set(df.columns)
    if faltan:
        print(f"  AVISO: {ruta.name}: faltan columnas {sorted(faltan)} -> se omite")
        return None
    if df["sujeto"].nunique() != 1 or df["label"].nunique() != 1:
        print(f"  AVISO: {ruta.name}: tiene más de un sujeto o label -> se omite")
        return None

    df = df.sort_values("timestamp", ignore_index=True)
    df["t_s"] = df["timestamp"] / 1000.0                 # ms -> s
    dt = df["t_s"].diff().median()                       # periodo típico [s]
    if not dt or dt <= 0:
        print(f"  AVISO: {ruta.name}: no se puede calcular la frecuencia -> se omite")
        return None
    fs = round(1.0 / dt)

    # Unidades: en reposo |a| ≈ 1 g (≈ 9.8 m/s^2). Si el promedio de |a| es
    # mayor que 3, el archivo está en m/s^2: se pasa a g.
    magnitud = (df[EJES] ** 2).sum(axis=1) ** 0.5
    if magnitud.mean() > 3:
        print(f"  AVISO: {ruta.name} parece estar en m/s^2 -> se convierte a g")
        df = a_g(df)

    meta = {
        "label": normalizar_label(df["label"].iloc[0]),
        "sujeto": str(df["sujeto"].iloc[0]),
        "fs": float(fs),
        "csv": ruta,
        "sesion": ruta.stem,
    }
    return meta, df[["t_s", *EJES]]


def normalizar_label(label):
    """'Caminar ' -> 'caminar': mismas clases aunque cada grupo escriba distinto."""
    return str(label).strip().lower()


# ---------------------------------------------------------------------------
# PASO 4: limpiar
# ---------------------------------------------------------------------------
def recortar(df, segundos):
    """Elimina los primeros y los últimos `segundos` de la sesión (usar t_s)."""
    t_ini = df["t_s"].min()
    t_fin = df["t_s"].max()
    mascara = (df["t_s"] >= t_ini + segundos) & (df["t_s"] <= t_fin - segundos)
    recortado = df[mascara].reset_index(drop=True)
    if recortado.empty:
        print(
            f"  AVISO: la sesión dura {t_fin - t_ini:.1f} s, "
            f"menos que 2 x {segundos} s de recorte -> queda vacía"
        )
    return recortado


def submuestrear(df, fs, fs_obj):
    """
    Baja la frecuencia de fs a fs_obj promediando bloques de M = fs / fs_obj
    muestras:   x_k = (1/M) * suma(x[k*M .. k*M + M - 1])

    ¿Por qué promediar y no tomar 1 de cada M muestras? El promedio es un filtro
    pasa-bajos: elimina lo que está sobre fs_obj / 2 ANTES de bajar la frecuencia.
    Sin él, esas frecuencias se "doblarían" sobre las bajas (aliasing).

    Los bloques se forman por TIEMPO (t_s), no por número de fila: así una
    muestra perdida no corre todos los bloques siguientes. Un bloque con menos
    de la mitad de sus muestras (hueco o borde) se descarta.
    """
    if fs_obj is None or fs_obj == fs:
        return df
    m = fs / fs_obj
    if m < 1 or abs(m - round(m)) > 1e-9:
        sys.exit(
            f"ERROR: no se puede pasar de {fs:g} Hz a {fs_obj:g} Hz: "
            f"fs / FS_OBJETIVO = {m:g} debe ser un entero >= 1."
        )
    m = round(m)

    # Número de bloque de cada muestra: cada bloque dura 1 / fs_obj segundos.
    # El 1e-6 evita que el redondeo de t_s mande una muestra al bloque anterior.
    t_rel = df["t_s"] - df["t_s"].min()
    bloque = (t_rel * fs_obj + 1e-6).astype(int)

    grupos = df.groupby(bloque)
    promedio = grupos[["t_s", *EJES]].mean()
    completos = grupos.size() >= m / 2
    return promedio[completos].reset_index(drop=True)


def a_g(df):
    """Convierte ax, ay, az de m/s^2 a g."""
    df = df.copy()
    df[EJES] = df[EJES] / G
    return df


# ---------------------------------------------------------------------------
# OPCIONAL: revisar las etiquetas de los ejes
# ---------------------------------------------------------------------------
def revisar_eje(df, label, sesion):
    """Para eje_x / eje_y / eje_z: avisa si el eje con más variación no coincide."""
    if not label.startswith("eje_"):
        return
    std = df[EJES].std()  # desviación estándar (no máximo: gravedad)
    if std.max() < UMBRAL_MOVIMIENTO_G:
        print(
            f"  AVISO: {sesion} dice '{label}' pero no hay movimiento "
            f"(std máxima {std.max():.3f} g < {UMBRAL_MOVIMIENTO_G} g)"
        )
        return
    dominante = std.idxmax()[1]  # "ax" -> "x"
    esperado = label.split("_")[1]
    if dominante != esperado:
        print(
            f"  AVISO: {sesion} dice '{label}' pero el eje con más variación es "
            f"'{dominante}' (std x={std['ax']:.3f}, y={std['ay']:.3f}, "
            f"z={std['az']:.3f} g)"
        )


# ---------------------------------------------------------------------------
# PASO 5: armar el dataset
# ---------------------------------------------------------------------------
def main():
    partes = []
    frecuencias = set()

    print(f"Leyendo grabaciones de {CARPETA_SESIONES}/ (y subcarpetas)")
    jsons, csvs_simples = listar_grabaciones(CARPETA_SESIONES)
    print(f"  formato servidor: {len(jsons)} sesiones | CSV simple: {len(csvs_simples)} archivos")
    lecturas = ([lambda r=r: leer_sesion_servidor(r) for r in jsons]
                + [lambda r=r: leer_csv_simple(r) for r in csvs_simples])

    for leer in lecturas:
        resultado = leer()
        if resultado is None:
            continue
        meta, df = resultado
        if CLASES is not None and meta["label"] not in CLASES:
            print(f"  (se omite {meta['sesion']}: clase '{meta['label']}' no está en CLASES)")
            continue

        df = recortar(df, RECORTE_S)
        if df.empty:
            continue
        df = submuestrear(df, meta["fs"], FS_OBJETIVO)
        fs_salida = FS_OBJETIVO or meta["fs"]

        # Columnas que faltan del formato de salida.
        # timestamp_ms parte en 0 al inicio de la parte recortada de cada sesión.
        df["timestamp_ms"] = (df["t_s"] - df["t_s"].min()) * 1000.0
        df["sujeto"] = meta["sujeto"]
        df["label"] = meta["label"]
        df["sesion"] = meta["sesion"]

        revisar_eje(df, meta["label"], meta["sesion"])

        frecuencias.add(fs_salida)
        partes.append(df)

    if not partes:
        sys.exit("ERROR: ninguna sesión válida; no se generó el dataset.")

    if len(frecuencias) > 1:
        sys.exit(
            f"ERROR: las sesiones usan frecuencias distintas {sorted(frecuencias)} Hz. "
            "Una ventana de N muestras dura N / fs segundos, así que no serían "
            "comparables. Usa FS_OBJETIVO o separa las sesiones por fs."
        )
    fs = frecuencias.pop()

    dataset = pd.concat(partes, ignore_index=True)
    RUTA_SALIDA.parent.mkdir(parents=True, exist_ok=True)
    dataset[COLUMNAS_SALIDA].to_csv(RUTA_SALIDA, index=False, float_format="%.4f")

    # Resumen para revisar el balance de clases
    print(f"\nDataset guardado en {RUTA_SALIDA}")
    print(
        f"  fs = {fs:g} Hz | sesiones = {len(partes)} | "
        f"muestras = {len(dataset)} ({len(dataset) / fs:.1f} s)"
    )
    print("\nSegundos de datos por label y sujeto:")
    tabla = (dataset.groupby(["label", "sujeto"]).size() / fs).unstack(fill_value=0)
    tabla["TOTAL"] = tabla.sum(axis=1)
    print(tabla.round(1).to_string())
    print("\nSesiones por label:")
    print(dataset.groupby("label")["sesion"].nunique().to_string())


if __name__ == "__main__":
    main()
