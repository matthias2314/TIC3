/* =====================================================================
 * ml_runtime.c  -  Inferencia con el modelo cargado (C99, sin malloc)
 * =====================================================================
 * Los cálculos son los de ml_inferencia.c del profesor (que reproduce
 * scikit-learn y Keras); lo único distinto es DE DÓNDE salen los pesos:
 * antes eran constantes compiladas (modelos_esp32.h), ahora son punteros al
 * .bin del modelo activo, que ml_cargar() valida y reparte.
 *
 * Además aplica la representación de orientacion.py (cruda / alineada /
 * invariante) antes de clasificar, porque los modelos se entrenaron así.
 * ===================================================================== */
#include <math.h>
#include <string.h>

#include "ml_runtime.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define N  ML_TAM_VENTANA
#define NF ML_N_FEAT
#define MAX(a, b) ((a) > (b) ? (a) : (b))

/* ---------------------------------------------------------------------
 * El modelo activo: punteros al .bin (NULL = ese arreglo no se usa)
 * ------------------------------------------------------------------- */
typedef struct {
    const ml_encabezado_t *h;
    int nc;                                         /* número de clases */
    /* clásicos */
    const float *esc_media, *esc_escala;
    const float *nb_media, *nb_var, *nb_log_prior;
    int rf_n_arboles;
    const int16_t *rf_inicio, *rf_feature, *rf_izq, *rf_der;
    const float *rf_umbral, *rf_prob;
    int svm_n_sv;
    float svm_gamma;
    const float *svm_sv, *svm_coef, *svm_intercept;
    const int16_t *svm_n_por_clase;
    /* redes */
    const float *gaf_limites;
    const float *cnn_w[3], *cnn_b[3], *cnn_emb_w, *cnn_emb_b, *cnn_out_w, *cnn_out_b;
    const float *red_media, *red_desv;
    const float *lstm_kernel, *lstm_rec, *lstm_bias;
    const float *lstm_emb_w, *lstm_emb_b, *lstm_out_w, *lstm_out_b;
    const float *stack_d1_w, *stack_d1_b, *stack_out_w, *stack_out_b;
} modelo_t;

static modelo_t M;                  /* activo */
static int s_activo = -1;           /* ML_MODELO_... o -1 */

/* ---------------------------------------------------------------------
 * CRC-32 (el mismo de zlib.crc32 en Python), bit a bit: sin tablas.
 * ------------------------------------------------------------------- */
uint32_t ml_crc32(const uint8_t *datos, uint32_t largo)
{
    uint32_t crc = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < largo; i++) {
        crc ^= datos[i];
        for (int k = 0; k < 8; k++)
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

/* ---------------------------------------------------------------------
 * Carga
 * ------------------------------------------------------------------- */
static const uint8_t *s_bloque;
static uint32_t s_largo;
static int s_err;

/* Busca un arreglo por nombre. cantidad > 0: debe tener exactamente esa
 * cantidad; cantidad == 0: cualquiera (se devuelve en *n). */
static const void *arreglo(const ml_encabezado_t *h, const char *nombre, uint8_t tipo,
                           uint32_t cantidad, uint32_t *n)
{
    const ml_arreglo_t *tabla = (const ml_arreglo_t *)(s_bloque + sizeof(ml_encabezado_t));
    const uint32_t tam_elem = (tipo == 0) ? 4 : (tipo == 1) ? 2 : 1;
    for (int i = 0; i < h->n_arreglos; i++) {
        const ml_arreglo_t *a = &tabla[i];
        if (strncmp(a->nombre, nombre, ML_NOMBRE_LEN) != 0) continue;
        if (a->tipo != tipo || (cantidad && a->cantidad != cantidad) ||
            a->offset % 4 != 0 || (uint64_t)a->offset + (uint64_t)a->cantidad * tam_elem > s_largo - 4) {
            s_err = ML_ERR_ARREGLO;
            return NULL;
        }
        if (n) *n = a->cantidad;
        return s_bloque + a->offset;
    }
    s_err = ML_ERR_ARREGLO;
    return NULL;
}

#define F32(nombre, cant) ((const float *)arreglo(h, nombre, 0, (cant), NULL))
#define I16(nombre, cant) ((const int16_t *)arreglo(h, nombre, 1, (cant), NULL))

static void cargar_escalador(modelo_t *m, const ml_encabezado_t *h)
{
    m->esc_media = F32("ESC_MEDIA", NF);
    m->esc_escala = F32("ESC_ESCALA", NF);
}

static void cargar_cnn(modelo_t *m, const ml_encabezado_t *h, int nc)
{
    m->gaf_limites = F32("GAF_LIMITES", 6);
    m->cnn_w[0] = F32("CNN_C1_W", 9 * 3 * CNN_F1);
    m->cnn_b[0] = F32("CNN_C1_B", CNN_F1);
    m->cnn_w[1] = F32("CNN_C2_W", 9 * CNN_F1 * CNN_F2);
    m->cnn_b[1] = F32("CNN_C2_B", CNN_F2);
    m->cnn_w[2] = F32("CNN_C3_W", 9 * CNN_F2 * CNN_F3);
    m->cnn_b[2] = F32("CNN_C3_B", CNN_F3);
    m->cnn_emb_w = F32("CNN_EMB_W", CNN_F3 * CNN_EMB);
    m->cnn_emb_b = F32("CNN_EMB_B", CNN_EMB);
    m->cnn_out_w = F32("CNN_OUT_W", CNN_EMB * nc);
    m->cnn_out_b = F32("CNN_OUT_B", nc);
}

static void cargar_lstm(modelo_t *m, const ml_encabezado_t *h, int nc)
{
    m->red_media = F32("RED_MEDIA", 3);
    m->red_desv = F32("RED_DESV", 3);
    m->lstm_kernel = F32("LSTM_KERNEL", 3 * 4 * LSTM_U);
    m->lstm_rec = F32("LSTM_REC", LSTM_U * 4 * LSTM_U);
    m->lstm_bias = F32("LSTM_BIAS", 4 * LSTM_U);
    m->lstm_emb_w = F32("LSTM_EMB_W", LSTM_U * LSTM_EMB);
    m->lstm_emb_b = F32("LSTM_EMB_B", LSTM_EMB);
    m->lstm_out_w = F32("LSTM_OUT_W", LSTM_EMB * nc);
    m->lstm_out_b = F32("LSTM_OUT_B", nc);
}

int ml_cargar(const uint8_t *bloque, uint32_t largo)
{
    if (largo < sizeof(ml_encabezado_t) + 4) return ML_ERR_LARGO;
    const ml_encabezado_t *h = (const ml_encabezado_t *)bloque;
    if (memcmp(h->magia, ML_MAGIA, 4) != 0) return ML_ERR_MAGIA;
    if (h->version != ML_VERSION) return ML_ERR_VERSION;
    if (h->largo_total < sizeof(ml_encabezado_t) + 4 || h->largo_total > largo) return ML_ERR_LARGO;
    largo = h->largo_total;
    uint32_t crc;
    memcpy(&crc, bloque + largo - 4, 4);
    if (ml_crc32(bloque, largo - 4) != crc) return ML_ERR_CRC;

    if (h->fs != ML_FS || h->tam_ventana != N || h->n_feat != NF || h->tam_img != ML_TAM_IMG ||
        h->cnn_f[0] != CNN_F1 || h->cnn_f[1] != CNN_F2 || h->cnn_f[2] != CNN_F3 ||
        h->cnn_emb != CNN_EMB || h->lstm_u != LSTM_U || h->lstm_emb != LSTM_EMB ||
        h->stack_densa != STACK_DENSA || h->n_clases < 2 || h->n_clases > ML_MAX_CLASES ||
        h->representacion > ML_REP_INVARIANTE)
        return ML_ERR_CONFIG;
    if (sizeof(ml_encabezado_t) + (uint64_t)h->n_arreglos * sizeof(ml_arreglo_t) > largo - 4)
        return ML_ERR_LARGO;

    s_bloque = bloque;
    s_largo = largo;
    s_err = ML_OK;
    const int nc = h->n_clases;
    modelo_t m;
    memset(&m, 0, sizeof(m));
    m.h = h;
    m.nc = nc;

    switch (h->modelo) {
    case ML_MODELO_NAIVE:
        cargar_escalador(&m, h);
        m.nb_media = F32("NB_MEDIA", nc * NF);
        m.nb_var = F32("NB_VAR", nc * NF);
        m.nb_log_prior = F32("NB_LOG_PRIOR", nc);
        break;
    case ML_MODELO_RANDOM: {
        uint32_t n_arb = 0, n_nodos = 0;
        cargar_escalador(&m, h);
        m.rf_inicio = (const int16_t *)arreglo(h, "RF_INICIO", 1, 0, &n_arb);
        m.rf_feature = (const int16_t *)arreglo(h, "RF_FEATURE", 1, 0, &n_nodos);
        m.rf_umbral = F32("RF_UMBRAL", n_nodos);
        m.rf_izq = I16("RF_IZQ", n_nodos);
        m.rf_der = I16("RF_DER", n_nodos);
        m.rf_prob = F32("RF_PROB", n_nodos * nc);
        m.rf_n_arboles = (int)n_arb;
        if (n_arb == 0 || n_nodos == 0) s_err = ML_ERR_ARREGLO;
        break;
    }
    case ML_MODELO_SVM: {
        uint32_t n = 0;
        cargar_escalador(&m, h);
        m.svm_sv = (const float *)arreglo(h, "SVM_SV", 0, 0, &n);
        m.svm_n_sv = (int)(n / NF);
        if (n % NF != 0 || m.svm_n_sv == 0 || m.svm_n_sv > SVM_MAX_SV) { s_err = ML_ERR_ARREGLO; break; }
        m.svm_n_por_clase = I16("SVM_N_POR_CLASE", nc);
        m.svm_coef = F32("SVM_COEF", (nc - 1) * m.svm_n_sv);
        m.svm_intercept = F32("SVM_INTERCEPT", nc * (nc - 1) / 2);
        const float *gamma = F32("SVM_GAMMA", 1);
        if (gamma) m.svm_gamma = *gamma;
        break;
    }
    case ML_MODELO_CNN:
        cargar_cnn(&m, h, nc);
        break;
    case ML_MODELO_LSTM:
        cargar_lstm(&m, h, nc);
        break;
    case ML_MODELO_STACKING:
        cargar_cnn(&m, h, nc);
        cargar_lstm(&m, h, nc);
        m.stack_d1_w = F32("STACK_D1_W", (CNN_EMB + LSTM_EMB) * STACK_DENSA);
        m.stack_d1_b = F32("STACK_D1_B", STACK_DENSA);
        m.stack_out_w = F32("STACK_OUT_W", STACK_DENSA * nc);
        m.stack_out_b = F32("STACK_OUT_B", nc);
        break;
    default:
        return ML_ERR_MODELO;
    }
    if (s_err != ML_OK) return s_err;

    M = m;                              /* recién ahora pasa a ser el activo */
    s_activo = h->modelo;
    return ML_OK;
}

const char *ml_error(int codigo)
{
    switch (codigo) {
    case ML_OK:          return "OK";
    case ML_ERR_LARGO:   return "tamano incorrecto";
    case ML_ERR_MAGIA:   return "no es un modelo";
    case ML_ERR_VERSION: return "version de formato distinta";
    case ML_ERR_CRC:     return "CRC incorrecto (llego danado)";
    case ML_ERR_CONFIG:  return "entrenado con otra configuracion";
    case ML_ERR_ARREGLO: return "falta un arreglo o tiene otro tamano";
    case ML_ERR_MODELO:  return "modelo desconocido";
    default:             return "error desconocido";
    }
}

int ml_modelo_activo(void) { return s_activo; }
int ml_n_clases(void) { return s_activo < 0 ? 0 : M.nc; }
int ml_representacion(void) { return s_activo < 0 ? -1 : M.h->representacion; }

const char *ml_nombre_clase(int c)
{
    return (s_activo >= 0 && c >= 0 && c < M.nc) ? M.h->clases[c] : "?";
}

/* ---------------------------------------------------------------------
 * Representación (orientacion.py). Se calcula en double, como numpy.
 * ------------------------------------------------------------------- */
void ml_transformar(const float *in, float *out, int representacion)
{
    if (representacion == ML_REP_CRUDA) {
        if (out != in) memcpy(out, in, sizeof(float) * N * 3);
        return;
    }
    double g[3] = {0, 0, 0};
    for (int t = 0; t < N; t++)
        for (int e = 0; e < 3; e++) g[e] += in[t * 3 + e];
    for (int e = 0; e < 3; e++) g[e] /= N;
    const double norma = sqrt(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);
    if (norma < 1e-6) {
        if (out != in) memcpy(out, in, sizeof(float) * N * 3);
        return;
    }
    const double u[3] = {g[0] / norma, g[1] / norma, g[2] / norma};

    if (representacion == ML_REP_INVARIANTE) {
        for (int t = 0; t < N; t++) {
            const double x = in[t * 3], y = in[t * 3 + 1], z = in[t * 3 + 2];
            const double av = x * u[0] + y * u[1] + z * u[2];
            const double hx = x - av * u[0], hy = y - av * u[1], hz = z - av * u[2];
            out[t * 3] = (float)av;
            out[t * 3 + 1] = (float)sqrt(hx * hx + hy * hy + hz * hz);
            out[t * 3 + 2] = (float)sqrt(x * x + y * y + z * z);
        }
        return;
    }

    /* ALINEADA: rotación de Rodrigues que lleva u a v = (1, 0, 0) */
    const double v[3] = {1.0, 0.0, 0.0};
    const double eje[3] = {u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2],
                           u[0] * v[1] - u[1] * v[0]};
    const double seno = sqrt(eje[0] * eje[0] + eje[1] * eje[1] + eje[2] * eje[2]);
    const double coseno = u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
    double R[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
    double k[3], a = 0.0, b = 0.0;
    int girar = 1;
    if (seno < 1e-8) {
        if (coseno > 0) girar = 0;                  /* ya alineado */
        else {                                      /* u = -v: 180 grados */
            const double perp[3] = {0.0, 1.0, 0.0}; /* v[1] = 0 < 0.9 */
            k[0] = v[1] * perp[2] - v[2] * perp[1];
            k[1] = v[2] * perp[0] - v[0] * perp[2];
            k[2] = v[0] * perp[1] - v[1] * perp[0];
            const double nk = sqrt(k[0] * k[0] + k[1] * k[1] + k[2] * k[2]);
            for (int i = 0; i < 3; i++) k[i] /= nk;
            a = 0.0;
            b = 2.0;
        }
    } else {
        for (int i = 0; i < 3; i++) k[i] = eje[i] / seno;
        a = seno;
        b = 1.0 - coseno;
    }
    if (girar) {
        const double K[3][3] = {{0, -k[2], k[1]}, {k[2], 0, -k[0]}, {-k[1], k[0], 0}};
        for (int i = 0; i < 3; i++)
            for (int j = 0; j < 3; j++) {
                double kk = 0;
                for (int l = 0; l < 3; l++) kk += K[i][l] * K[l][j];
                R[i][j] += a * K[i][j] + b * kk;
            }
    }
    for (int t = 0; t < N; t++) {
        const double x[3] = {in[t * 3], in[t * 3 + 1], in[t * 3 + 2]};
        for (int i = 0; i < 3; i++)
            out[t * 3 + i] = (float)(R[i][0] * x[0] + R[i][1] * x[1] + R[i][2] * x[2]);
    }
}

/* ---------------------------------------------------------------------
 * Utilidades (iguales a ml_inferencia.c)
 * ------------------------------------------------------------------- */
static int argmax(const float *v, int n)
{
    int k = 0;
    for (int i = 1; i < n; i++)
        if (v[i] > v[k]) k = i;
    return k;
}

static void softmax(float *v, int n)
{
    float m = v[argmax(v, n)], s = 0.0f;
    for (int i = 0; i < n; i++) { v[i] = expf(v[i] - m); s += v[i]; }
    for (int i = 0; i < n; i++) v[i] /= s;
}

static inline float sigmoide(float x) { return 1.0f / (1.0f + expf(-x)); }

static void densa(const float *in, int n_in, const float *W, const float *b,
                  float *out, int n_out, int relu)
{
    for (int j = 0; j < n_out; j++) out[j] = b[j];
    for (int i = 0; i < n_in; i++) {
        const float x = in[i];
        const float *fila = &W[i * n_out];
        for (int j = 0; j < n_out; j++) out[j] += x * fila[j];
    }
    if (relu)
        for (int j = 0; j < n_out; j++) if (out[j] < 0.0f) out[j] = 0.0f;
}

/* ---------------------------------------------------------------------
 * Características (extraer_caracteristicas() del script 01)
 * ------------------------------------------------------------------- */
static float tabla_cos[N], tabla_sin[N];
static int tablas_listas = 0;

static void preparar_tablas(void)
{
    for (int i = 0; i < N; i++) {
        tabla_cos[i] = (float)cos(2.0 * M_PI * i / N);
        tabla_sin[i] = (float)sin(2.0 * M_PI * i / N);
    }
    tablas_listas = 1;
}

static void caracteristicas(const float *v, float feat[NF])
{
    static float canal[N];
    if (!tablas_listas) preparar_tablas();
    int f = 0;
    for (int c = 0; c < 4; c++) {
        for (int t = 0; t < N; t++) {
            if (c < 3) canal[t] = v[t * 3 + c];
            else canal[t] = sqrtf(v[t * 3] * v[t * 3] + v[t * 3 + 1] * v[t * 3 + 1] +
                                  v[t * 3 + 2] * v[t * 3 + 2]);
        }
        double suma = 0, suma2 = 0;
        float mn = canal[0], mx = canal[0];
        for (int t = 0; t < N; t++) {
            suma += canal[t];
            suma2 += (double)canal[t] * canal[t];
            if (canal[t] < mn) mn = canal[t];
            if (canal[t] > mx) mx = canal[t];
        }
        const double media = suma / N;
        double var = 0;
        for (int t = 0; t < N; t++) var += (canal[t] - media) * (canal[t] - media);

        float mejor_mag = -1.0f, energia = 0.0f;
        int mejor_k = 0;
        for (int k = 0; k <= N / 2; k++) {
            float re = 0.0f, im = 0.0f;
            int idx = 0;
            for (int t = 0; t < N; t++) {
                const float x = canal[t] - (float)media;
                re += x * tabla_cos[idx];
                im -= x * tabla_sin[idx];
                idx += k; if (idx >= N) idx -= N;
            }
            const float mag2 = re * re + im * im;
            const float mag = sqrtf(mag2);
            energia += mag2;
            if (mag > mejor_mag) { mejor_mag = mag; mejor_k = k; }
        }
        feat[f++] = (float)media;
        feat[f++] = (float)sqrt(var / N);
        feat[f++] = mn;
        feat[f++] = mx;
        feat[f++] = mx - mn;
        feat[f++] = (float)sqrt(suma2 / N);
        feat[f++] = (float)mejor_k * ML_FS / N;
        feat[f++] = energia / N;
    }
    double m[3] = {0, 0, 0}, cov[3][3] = {{0}};
    for (int t = 0; t < N; t++)
        for (int e = 0; e < 3; e++) m[e] += v[t * 3 + e];
    for (int e = 0; e < 3; e++) m[e] /= N;
    for (int t = 0; t < N; t++)
        for (int a = 0; a < 3; a++)
            for (int b = a; b < 3; b++)
                cov[a][b] += (v[t * 3 + a] - m[a]) * (v[t * 3 + b] - m[b]);
    const int pares[3][2] = {{0, 1}, {0, 2}, {1, 2}};
    for (int p = 0; p < 3; p++) {
        const int a = pares[p][0], b = pares[p][1];
        const double den = sqrt(cov[a][a] * cov[b][b]);
        feat[f++] = (den > 0) ? (float)(cov[a][b] / den) : 0.0f;
    }
}

static void escalar(const float feat[NF], float fe[NF])
{
    for (int i = 0; i < NF; i++) fe[i] = (feat[i] - M.esc_media[i]) / M.esc_escala[i];
}

/* ---------------------------------------------------------------------
 * Clásicos
 * ------------------------------------------------------------------- */
static int naive_bayes(const float fe[NF], float *prob)
{
    const int nc = M.nc;
    float jll[ML_MAX_CLASES];
    for (int c = 0; c < nc; c++) {
        double s = M.nb_log_prior[c];
        for (int i = 0; i < NF; i++) {
            const double var = M.nb_var[c * NF + i];
            const double d = fe[i] - M.nb_media[c * NF + i];
            s -= 0.5 * log(2.0 * M_PI * var) + 0.5 * d * d / var;
        }
        jll[c] = (float)s;
    }
    const int k = argmax(jll, nc);
    memcpy(prob, jll, sizeof(float) * nc);
    softmax(prob, nc);
    return k;
}

static int recorrer(int nodo, const float *x)
{
    while (M.rf_feature[nodo] >= 0)
        nodo = (x[M.rf_feature[nodo]] <= M.rf_umbral[nodo]) ? M.rf_izq[nodo] : M.rf_der[nodo];
    return nodo;
}

static int random_forest(const float fe[NF], float *prob)
{
    const int nc = M.nc;
    for (int c = 0; c < nc; c++) prob[c] = 0.0f;
    for (int a = 0; a < M.rf_n_arboles; a++) {
        const int hoja = recorrer(M.rf_inicio[a], fe);
        for (int c = 0; c < nc; c++) prob[c] += M.rf_prob[hoja * nc + c];
    }
    for (int c = 0; c < nc; c++) prob[c] /= M.rf_n_arboles;
    return argmax(prob, nc);
}

static int svm(const float fe[NF], float *prob)
{
    /* Kernel RBF y votación uno-contra-uno (libsvm). La "probabilidad" de
     * cada clase es la fracción de SUS duelos que ganó: cada clase juega
     * n_clases-1 duelos (con 4 clases, 3). La ganadora de los 3 -> 100 %;
     * de 2 -> 67 %. (Dividir por el total de duelos, 6, daría como máximo
     * 50 %.) libsvm no da otra cosa sin la calibración de Platt
     * (probability=True), que este C no implementa. */
    static float K[SVM_MAX_SV];
    const int nc = M.nc, nsv = M.svm_n_sv;
    for (int s = 0; s < nsv; s++) {
        float d2 = 0.0f;
        for (int i = 0; i < NF; i++) {
            const float d = fe[i] - M.svm_sv[s * NF + i];
            d2 += d * d;
        }
        K[s] = expf(-M.svm_gamma * d2);
    }
    int inicio[ML_MAX_CLASES], votos[ML_MAX_CLASES] = {0};
    inicio[0] = 0;
    for (int c = 1; c < nc; c++) inicio[c] = inicio[c - 1] + M.svm_n_por_clase[c - 1];
    int p = 0;
    for (int i = 0; i < nc; i++) {
        for (int j = i + 1; j < nc; j++, p++) {
            float dec = M.svm_intercept[p];
            for (int s = 0; s < M.svm_n_por_clase[i]; s++)
                dec += M.svm_coef[(j - 1) * nsv + inicio[i] + s] * K[inicio[i] + s];
            for (int s = 0; s < M.svm_n_por_clase[j]; s++)
                dec += M.svm_coef[i * nsv + inicio[j] + s] * K[inicio[j] + s];
            votos[dec > 0 ? i : j]++;
        }
    }
    int k = 0;
    for (int c = 1; c < nc; c++) if (votos[c] > votos[k]) k = c;
    for (int c = 0; c < nc; c++) prob[c] = (float)votos[c] / (float)(nc - 1);
    return k;
}

/* ---------------------------------------------------------------------
 * GAF, CNN, LSTM, stacking
 * ------------------------------------------------------------------- */
#define TAM_IMAGEN (ML_TAM_IMG * ML_TAM_IMG * 3)
static float s_img[TAM_IMAGEN];

static void gaf(const float *v, float *img)
{
    const int T = ML_TAM_IMG;
    float s[ML_TAM_IMG], r[ML_TAM_IMG];
    for (int e = 0; e < 3; e++) {
        int ini = 0;
        for (int i = 0; i < T; i++) {
            const int largo = N / T + (i < N % T ? 1 : 0);
            float suma = 0.0f;
            for (int t = ini; t < ini + largo; t++) suma += v[t * 3 + e];
            ini += largo;
            const float mn = M.gaf_limites[e * 2], mx = M.gaf_limites[e * 2 + 1];
            float x = (suma / largo - mn) / (mx - mn + 1e-8f);
            if (x < 0.0f) x = 0.0f;
            if (x > 1.0f) x = 1.0f;
            s[i] = x;
            r[i] = sqrtf(1.0f - x * x);
        }
        for (int i = 0; i < T; i++)
            for (int j = 0; j < T; j++)
                img[(i * T + j) * 3 + e] = s[i] * s[j] - r[i] * r[j];
    }
}

static void conv3x3_relu(const float *in, int H, int W, int cin,
                         const float *k, const float *b, int cout, float *out)
{
    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            float *o = &out[(y * W + x) * cout];
            for (int co = 0; co < cout; co++) o[co] = b[co];
            for (int ky = 0; ky < 3; ky++) {
                const int iy = y + ky - 1;
                if (iy < 0 || iy >= H) continue;
                for (int kx = 0; kx < 3; kx++) {
                    const int ix = x + kx - 1;
                    if (ix < 0 || ix >= W) continue;
                    const float *px = &in[(iy * W + ix) * cin];
                    const float *kk = &k[((ky * 3 + kx) * cin) * cout];
                    for (int ci = 0; ci < cin; ci++) {
                        const float val = px[ci];
                        const float *fila = &kk[ci * cout];
                        for (int co = 0; co < cout; co++) o[co] += val * fila[co];
                    }
                }
            }
            for (int co = 0; co < cout; co++) if (o[co] < 0.0f) o[co] = 0.0f;
        }
    }
}

static void maxpool2(const float *in, int H, int W, int C, float *out)
{
    const int H2 = H / 2, W2 = W / 2;
    for (int y = 0; y < H2; y++)
        for (int x = 0; x < W2; x++)
            for (int c = 0; c < C; c++) {
                float m = in[((2 * y) * W + 2 * x) * C + c];
                float a = in[((2 * y) * W + 2 * x + 1) * C + c];
                float d = in[((2 * y + 1) * W + 2 * x) * C + c];
                float e = in[((2 * y + 1) * W + 2 * x + 1) * C + c];
                if (a > m) m = a;
                if (d > m) m = d;
                if (e > m) m = e;
                out[(y * W2 + x) * C + c] = m;
            }
}

#define T0 ML_TAM_IMG
#define TAM_A MAX(MAX(T0 * T0 * CNN_F1, (T0 / 2) * (T0 / 2) * CNN_F2), (T0 / 4) * (T0 / 4) * CNN_F3)
#define TAM_B MAX(MAX((T0 / 2) * (T0 / 2) * CNN_F1, (T0 / 4) * (T0 / 4) * CNN_F2), (T0 / 8) * (T0 / 8) * CNN_F3)
static float buf_a[TAM_A], buf_b[TAM_B];

static int cnn(const float *img, float *prob, float emb[CNN_EMB])
{
    const int nc = M.nc;
    int T = T0;
    conv3x3_relu(img, T, T, 3, M.cnn_w[0], M.cnn_b[0], CNN_F1, buf_a);
    maxpool2(buf_a, T, T, CNN_F1, buf_b); T /= 2;
    conv3x3_relu(buf_b, T, T, CNN_F1, M.cnn_w[1], M.cnn_b[1], CNN_F2, buf_a);
    maxpool2(buf_a, T, T, CNN_F2, buf_b); T /= 2;
    conv3x3_relu(buf_b, T, T, CNN_F2, M.cnn_w[2], M.cnn_b[2], CNN_F3, buf_a);
    maxpool2(buf_a, T, T, CNN_F3, buf_b); T /= 2;

    float g[CNN_F3] = {0};
    for (int p = 0; p < T * T; p++)
        for (int c = 0; c < CNN_F3; c++) g[c] += buf_b[p * CNN_F3 + c];
    for (int c = 0; c < CNN_F3; c++) g[c] /= (float)(T * T);

    float e[CNN_EMB];
    densa(g, CNN_F3, M.cnn_emb_w, M.cnn_emb_b, e, CNN_EMB, 1);
    densa(e, CNN_EMB, M.cnn_out_w, M.cnn_out_b, prob, nc, 0);
    softmax(prob, nc);
    if (emb) memcpy(emb, e, sizeof(e));
    return argmax(prob, nc);
}

static float lstm_z[4 * LSTM_U], lstm_c[LSTM_U];

static int lstm(const float *v, float *prob, float emb[LSTM_EMB])
{
    const int nc = M.nc, u = LSTM_U;
    float h[LSTM_U], e[LSTM_EMB];
    for (int j = 0; j < u; j++) { h[j] = 0.0f; lstm_c[j] = 0.0f; }
    for (int t = 0; t < N; t++) {
        float x[3];
        for (int k = 0; k < 3; k++) x[k] = (v[t * 3 + k] - M.red_media[k]) / M.red_desv[k];
        for (int j = 0; j < 4 * u; j++) lstm_z[j] = M.lstm_bias[j];
        for (int k = 0; k < 3; k++) {
            const float *fila = &M.lstm_kernel[k * 4 * u];
            for (int j = 0; j < 4 * u; j++) lstm_z[j] += x[k] * fila[j];
        }
        for (int i = 0; i < u; i++) {
            const float hi = h[i];
            const float *fila = &M.lstm_rec[i * 4 * u];
            for (int j = 0; j < 4 * u; j++) lstm_z[j] += hi * fila[j];
        }
        for (int j = 0; j < u; j++) {
            const float ig = sigmoide(lstm_z[j]);
            const float fg = sigmoide(lstm_z[u + j]);
            const float gg = tanhf(lstm_z[2 * u + j]);
            const float og = sigmoide(lstm_z[3 * u + j]);
            lstm_c[j] = fg * lstm_c[j] + ig * gg;
            h[j] = og * tanhf(lstm_c[j]);
        }
    }
    densa(h, LSTM_U, M.lstm_emb_w, M.lstm_emb_b, e, LSTM_EMB, 1);
    densa(e, LSTM_EMB, M.lstm_out_w, M.lstm_out_b, prob, nc, 0);
    softmax(prob, nc);
    if (emb) memcpy(emb, e, sizeof(e));
    return argmax(prob, nc);
}

static int stacking(const float emb_cnn[CNN_EMB], const float emb_lstm[LSTM_EMB], float *prob)
{
    const int nc = M.nc;
    float concat[CNN_EMB + LSTM_EMB], d[STACK_DENSA];
    memcpy(concat, emb_cnn, sizeof(float) * CNN_EMB);
    memcpy(concat + CNN_EMB, emb_lstm, sizeof(float) * LSTM_EMB);
    densa(concat, CNN_EMB + LSTM_EMB, M.stack_d1_w, M.stack_d1_b, d, STACK_DENSA, 1);
    densa(d, STACK_DENSA, M.stack_out_w, M.stack_out_b, prob, nc, 0);
    softmax(prob, nc);
    return argmax(prob, nc);
}

/* ---------------------------------------------------------------------
 * Predicción
 * ------------------------------------------------------------------- */
int ml_predecir_transformada(const float *v, float *confianza, float prob_out[ML_MAX_CLASES])
{
    if (s_activo < 0) return -1;
    float prob[ML_MAX_CLASES] = {0};
    float feat[NF], fe[NF];
    int k;
    switch (s_activo) {
    case ML_MODELO_NAIVE:
    case ML_MODELO_RANDOM:
    case ML_MODELO_SVM:
        caracteristicas(v, feat);
        escalar(feat, fe);
        k = (s_activo == ML_MODELO_NAIVE) ? naive_bayes(fe, prob)
          : (s_activo == ML_MODELO_RANDOM) ? random_forest(fe, prob)
          : svm(fe, prob);
        break;
    case ML_MODELO_CNN:
        gaf(v, s_img);
        k = cnn(s_img, prob, NULL);
        break;
    case ML_MODELO_LSTM:
        k = lstm(v, prob, NULL);
        break;
    default: {                                     /* stacking */
        float e_cnn[CNN_EMB], e_lstm[LSTM_EMB], p_tmp[ML_MAX_CLASES];
        gaf(v, s_img);
        cnn(s_img, p_tmp, e_cnn);
        lstm(v, p_tmp, e_lstm);
        k = stacking(e_cnn, e_lstm, prob);
        break;
    }
    }
    if (confianza) *confianza = prob[k];
    if (prob_out) memcpy(prob_out, prob, sizeof(prob));
    return k;
}

int ml_predecir(const float *ventana, float *confianza, float prob[ML_MAX_CLASES])
{
    static float v[N * 3];
    if (s_activo < 0) return -1;
    ml_transformar(ventana, v, M.h->representacion);
    return ml_predecir_transformada(v, confianza, prob);
}
