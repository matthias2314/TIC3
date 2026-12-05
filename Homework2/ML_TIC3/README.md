# ML con acelerómetro triaxial – TIC3

Reconocimiento de actividad (quieto, caminar, correr, saltar…) con modelos de
Machine Learning y Deep Learning. El proyecto se divide en dos partes **separadas**,
y cada una tiene dos etapas: **entrenar** y **hacer inferencia**.

```
ML_TIC3/
├── datos/
│   └── datos_acelerometro.csv        ← dataset de EJEMPLO (reemplazar por el propio)
│
├── 1_raspberry/                      ← TODO lo que corre en la Raspberry Pi
│   ├── requirements.txt
│   ├── entrenamiento/
│   │   ├── entrenar.sh               ← entrena todo (01 + 02 + 03)
│   │   ├── 01_clasificadores_clasicos.py   NB, Árbol, RF, SVM, KNN
│   │   ├── 02_clasificadores_deep.py       CNN (GAF), LSTM, Stacking
│   │   └── 03_regresion_lstm.py            regresión (pronóstico)
│   │       (al entrenar se crean salidas_clasicos/, salidas_deep/, salidas_regresion/)
│   └── inferencia/
│       └── 04_inferencia_raspberry.py      usa los modelos entrenados en tiempo real
│
└── 2_esp32/                          ← TODO lo que termina en el ESP32-S3
    ├── requirements.txt
    ├── entrenamiento/
    │   ├── entrenar.sh               ← entrena modelos reducidos, exporta a C y verifica
    │   └── 05_entrenar_esp32.py
    ├── firmware/
    │   └── esp32_inferencia/         ← sketch de Arduino (inferencia en el chip)
    │       (al entrenar se crean modelos_esp32.h, modelos_esp32_cfg.h, vectores_prueba.h)
    └── prueba_pc/                    ← comprueba en el PC que el C da lo mismo que Python
```

El zip **no trae modelos entrenados**: los genera cada grupo con sus datos.

---

## Parte 1 – Raspberry Pi

### 1.1 Instalar (una vez)
```bash
cd ML_TIC3/1_raspberry
pip install -r requirements.txt      # en Raspberry OS: agregar --break-system-packages o usar un venv
```
Se recomienda Raspberry Pi OS de **64 bits** (TensorFlow no se instala en 32 bits).

### 1.2 Entrenar
```bash
cd ML_TIC3/1_raspberry/entrenamiento
./entrenar.sh                                   # con el dataset de ejemplo
./entrenar.sh ../../datos/mis_datos.csv         # con el dataset propio
```
Corre los scripts 01, 02 y 03 uno tras otro. Cada uno muestra sus métricas y guarda
sus modelos y gráficos en su carpeta `salidas_*`. También se pueden correr por separado:
`python3 01_clasificadores_clasicos.py ../../datos/mis_datos.csv`.

Formato del CSV: columnas `ax, ay, az, label` (aceleración en g, a 50 Hz). Las
columnas extra (`timestamp_ms`, `sujeto`) se ignoran.

### 1.3 Inferencia
```bash
cd ML_TIC3/1_raspberry/inferencia
python3 04_inferencia_raspberry.py --fuente csv                    # reproduce el CSV como si fuera el sensor
python3 04_inferencia_raspberry.py --fuente simulado --tiempo-real # señal sintética a 50 Hz
python3 04_inferencia_raspberry.py --fuente mpu6050                # sensor I2C conectado a la Raspberry
```
Busca los modelos en `../entrenamiento/salidas_*`. Cada 1 s clasifica la última
ventana de 2 s con los 8 clasificadores, muestra la votación y el pronóstico de la
regresión, y al final muestra la accuracy y el tiempo por modelo
(`resultados_inferencia.csv`).

---

## Parte 2 – ESP32-S3

### 2.1 Entrenar y exportar a C (en el PC o en la Raspberry)
```bash
cd ML_TIC3/2_esp32
pip install -r requirements.txt
cd entrenamiento
./entrenar.sh                                   # o: ./entrenar.sh ../../datos/mis_datos.csv
```
Entrena versiones **reducidas** de los mismos modelos (≈115 KB en total) con el
**mismo preprocesamiento** de los scripts de `1_raspberry/entrenamiento` (los importa
de ahí). Escribe los pesos en `firmware/esp32_inferencia/` y verifica el C con
`prueba_pc` (necesita `gcc` y `make`). El resultado esperado es:
`RESULTADO: OK, el C reproduce a Python (0 discrepancias)`.

### 2.2 Cargar en el ESP32 (Arduino IDE)
1. Paquete **esp32 de Espressif**, placa **ESP32S3 Dev Module** (USB nativo:
   *USB CDC On Boot → Enabled*).
2. Abrir `2_esp32/firmware/esp32_inferencia/esp32_inferencia.ino`.
3. Al inicio del `.ino`, elegir `FUENTE_SIMULADA` o `FUENTE_MPU6050` y los pines I2C.
4. Subir y abrir el monitor serie a 115200 baudios: primero sale la autoprueba y
   después una predicción por segundo.

Para usar el BMI270 de la Tarea 1, reemplazar `mpu_iniciar()` y `mpu_leer()`
por la capa de sensor propia, que debe entregar aceleración en **g**.

---

## Advertencias
- Lo que importa es el **proceso** (datos → entrenamiento → inferencia), no el 100 %
  del dataset de ejemplo. Ese dataset es sintético y fácil.
- Las ventanas se traslapan y se reparten al azar entre train y test, así que el
  resultado sale optimista. Para medir de verdad hay que entrenar con un sujeto y
  probar con otro.
- La orientación del sensor, la frecuencia de muestreo y la unidad (g) deben ser
  **las mismas** al entrenar y al inferir.
- Si se modifican las características en `01_…py`, hay que actualizar también
  `ml_caracteristicas()` en `ml_inferencia.c`. El script 05 avisa si no coinciden.
- Las LSTM exportadas a `.tflite` necesitan el delegado *Flex*. El script 04 lo
  detecta y usa el `.keras`.
