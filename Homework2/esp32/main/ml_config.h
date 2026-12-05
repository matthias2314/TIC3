/* =====================================================================
 * ml_config.h  -  Constantes FIJAS de la inferencia en el ESP32 (Tarea 2)
 * =====================================================================
 * Son las que definen la ARQUITECTURA de los modelos y el preprocesamiento:
 * no cambian al reentrenar, así que el firmware se compila una sola vez.
 * Lo que sí cambia al reentrenar (los pesos, cuántos árboles, cuántos
 * vectores de soporte...) llega en el archivo .bin del modelo (ml_runtime.c).
 *
 * Deben coincidir con 05_entrenar_esp32.py y con los scripts 01/02:
 * ml_cargar() compara cada valor con el encabezado del .bin y rechaza el
 * modelo si alguno no coincide (en vez de calcular basura).
 * ===================================================================== */
#ifndef ML_CONFIG_H
#define ML_CONFIG_H

#define ML_FS            200    /* Hz: frecuencia de muestreo (scripts 01/02) */
#define ML_TAM_VENTANA   400    /* muestras por ventana: 2 s a 200 Hz */
#define ML_PASO          200    /* muestras nuevas entre predicciones: 1 s */
#define ML_N_FEAT        35     /* características del script 01 */
#define ML_MAX_CLASES    8      /* tope de clases que admite el firmware */
#define ML_TAM_IMG       32     /* lado de la imagen GAF */

/* Redes reducidas de 05_entrenar_esp32.py */
#define CNN_F1           8
#define CNN_F2           16
#define CNN_F3           32
#define CNN_EMB          32
#define LSTM_U           32
#define LSTM_EMB         16
#define STACK_DENSA      32

/* Tope de vectores de soporte del SVM (buffer estático de 4 bytes c/u) */
#define SVM_MAX_SV       2048

/* Modelos (mismo número que MODEL_IDS en protocol.py) */
#define ML_MODELO_SVM      0
#define ML_MODELO_NAIVE    1
#define ML_MODELO_RANDOM   2
#define ML_MODELO_CNN      3
#define ML_MODELO_LSTM     4
#define ML_MODELO_STACKING 5

/* Representación de la ventana (orientacion.py) */
#define ML_REP_CRUDA       0
#define ML_REP_ALINEADA    1
#define ML_REP_INVARIANTE  2

#endif /* ML_CONFIG_H */
