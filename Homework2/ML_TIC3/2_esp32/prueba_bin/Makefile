# Tarea 2: compila ml_runtime.c (el codigo del firmware del ESP32) en el PC
# y lo compara con Python cargando los modelos desde ../modelos_bin/*.bin
CC      ?= gcc
CFLAGS  ?= -std=c99 -O2 -Wall -Wextra -Wpedantic -D_POSIX_C_SOURCE=200809L
SRC_ESP  = ../../../esp32/main

prueba_bin: prueba_bin.c $(SRC_ESP)/ml_runtime.c $(SRC_ESP)/ml_runtime.h $(SRC_ESP)/ml_config.h
	$(CC) $(CFLAGS) -I$(SRC_ESP) -o $@ prueba_bin.c $(SRC_ESP)/ml_runtime.c -lm

clean:
	rm -f prueba_bin
