/* prueba_bin.c - Tarea 2: comprueba en el PC que el MISMO código C del ESP32
 * (ml_runtime.c), cargando cada modelo desde su .bin, da lo mismo que Python.
 *
 * Usa ../modelos_bin/: los seis .bin y prueba.bin, que escribe
 * 05_entrenar_esp32.py. prueba.bin trae ventanas de TEST CRUDAS (sin la
 * transformación de orientación) y la respuesta de Python, así que se
 * prueba todo el camino del ESP32: orientación + características/GAF + modelo.
 *
 * Uso:  make && ./prueba_bin            (desde esta carpeta) */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include "ml_runtime.h"

#define CARPETA "../modelos_bin/"
static const char *MODELOS[6] = {"svm", "naive", "random", "cnn", "lstm", "stacking"};
#define TOL_PROB 1e-3f   /* diferencia máxima aceptada en las probabilidades */

static uint8_t *leer(const char *ruta, long *largo)
{
    FILE *f = fopen(ruta, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    *largo = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *buf = malloc((size_t)*largo);          /* solo en el PC: el ESP32 no usa malloc */
    if (buf && fread(buf, 1, (size_t)*largo, f) != (size_t)*largo) { free(buf); buf = NULL; }
    fclose(f);
    return buf;
}

static double ahora_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

int main(void)
{
    long largo;
    uint8_t *prueba = leer(CARPETA "prueba.bin", &largo);
    if (!prueba || memcmp(prueba, "PRUE", 4) != 0) {
        printf("Falta %sprueba.bin: ejecuta primero 05_entrenar_esp32.py\n", CARPETA);
        return 1;
    }
    uint32_t n, nc;
    memcpy(&n, prueba + 4, 4);
    memcpy(&nc, prueba + 8, 4);
    const float *ventanas = (const float *)(prueba + 12);
    const uint8_t *p = prueba + 12 + (size_t)n * ML_TAM_VENTANA * 3 * 4;
    printf("Prueba: %u ventanas de TEST crudas, %u clases\n\n", n, nc);
    printf("%-9s %-10s %8s %12s %10s %9s\n", "modelo", "tamano", "iguales", "max|dprob|", "ms/vent.", "estado");

    int fallas = 0;
    for (int m = 0; m < 6; m++) {
        const uint8_t *clase_py = p;
        const float *prob_py = (const float *)(p + n);
        p += n + (size_t)n * nc * 4;

        char ruta[256];
        snprintf(ruta, sizeof(ruta), CARPETA "%s.bin", MODELOS[m]);
        long largo_m;
        uint8_t *bloque = leer(ruta, &largo_m);
        int err = bloque ? ml_cargar(bloque, (uint32_t)largo_m) : ML_ERR_LARGO;
        if (err != ML_OK) {
            printf("%-9s NO CARGA: %s\n", MODELOS[m], bloque ? ml_error(err) : "no existe");
            fallas++;
            free(bloque);
            continue;
        }

        uint32_t iguales = 0;
        float max_dif = 0.0f;
        double t0 = ahora_ms();
        for (uint32_t i = 0; i < n; i++) {
            float conf, prob[ML_MAX_CLASES];
            int k = ml_predecir(&ventanas[(size_t)i * ML_TAM_VENTANA * 3], &conf, prob);
            iguales += (k == clase_py[i]);
            if (m != 0)                                /* el SVM no tiene probabilidades en Python */
                for (uint32_t c = 0; c < nc; c++) {
                    float d = fabsf(prob[c] - prob_py[i * nc + c]);
                    if (d > max_dif) max_dif = d;
                }
        }
        double ms = (ahora_ms() - t0) / n;
        int ok = iguales == n && max_dif <= TOL_PROB;
        fallas += !ok;
        printf("%-9s %7.1f KB %4u/%-4u %12.2e %10.3f   %s\n", MODELOS[m], largo_m / 1024.0,
               iguales, n, max_dif, ms, ok ? "OK" : "DISTINTO");
        free(bloque);
    }

    /* Un .bin dañado debe ser rechazado (CRC) */
    long largo_r;
    uint8_t *roto = leer(CARPETA "random.bin", &largo_r);
    if (roto) {
        roto[largo_r / 2] ^= 0x55;
        int err = ml_cargar(roto, (uint32_t)largo_r);
        printf("\n.bin danado -> %s (%s)\n", ml_error(err), err == ML_ERR_CRC ? "OK" : "MAL");
        fallas += err != ML_ERR_CRC;
        free(roto);
    }

    printf("\nRESULTADO: %s (%d diferencias)\n",
           fallas ? "HAY DIFERENCIAS" : "OK, el C del ESP32 reproduce a Python", fallas);
    free(prueba);
    return fallas ? 1 : 0;
}
