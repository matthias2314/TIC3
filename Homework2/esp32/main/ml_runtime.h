/* =====================================================================
 * ml_runtime.h  -  Inferencia con modelos CARGADOS EN TIEMPO DE EJECUCIÓN
 * =====================================================================
 * Tarea 2, RF10: la GUI envía un modelo al ESP32 por el socket, el ESP32 lo
 * guarda en flash y lo usa desde ahí. Por eso los pesos NO están compilados
 * en el firmware (como en ml_inferencia.c del profesor): vienen en un bloque
 * de bytes (el archivo .bin que genera 05_entrenar_esp32.py) y este módulo
 * solo guarda PUNTEROS a ese bloque. En el ESP32 el bloque es la partición
 * "modelo" de la flash, mapeada en memoria (esp_partition_mmap): los pesos
 * se leen directo de la flash, sin copiarlos a la RAM.
 *
 * Los cálculos son los mismos de ml_inferencia.c (mismos resultados que
 * scikit-learn / Keras); prueba_bin.c lo comprueba en el PC.
 *
 * FORMATO DEL .bin (little-endian; ver escribir_bin() en 05_entrenar_esp32.py)
 *   encabezado   ml_encabezado_t (abajo)
 *   tabla        n_arreglos x ml_arreglo_t: nombre, tipo, cantidad, offset
 *   datos        los arreglos, cada uno alineado a 4 bytes
 *   crc32        4 bytes: CRC-32 (el de zlib) de todo lo anterior
 *
 * Uso:
 *   if (ml_cargar(bloque, largo) == ML_OK) {
 *       float confianza;
 *       int clase = ml_predecir(ventana_cruda_en_g, &confianza, NULL);
 *   }
 * Las funciones NO son reentrantes: llamarlas desde UNA sola tarea.
 * ===================================================================== */
#ifndef ML_RUNTIME_H
#define ML_RUNTIME_H

#include <stdint.h>
#include "ml_config.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ML_MAGIA      "TIC3"
#define ML_VERSION    1
#define ML_NOMBRE_LEN 16

typedef struct __attribute__((packed)) {
    char     magia[4];          /* "TIC3" */
    uint8_t  version;           /* ML_VERSION */
    uint8_t  modelo;            /* ML_MODELO_... */
    uint8_t  n_clases;
    uint8_t  representacion;    /* ML_REP_... */
    uint16_t fs, tam_ventana, n_feat, tam_img;
    uint16_t cnn_f[3], cnn_emb, lstm_u, lstm_emb, stack_densa;
    uint16_t n_arreglos;
    uint32_t largo_total;       /* bytes del .bin, incluido el CRC */
    char     clases[ML_MAX_CLASES][ML_NOMBRE_LEN];
} ml_encabezado_t;

typedef struct __attribute__((packed)) {
    char     nombre[ML_NOMBRE_LEN];   /* p. ej. "RF_UMBRAL" (con '\0' al final) */
    uint8_t  tipo;                    /* 0 = float32, 1 = int16, 2 = uint8 */
    uint8_t  relleno[3];
    uint32_t cantidad;                /* número de elementos */
    uint32_t offset;                  /* desde el inicio del .bin */
} ml_arreglo_t;

/* Resultados de ml_cargar() */
#define ML_OK              0
#define ML_ERR_LARGO      -1   /* el bloque es más corto que lo que dice */
#define ML_ERR_MAGIA      -2   /* no es un modelo (o la flash está vacía) */
#define ML_ERR_VERSION    -3
#define ML_ERR_CRC        -4   /* llegó dañado */
#define ML_ERR_CONFIG     -5   /* entrenado con otra arquitectura / otra fs */
#define ML_ERR_ARREGLO    -6   /* falta un arreglo o tiene otro tamaño */
#define ML_ERR_MODELO     -7   /* número de modelo desconocido */

/* Valida el bloque y lo deja como modelo activo. El bloque debe seguir en
 * memoria mientras se use (en el ESP32: la partición mapeada). */
int ml_cargar(const uint8_t *bloque, uint32_t largo);

/* Texto de un código de error de ml_cargar() */
const char *ml_error(int codigo);

/* Modelo activo (ML_MODELO_...) o -1 si no hay */
int ml_modelo_activo(void);
int ml_n_clases(void);
int ml_representacion(void);
const char *ml_nombre_clase(int c);

/* Clasifica una ventana CRUDA: ML_TAM_VENTANA x 3 valores en g, ventana[t*3+e],
 * t = 0 la más antigua. Le aplica la representación del modelo (cruda,
 * alineada o invariante, igual que orientacion.py) y luego el modelo.
 * Devuelve la clase (o -1 sin modelo). *confianza: probabilidad de esa clase
 * (en el SVM: fracción de votos uno-contra-uno). prob puede ser NULL. */
int ml_predecir(const float *ventana, float *confianza, float prob[ML_MAX_CLASES]);

/* Lo mismo, para una ventana YA transformada (pruebas) */
int ml_predecir_transformada(const float *ventana, float *confianza, float prob[ML_MAX_CLASES]);

/* La transformación de orientacion.py, sola (pruebas) */
void ml_transformar(const float *in, float *out, int representacion);

/* CRC-32 de zlib (para verificar el .bin) */
uint32_t ml_crc32(const uint8_t *datos, uint32_t largo);

#ifdef __cplusplus
}
#endif

#endif /* ML_RUNTIME_H */
