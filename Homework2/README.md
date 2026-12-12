# Tarea 2 – TIC3: reconocimiento de actividad física (cómo ejecutar)

Clasifica **caminar, trotar, correr y saltar** con el BMI270, usando 6 modelos (SVM, Naive Bayes, Random Forest, CNN, LSTM y CNN+LSTM). La inferencia corre en la **Raspberry Pi** o dentro del **ESP32**, y se elige desde la GUI web.

| Carpeta | Contenido |
|---|---|
| `preparar_dataset.py` | junta las grabaciones de `TCP_server/sensores/` en `ML_TIC3/datos/mis_datos.csv` |
| `ML_TIC3/1_raspberry/entrenamiento/` | entrenamiento de los modelos (scripts 01 y 02) |
| `ML_TIC3/2_esp32/` | modelos para el ESP32 (script 05, archivos `.bin`) y pruebas C = Python |
| `esp32/` | firmware del ESP32 (ESP-IDF 6.1) |
| `TCP_server/` | servidor y GUI web (se ejecuta en la Raspberry Pi) |
| `TCP_server/sensores/` | grabaciones (`Mine/`, `Diego/`) y tiempos de inferencia medidos (`Inferencia/`) |

## 1. Instalar (computador y Raspberry Pi)

Python 3.11 o superior. Desde `Homework2/`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install scikit-learn==1.9.1 keras==3.15.1 tensorflow==2.21.0 \
            numpy==2.5.4 pandas==3.1.0 joblib==1.6.0 matplotlib
```

Usar **las mismas versiones** en el computador y en la Raspberry Pi; si no, los modelos no se pueden cargar.

## 2. Entrenar (en el computador)

Los modelos entrenados ya están en el repositorio; este paso solo hace falta para volver a entrenar.

```bash
python3 preparar_dataset.py                      # crea ML_TIC3/datos/mis_datos.csv

cd ML_TIC3/1_raspberry/entrenamiento
REPRESENTACION=invariante python3 01_clasificadores_clasicos.py
REPRESENTACION=invariante python3 02_clasificadores_deep.py

cd ../../2_esp32/entrenamiento
REPRESENTACION=invariante python3 05_entrenar_esp32.py ../../datos/mis_datos.csv
```

El script 05 deja un `.bin` por modelo en `ML_TIC3/2_esp32/modelos_bin/`.

## 3. Comprobar que el C da lo mismo que Python

```bash
cd ML_TIC3/2_esp32/prueba_pc  && make -B && ./prueba_pc
cd ../prueba_bin              && make -B && ./prueba_bin
```

Ambos deben terminar en `RESULTADO: OK`.

## 4. Programar el ESP32 (una vez)

1. Copiar `esp32/main/secrets.h.example` como `esp32/main/secrets.h` y completar la red WiFi y la IP de la Raspberry Pi.
2. Con ESP-IDF 6.1 activado (`. $IDF_PATH/export.sh`), desde `esp32/`:

```bash
idf.py set-target esp32s3
idf.py build flash monitor
```

## 5. Iniciar el servidor (en la Raspberry Pi)

Copiar `TCP_server/` y `ML_TIC3/` a la Raspberry Pi, **una al lado de la otra**. Luego:

```bash
source .venv/bin/activate
cd TCP_server
python3 web_server.py
```

Encender el ESP32: se conecta solo a la IP de `secrets.h`.

## 6. Usar la GUI

Abrir `http://<IP de la Raspberry Pi>:8080` en el navegador.

- **Recording:** grabar sesiones, como en la Tarea 1, eligiendo actividad y sujeto.
- **Inference:**
  1. elegir **Raspberry Pi** o **ESP32** y el modelo;
  2. presionar **Load model** (hay que hacerlo cada vez que se inicia el servidor);
  3. presionar **Start**: aparece una predicción por segundo (actividad, confianza y tiempo);
  4. **Stop** para terminar.

  En modo ESP32, la casilla **signal** decide si también se envían las muestras para el gráfico.

Las predicciones de cada sesión se guardan en `TCP_server/sensores/inferencia_*.csv`.

## Probar sin hardware

En dos terminales, desde `TCP_server/`:

```bash
python3 web_server.py --test
python3 esp_test.py replay        # ESP32 simulado que reproduce datos reales
```

Luego abrir `http://localhost:8080`.
