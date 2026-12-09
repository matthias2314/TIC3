# Prompts used (Tarea 2, TIC3)

**Tool:** Claude (claude.ai), in the project "TIC 3", in one long chat (Claude Opus 5.5 in its latest part). The chat had access to our project folder (through the Claude desktop app), the course slides and, from November 18, the Homework 2 instructions (`TIC3_Tarea2_6_modelos_corregido.docx`).

**Starting point:** the professor's kit `ML_TIC3/` (scripts 01, 02, 03, 05, `ml_inferencia.c`, `prueba_pc`) and our Homework 1 code (ESP32 firmware, RPi server and web GUI).

---

## Stage 1: Project setup and first data (November)

**P1** *(approx.)*
> This chat is for Homework 2. Homework 1 is in this folder […]; Homework 2 is related to it, but the idea is not to use those classifiers. Can you see everything? Do you have any questions?

*Result:* Claude read both homeworks and the folder structure; no code yet (the instructions were not available yet).

**P2** *(approx.)*
> Should I create the virtual environment in Homework2 or in Clasificadores? Should I use python3 or python3.12? I have Python 3.14.7.

*Result:* one `.venv` in `Homework2/`, with a Python version supported by TensorFlow.

**P3** *(approx.)*
> I put our recordings in `sensores`. Convert them to the format of `datos_acelerometro.csv`, using the three CSV files with more than 400,000 rows. Overwrite it. The movement is along one axis. Keep 1600 Hz and convert the values to g.

*Result:* first conversion of our recordings into the kit's CSV format (m/s² → g).

**P4** *(approx.)*
> How do I run script 1? What is `salidas_clasicos`? Do scripts 2 and 3 need changes for the sampling frequency?

*Result:* instructions to run script 01; `FS` had to be adapted in the scripts.

---

## Stage 2: Dataset script and labels in the GUI (November 4–11)

**P5** *(approx.)*
> I want to make progress before class. Let's use a `preparar_dataset.py` script. Do I have to write `etiquetas.csv` by hand? Could the axis be detected automatically? I prefer the option of choosing the label in the GUI: please make the server and GUI changes.

*Result:* **Claude wrote `preparar_dataset.py`** (reads every session in `TCP_server/sensores/`, takes label and subject from each session's JSON) and added **activity and subject fields to the recording GUI**, saved in each session's metadata. Tested with `esp_test.py`.

**P6** *(approx.)*
> What are S01 and S02? How do I test it with `esp_test`? Please review my `preparar_dataset.py`. We have only 4 states: caminar, correr, saltar and trotar.

*Result:* review of the script; classes fixed to the 4 activities.

**P7** *(approx.)*
> The professor's ML_TIC3 kit arrived. Can we use 1600 Hz with it? […] Do the downsampling. Did you change the CSV?

*Result:* downsampling added to `preparar_dataset.py` (average of blocks of samples, to reduce aliasing).

**P8** *(approx.)*
> Where is the activity selector?

*Result:* explanation of where the label and subject are chosen in the GUI.

---

## Stage 3: Adapting the training scripts (November 18–25)

**P9** *(approx.)*
> Here are the instructions for Homework 2 [docx]. What is the difference between the random evaluation and the evaluation by subject?

*Result:* Claude read the requirements (RF1–RF12); plan to add the by-subject evaluation.

**P10** *(approx.)*
> Everyone used 200 Hz and ±8 g. Option A is adapting the scripts, right?

*Result:* decision: **200 Hz and ±8 g** everywhere (window of 400 samples = 2 s, step 200 = 1 s).

**P11** *(approx.)*
> I reviewed the folders, our real data and Diego's data. The sensor was mounted differently by each person. Maybe you can calculate the rotation; it doesn't have to be perfect. Can we implement both options?

*Result:* **Claude wrote `orientacion.py`** with three representations selected by the `REPRESENTACION` variable: `cruda`, `alineada` (Rodrigues rotation of gravity to +x) and `invariante` (vertical, horizontal and norm).

**P12** *(approx.)*
> Let's start, then: adapt the training scripts and add the two options. I'll leave the script that adapts the CSV for later.

*Result:* scripts 01, 02 and 03 adapted to 200 Hz and to the orientation option; windows built per session; output folders named `salidas_*_{REPRESENTACION}`.

**P13** *(approx.)*
> Yeah, add it. (the evaluation by subject)

*Result:* **leave-one-subject-out evaluation added to scripts 01 and 02** (`evaluar_por_sujeto()`, scaler fitted inside each fold, the saved models are not touched).

**P14** *(approx.)*
> Yes, modify `preparar_dataset.py` to use our parameters. I'm not doing the "quieto" class. We'll continue later.

*Result:* `preparar_dataset.py` reads both formats (server sessions and simple CSVs), downsamples to 200 Hz, trims 2 s at the start and end of each session, keeps only the 4 classes and writes `ML_TIC3/datos/mis_datos.csv`.

---

## Stage 4: Training runs and choice of representation (December 1)

**P15** *(approx.)*
> Which folders can I delete (Clasificadores?)? Convert all the data: where should it go? How do I run step 2?

*Result:* folder cleanup; all sessions converted into `mis_datos.csv`.

**P16** *(approx.)*
> I ran the scripts [logs]. Is everything okay? I got a TensorFlow retracing warning [log]. What's the command for `invariante`?

*Result:* results checked; the warning was harmless; commands `REPRESENTACION=alineada|invariante python3 0X_….py`.

**P17** *(approx.)*
> Should we remove the "quieto" sample? Is the data fixed now? Will the files be overwritten?

*Result:* *quieto* removed (it made the CNN fail with `invariante`: F1 0.52 → 0.94 without it). **`invariante` chosen** (mean F1 by subject 0.932 vs. 0.919 for `alineada`).

---

## Stage 5: Inference GUI and server (December 1)

**P18** *(approx.)*
> Everything is correct, so I want to start with the GUI. You write the code after we discuss the design; I'll test it tomorrow. Inference should run continuously.

*Result:* design discussion: an Inference tab, RPi/ESP32 choice, model selector, Load model, active-model box, prediction panel.

**P19** *(approx.)*
> [design answers] Show the signal as an option; save the predictions to CSV; a 50 % confidence threshold; these colors […]. Can you make a mockup image?

*Result:* mockup image of the inference GUI; design approved.

**P20** *(approx.)*
> So we would send everything related to inference on the control channel, and the data on the data channel? Okay, let's do it like that. We'll use the professor's recommendation with the flash as well.

*Result:* protocol extended with **INFER, LOAD/LOAD_ACK and PRED** on the control channel (`protocol.py`, `data_channel.py`, `acquisition.py`); **Claude wrote `inferencia.py`** (model engine, inference worker thread, prediction log) and the Inference tab of the GUI (`index.html`, `style.css`, `app.js`); `esp_test.py` extended to simulate the ESP32 (replay of real data, fake predictions).

**P21** *(approx.)*
> Does `esp_test` actually do something? Loading a model keeps saying "Loading…". I got this error [screenshot: `KeyError: 'clases'`].

*Result:* bug fixed: the old preprocessing JSON had no class list and the exception stopped the acquisition thread. Fallback for the classes, errors reported to the page, `"clases"` added to script 01's JSON.

**P22** *(approx.)*
> So the solution is just to retrain everything? Is there a command to do everything at once? And if I want to add more data, or "quieto"?

*Result:* one-line retraining commands; steps to add data or classes.

---

## Stage 6: RPi deployment and ESP32 inference (December 2)

**P23** *(approx.)*
> The next step is trying inference, right? Should I run the server on the RPi? What does step 2 do? What is "freeze"? [pip freeze output] What's the install command for the RPi?

*Result:* deployment instructions (rsync, venv with the same library versions as the Mac, run `web_server.py` without `--test`).

**P24**
> Could you add the step 2 part? The code to be able to use the ESP32 inference. Feel free to ask me something before starting.

**P25** *(approx.)*
> 1. It's next week, but I'd like to finish everything now. 2. Between (a) and (b), which one is the best option, from an accuracy point of view? 3. Yes. 4. `invariante`: let's use it.

**P26**
> Okay, implement (a), then.

*Result (P24–P26):* **Claude implemented inference on the ESP32 with the model sent over the socket and stored in flash:**
- `05_entrenar_esp32.py` also writes one `.bin` per model (header, array table, data, CRC-32) and a test file;
- **`ml_runtime.c`/`.h`**: the professor's `ml_inferencia.c` algorithms, adapted to read the weights from the `.bin` in flash, plus the orientation correction in C and the SVM confidence as the fraction of duels won;
- **`prueba_bin`**: compiles `ml_runtime.c` on the PC and compares it with Python for the six models;
- firmware (`Homework2/esp32`, based on our Homework 1 firmware): `modelo` flash partition, LOAD/INFER/PRED handling, ring buffer and inference task;
- server: error messages for rejected models, class names read from the `.bin`.
Verified: `prueba_bin` 128/128 identical for all models; firmware builds with ESP-IDF 6.1; end-to-end test with `esp_test.py`.

---

## Stage 7: Testing on the real hardware (December 2)

**P27**
> I got this problem. [screenshot: `snprintf` undeclared when building `prueba_pc` and `prueba_bin`]

*Result:* macOS issue: `-D_POSIX_C_SOURCE=199309L` hides `snprintf`. Changed to `200809L` in both Makefiles.

**P28**
> So, is everything okay so far?

*Result:* Claude compiled both tests and ran them on our model files: `prueba_pc` and `prueba_bin` both "RESULTADO: OK" (RF7).

**P29**
> With this build, can I still do everything else with the ESP32 (inference on the Raspberry Pi and recording the data)?

*Result:* confirmed: without INFER, sessions behave as in Homework 1.

**P30**
> I got this […] [CMake: `xtensa-esp32s3-elf-gcc` not found in the PATH]. Is it a problem with the ESP32?

**P31**
> I'm still getting the same error. [screenshot]

*Result (P30–P31):* the ESP-IDF environment was not activated / the toolchain was missing; commands to install and export ESP-IDF and rebuild.

**P32**
> Ah, I'm sorry. I don't have the ESP32 connected. I'll test the code on my Mac only, then.

**P33**
> Is everything okay? [screenshot of the GUI in ESP32 mode with `esp_test`]

*Result (P32–P33):* the full flow (real `.bin` loaded, predictions every second, signal on) checked with the simulator.

**P34**
> I got this error. [CMake: `idf_component_register` unknown]

*Result:* `idf.py` had been run inside `main/`; instructions to clean and build from the project folder.

**P35**
> Okay, can you check whether the flash went okay?

*Result:* Claude read the build logs and decoded the flashed partition table: build, flash and the `modelo` partition all correct.

**P36**
> Could you write the terminal commands to copy everything safely to the Raspberry Pi? It was with rsync, right?

**P37**
> Do I have to set up the environment on the Raspberry Pi again?

*Result (P36–P37):* `rsync` commands without `--delete` (server, RPi models, `.bin` files); how to check the library versions in the RPi's venv.

**P38**
> The Inference tab doesn't work, and I don't know why. [screenshot: "Could not load the model: No module named 'matplotlib'"]

*Result:* ESP32 inference worked on the real board (Random Forest, ~84 ms per window). The RPi error was a missing package: `pip install matplotlib` in the RPi's venv.

---

## Stage 8: Dataset requirement and time measurements (December 6–7)

**P39**
> I wanted to record my own samples, but I tried the code and it works perfectly without them. It isn't a requirement for the grade, so can I leave the code like that?

*Result:* later corrected by Claude after reading the instructions: RF1 requires at least 2 people and 3 minutes per class and person.

**P40**
> About the time columns: do I have to measure them, or does my code already do it? If it does, how can I get the data?

**P41**
> My Mac is on now: verify everything. For the time data, do I need to turn on the Raspberry Pi, or can you get the data from my Mac somehow?

**P42**
> If I already ran the models yesterday, can I just turn on my Raspberry Pi and get the data?

**P43**
> I got this error. [rsync: `sensores` not found] / They're in `/home/raccoon/Desktop/TIC/TCP_server/sensores`.

**P44**
> Done. Is this data correct?

**P45**
> So I need to run inference with the 3 deep learning models on each device (the RPi and the ESP32), right?

**P46**
> I did it. Are these files correct? If so, put them in a folder called Inferencia to keep things organized.

*Result (P40–P46):* the code already measures each inference time (GUI, CSV per session, ESP32 monitor). The CSV files were copied from the RPi, checked (15 sessions, 6 models × 2 devices) and moved to `TCP_server/sensores/Inferencia/`. **Inference time table (RF12)** computed from them: e.g. Random Forest 23.5 ms (RPi) / 89.1 ms (ESP32), stacking 40.9 / 432.4 ms; memory from the model files.

**P47**
> Okay, I'll record my samples (since it's part of the grade). How many should I record? / Can I record 3.3 minutes of each activity in one go? / One final question before I start: am I person 1 or 2? I'm S02. The parameters were 200 Hz and ±8 g, right?

*Result:* recording plan for RF1 (≈3.3 min per class and person, same settings, same subject ID); Claude checked the old sessions' settings (200 Hz, ±8 g, TCP).

**P48**
> [6 session CSV files] Are these correct? I recorded 2 sessions of 100 seconds for running. I think there's one of just 3 seconds; that was a mistake. If everything is correct, add them to the Mine folder.

**P49**
> Is it correct now?

*Result (P48–P49):* sessions checked (duration, 200 Hz, ±8 g, no lost samples, plausible signals per activity); the 3-second session excluded; CSV + JSON pairs placed in `TCP_server/sensores/Mine/`.

---

## Stage 9: Documentation (December 9)

**P50**
> Can you give me an md file with all the prompts I used related to the creation of this part of the project? Don't include the ones I studied with.

*Result:* this file.
