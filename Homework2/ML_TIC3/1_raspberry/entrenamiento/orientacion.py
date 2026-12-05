"""
orientacion.py - Corrige la orientación del sensor, VENTANA POR VENTANA.

Problema: cada persona montó el BMI270 con una orientación distinta
(p. ej. S01 tiene la gravedad en +x y S02 en +y). Un modelo entrenado con
una orientación se confunde con otra.

Se aplica a cada ventana de 2 s, ANTES de calcular características (01) o
imágenes/secuencias (02). Como solo usa la propia ventana, en inferencia
(Raspberry y ESP32) se puede hacer exactamente lo mismo, en vivo.

La gravedad se estima como el promedio de la ventana: en 2 s la parte
dinámica del movimiento (que sube y baja) se cancela casi por completo.

Tres representaciones (variable de entorno REPRESENTACION):

  cruda       sin cambios: (ax, ay, az). Línea base para comparar.

  alineada    OPCIÓN 1. Rota la ventana para que la gravedad quede en +x:
                u = g / |g|,  v = (1, 0, 0)
                k = u x v / |u x v|,  theta = arccos(u . v)
                R = I + sin(theta) K + (1 - cos(theta)) K^2   (Rodrigues)
                a' = R a
              Corrige la inclinación. NO corrige el giro alrededor de la
              vertical (yaw): la gravedad no da información sobre él.

  invariante  OPCIÓN 2. Reemplaza (ax, ay, az) por 3 canales que no
              dependen de cómo está girado el sensor:
                a_v = a . g_hat               (vertical, con signo)
                a_h = |a - a_v g_hat|         (horizontal, magnitud)
                |a| = sqrt(ax^2 + ay^2 + az^2) (total)
              Pierde la DIRECCIÓN horizontal del movimiento.

En los tres casos la ventana sigue siendo (N, 3): los modelos no cambian.
Ojo: en 'invariante' las columnas 0, 1, 2 ya no son x, y, z sino
(vertical, horizontal, total), aunque las características del script 01
sigan llamándose x_*, y_*, z_* (así el código C del ESP32 no cambia).

Uso:
  REPRESENTACION=alineada   ./entrenar.sh ../../datos/mis_datos.csv
  REPRESENTACION=invariante ./entrenar.sh ../../datos/mis_datos.csv
"""

import os

import numpy as np

REPRESENTACIONES = ("cruda", "alineada", "invariante")

REPRESENTACION = os.environ.get("REPRESENTACION", "cruda").strip().lower()
if REPRESENTACION not in REPRESENTACIONES:
    raise ValueError(f"REPRESENTACION='{REPRESENTACION}' no válida. "
                     f"Opciones: {', '.join(REPRESENTACIONES)}")

REFERENCIA = np.array([1.0, 0.0, 0.0])   # hacia dónde debe apuntar la gravedad


def rotacion_hacia(u, v=REFERENCIA):
    """Matriz R (3x3) que lleva el vector unitario u al vector unitario v."""
    eje = np.cross(u, v)
    seno = np.linalg.norm(eje)            # |u x v| = sin(theta)
    coseno = float(np.dot(u, v))          # u . v   = cos(theta)
    if seno < 1e-8:                       # u y v paralelos
        if coseno > 0:
            return np.eye(3)              # ya está alineado
        # u = -v: giro de 180° alrededor de cualquier eje perpendicular a v
        perp = np.array([0.0, 1.0, 0.0]) if abs(v[1]) < 0.9 else np.array([0.0, 0.0, 1.0])
        k = np.cross(v, perp)
        k /= np.linalg.norm(k)
        K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        return np.eye(3) + 2 * K @ K      # sin(180°) = 0, 1 - cos(180°) = 2
    k = eje / seno
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + seno * K + (1 - coseno) * K @ K


def transformar_ventana(ventana, modo=None):
    """ventana: (N, 3) en g  ->  (N, 3) según la representación elegida."""
    modo = modo or REPRESENTACION
    v = np.asarray(ventana, dtype=np.float64)
    if modo == "cruda":
        return v.astype(np.float32)

    g = v.mean(axis=0)                    # estimación de la gravedad
    norma = np.linalg.norm(g)
    if norma < 1e-6:                      # caso degenerado (no debería ocurrir)
        return v.astype(np.float32)
    g_hat = g / norma

    if modo == "alineada":
        R = rotacion_hacia(g_hat)
        return (v @ R.T).astype(np.float32)          # a' = R a, para cada fila

    if modo == "invariante":
        a_v = v @ g_hat                               # componente vertical
        a_h = np.linalg.norm(v - np.outer(a_v, g_hat), axis=1)
        total = np.linalg.norm(v, axis=1)
        return np.column_stack([a_v, a_h, total]).astype(np.float32)

    raise ValueError(f"Representación desconocida: {modo}")
