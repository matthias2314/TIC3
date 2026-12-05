"""Shared definitions for both channels (used by the RPi and by the ESP32 side)."""
import struct
from collections import namedtuple

MSG_FMT = '<IIhhh'
MSG_SIZE = struct.calcsize(MSG_FMT)        # 14 bytes

G = 9.80665                                # standard gravity, m/s²
U32_MASK = 0xFFFFFFFF                      # t_us is a uint32: it wraps around at 2**32


def scale_for(range_g):
    """m/s² per raw unit, for an accelerometer full scale of ±range_g."""
    return range_g * G / 32768


CONFIG_FMT = '<BBBBBI'
CONFIG_SIZE = struct.calcsize(CONFIG_FMT)  # 9 bytes
Config = namedtuple('Config', 'range_g odr_code transport read_mode stop_mode limit')
# stop_mode says what `limit` means, i.e. when the ESP32 ends the session:
#   STOP_BY_COUNT: after `limit` samples
#   STOP_BY_TIME:  after `limit` milliseconds, measured by the ESP32's own clock

VALID_RANGES_G = (2, 4, 8, 16)

ODR_HZ = {
    0x05: 12.5,    0x06: 25.0,   0x07: 50.0,  0x08: 100.0,
    0x09: 200.0,   0x0A: 400.0,  0x0B: 800.0, 0x0C: 1600.0,
}


def odr_code_for(rate_hz):
    """Return the BMI270 code for rate_hz, or raise ValueError if it isn't a valid rate."""
    for code, hz in ODR_HZ.items():
        if hz == rate_hz:
            return code
    raise ValueError(f"{rate_hz} Hz is not a BMI270 rate; valid: {sorted(ODR_HZ.values())}")


TRANSPORT_TCP = 0
TRANSPORT_UDP = 1

MODE_SEQUENTIAL = 0
MODE_PARALLEL = 1

STOP_BY_COUNT = 0
STOP_BY_TIME = 1
MAX_DURATION_MS = 3_600_000                # 1 hour: the longest session the ESP32 accepts


def describe_config(config):
    """The config as a dictionary with readable values (for files and for the web page)."""
    return {
        'range_g': config.range_g,
        'rate_hz': ODR_HZ.get(config.odr_code),
        'transport': 'udp' if config.transport == TRANSPORT_UDP else 'tcp',
        'mode': 'parallel' if config.read_mode == MODE_PARALLEL else 'sequential',
        'stop': 'time' if config.stop_mode == STOP_BY_TIME else 'samples',
        'num_samples': config.limit if config.stop_mode == STOP_BY_COUNT else None,
        'duration_s': config.limit / 1000 if config.stop_mode == STOP_BY_TIME else None,
    }


# ACK (ESP32 -> RPi): one status byte answering the CONFIG
ACK_FMT = '<B'
ACK_SIZE = struct.calcsize(ACK_FMT)        # 1 byte
ACK_OK = 0
ERR_RANGE = 1
ERR_RATE = 2
ERR_TRANSPORT = 3
ERR_MODE = 4
ERR_SAMPLES = 5
ERR_STOP = 6
ERR_DURATION = 7
STATUS_TEXT = {
    ACK_OK: "OK",
    ERR_RANGE: "invalid range",
    ERR_RATE: "invalid rate",
    ERR_TRANSPORT: "invalid transport",
    ERR_MODE: "invalid read mode",
    ERR_SAMPLES: "invalid number of samples",
    ERR_STOP: "invalid stop mode",
    ERR_DURATION: "invalid duration",
    8: "no model loaded on the ESP32 (load one first)",       # ERR_NO_MODEL (Homework 2)
}
ERR_NO_MODEL = 8

# END (ESP32 -> RPi, control channel, at the end of EVERY session, TCP or UDP):
#   code    0xFF
#   result  how the session ended (END_COMPLETED, END_STOPPED, END_FAILED)
#   total   samples the ESP32 took (seq 0 .. total-1). In time mode it is the
#           only way the server learns how many to expect, and so how many
#           were lost.
# No END at all means the session was interrupted (the ESP32 disconnected).
END_FMT = '<BBI'
END_SIZE = struct.calcsize(END_FMT)        # 6 bytes
END_CODE = 0xFF
END_COMPLETED = 0                          # reached N samples or T seconds
END_STOPPED = 1                            # the server sent STOP
END_FAILED = 2                             # the sensor or the sending failed on the ESP32
END_RESULT = {END_COMPLETED: 'completed', END_STOPPED: 'stopped', END_FAILED: 'failed'}

# STOP (RPi -> ESP32, control channel, during a session): end the session now.
# The ESP32 then finishes exactly as if it had reached its limit (END for UDP,
# closing the data connection for TCP).
STOP_FMT = '<B'
STOP_CODE = 0xFE


# ---------------------------------------------------------------------------
# Homework 2: inference. Three new messages on the CONTROL channel. Each one
# starts with its own code byte, like END and STOP, so they can't be confused.
# Recording and inference on the RPi don't use them: for those the ESP32 works
# exactly as in Homework 1 (CONFIG -> ACK -> samples -> END).
# ---------------------------------------------------------------------------

# INFER (RPi -> ESP32, right before CONFIG): "classify the next session
# yourself". Without it, the session is a normal one (the ESP32 only streams).
#   code    0xFB
#   signal  1 = also stream the samples on the data channel (for the plot)
#           0 = send only the predictions (no data connection at all)
INFER_FMT = '<BB'
INFER_SIZE = struct.calcsize(INFER_FMT)    # 2 bytes
INFER_CODE = 0xFB

# LOAD (RPi -> ESP32, between sessions): a model to store in flash and use
# from now on. The payload is the model file exported for the ESP32.
#   code     0xFC
#   model    model number (MODEL_IDS below)
#   length   payload size in bytes; the payload follows right after
# The ESP32 answers with LOAD_ACK: the same code and a status (0 = OK).
LOAD_FMT = '<BBI'
LOAD_SIZE = struct.calcsize(LOAD_FMT)      # 6 bytes
LOAD_CODE = 0xFC
LOAD_ACK_FMT = '<BB'
LOAD_ACK_SIZE = struct.calcsize(LOAD_ACK_FMT)   # 2 bytes
LOAD_OK = 0
# Why the ESP32 rejected a model (LOAD_ACK status). 11..17 come from
# ml_cargar() in ml_runtime.c (status = 10 - its error code).
LOAD_ERRORS = {
    1: "too big for the 'modelo' flash partition",
    2: "flash write failed",
    3: "the file is for a different model",
    4: "no 'modelo' partition (flash the new partition table)",
    11: "wrong size",
    12: "not a model file",
    13: "different file format version",
    14: "CRC error (damaged on the way)",
    15: "trained with another configuration (window, Hz, network sizes)",
    16: "an array is missing or has the wrong size",
    17: "unknown model",
}

# PRED (ESP32 -> RPi, during an INFER session, once per second):
#   code        0xFD
#   clase       index in the class list (the order of the training, see
#               preprocesamiento.json: caminar, correr, saltar, trotar)
#   confianza   0..1000 = tenths of a percent (873 = 87.3 %)
#   t_us        inference time measured on the ESP32, in microseconds
PRED_FMT = '<BBHI'
PRED_SIZE = struct.calcsize(PRED_FMT)      # 8 bytes
PRED_CODE = 0xFD

# The six models of the homework, with the number used in LOAD
MODEL_IDS = {'svm': 0, 'naive': 1, 'random': 2, 'cnn': 3, 'lstm': 4, 'stacking': 5}
