"""Acquisition: the thread that talks to the ESP32 for the web page.

It keeps the ESP32's control connection open and, each time the page asks
for it (request_start), runs one session:

    CONFIG -> ACK -> samples (TCP or UDP) -> END

It knows nothing about HTTP or the page. It reports everything through
`hub`, any object with these three methods (web_server.py's Hub):

    hub.update_status(**fields)   the general state changed
    hub.publish(event, data)      something happened: 'session', 'samples', 'summary'
    hub.set_progress(progress)    remember the progress (no event)

So the layers are:
    protocol.py, network.py, control_channel.py, data_channel.py   the network
    storage.py                                                      the files
    acquisition.py                                                  the session logic
    web_server.py + web/                                            the GUI
"""
import math
import queue
import select
import struct
import threading
import time

from datetime import datetime

from protocol import (describe_config, ODR_HZ, STATUS_TEXT, ACK_OK, TRANSPORT_UDP,
                      STOP_BY_COUNT, STOP_BY_TIME, STOP_FMT, STOP_CODE,
                      INFER_FMT, INFER_CODE, LOAD_FMT, LOAD_CODE, LOAD_ACK_FMT,
                      LOAD_ACK_SIZE, LOAD_OK, LOAD_ERRORS, MODEL_IDS)
from control_channel import send_config, receive_ack
from data_channel import (receive_samples_tcp, receive_samples_udp, drain_udp,
                          receive_predictions_only, recv_exact, print_summary, ClientClosed)
from network import CLIENT_TIMEOUT
from storage import CsvWriter
from inferencia import InferenceFeed, PredictionLog, info_esp32, UMBRAL_CONFIANZA

ACK_TIMEOUT = 5.0         # seconds to wait for the ACK after sending CONFIG
LOAD_TIMEOUT = 30.0       # seconds for the ESP32 to store a model in flash and answer
BATCH_PERIOD = 0.1        # seconds between live updates sent to the page


# ---------------------------------------------------------------------------
# LiveFeed: a consumer that sends the samples to the page in batches
# ---------------------------------------------------------------------------
class LiveFeed:
    """Consumer for one session. Instead of one message per sample (up to
    1600 per second), it collects them and sends a batch every BATCH_PERIOD.
    It also keeps the mean and the jitter (standard deviation) of dt."""

    def __init__(self, hub, config):
        self.hub = hub
        self.config = config
        self.t, self.ax, self.ay, self.az = [], [], [], []
        self.last = None              # the newest sample
        self.last_sent = time.monotonic()
        # Running mean and variance of dt, without storing every dt
        # (Welford's method): n values, their mean, and m2 = sum of squared deviations
        self.n_dt = 0
        self.mean_dt = 0.0
        self.m2_dt = 0.0

    def add(self, sample):
        if sample.late:
            return                    # it belongs back in time: the chart only moves forward
        self.last = sample
        self.t.append(round(sample.t_s, 6))
        self.ax.append(round(sample.ax, 4))
        self.ay.append(round(sample.ay, 4))
        self.az.append(round(sample.az, 4))

        if sample.dt_ms is not None:
            self.n_dt += 1
            delta = sample.dt_ms - self.mean_dt
            self.mean_dt += delta / self.n_dt
            self.m2_dt += delta * (sample.dt_ms - self.mean_dt)

        if time.monotonic() - self.last_sent >= BATCH_PERIOD:
            self.flush()

    def progress(self):
        if self.last is None:
            done = 0
        elif self.config.stop_mode == STOP_BY_COUNT:
            done = self.last.seq + 1
        else:
            done = round(self.last.t_s, 2)
        if self.config.stop_mode == STOP_BY_COUNT:
            return {'done': done, 'total': self.config.limit, 'unit': 'samples'}
        return {'done': done, 'total': self.config.limit / 1000, 'unit': 's'}

    def timing(self):
        jitter = math.sqrt(self.m2_dt / (self.n_dt - 1)) if self.n_dt > 1 else None
        return {'mean_ms': self.mean_dt if self.n_dt else None, 'jitter_ms': jitter}

    def flush(self):
        """Send what has been collected since the last batch."""
        self.last_sent = time.monotonic()
        if self.last is None:
            return
        progress = self.progress()
        self.hub.publish('samples', {
            't': self.t, 'ax': self.ax, 'ay': self.ay, 'az': self.az,
            'latest': {'ax': self.last.ax, 'ay': self.last.ay, 'az': self.last.az,
                       'dt_ms': self.last.dt_ms},
            'timing': self.timing(),
            'progress': progress,
        })
        self.hub.set_progress(progress)
        self.t, self.ax, self.ay, self.az = [], [], [], []


# ---------------------------------------------------------------------------
# Acquisition: the thread that talks to the ESP32
# ---------------------------------------------------------------------------
class Acquisition(threading.Thread):
    """The thread that talks to the ESP32. request_start() and request_stop()
    are called from other threads (the web page's requests)."""

    def __init__(self, hub, data_dir, control_listener, data_listener, udp_sock):
        super().__init__(daemon=True)     # daemon: it ends when the program ends
        self.hub = hub
        self.data_dir = data_dir
        self.control_listener = control_listener
        self.data_listener = data_listener
        self.udp_sock = udp_sock
        self.commands = queue.Queue()     # web -> acquisition: ('session', Config, meta)
                                          #                  or ('load', model key, payload)
        self.motor = None                 # inferencia.Motor: the model loaded on the RPi
        self.modelo_esp32 = None          # info of the model the ESP32 has in flash

        # Shared with the web threads, protected by self.lock
        self.lock = threading.Lock()
        self.control = None               # the ESP32's control socket, while connected
        self.busy = False                 # a Start was accepted and is not finished yet
        self.receiving = False            # samples are flowing: Stop makes sense
        self.stop_event = threading.Event()

    # --- Called from the WEB threads ---------------------------------------
    def request_start(self, config, meta):
        """Queue a session. `meta` holds its dataset labels (label, sujeto):
        only the RPi uses them, they are never sent to the ESP32.
        Returns None, or the reason it can't start."""
        with self.lock:
            if self.control is None:
                return "The ESP32 is not connected"
            if self.busy:
                return "A session is already running"
            self.busy = True
        self.commands.put(('session', config, meta))
        return None

    def request_load_esp32(self, clave, payload):
        """Queue sending a model to the ESP32 (Homework 2). Returns None, or
        the reason it can't. The result arrives later as a status update."""
        with self.lock:
            if self.control is None:
                return "The ESP32 is not connected"
            if self.busy:
                return "Wait until the session ends to load a model"
            self.busy = True
        self.commands.put(('load', clave, payload))
        return None

    def request_stop(self):
        """Send STOP to the ESP32. Returns None, or the reason it can't."""
        with self.lock:
            if not self.receiving or self.control is None:
                return "No session is running"
            if self.stop_event.is_set():
                return "Stop was already sent"
            self.stop_event.set()
            # Sending from this thread while the acquisition thread reads the
            # same socket is fine: sending and receiving are independent.
            self.control.sendall(struct.pack(STOP_FMT, STOP_CODE))
        print("STOP sent to the ESP32")
        return None

    # --- The acquisition thread itself -------------------------------------
    def run(self):
        waiting = None                    # a connection accepted but not served yet
        while True:
            if waiting is None:
                waiting = self.control_listener.accept()
            control, address = waiting
            waiting = self.serve_esp(control, address[0])

    def serve_esp(self, control, esp_ip):
        """Keep one ESP32 connected and run the sessions the page asks for.
        Returns a NEW connection if the ESP32 reconnected, otherwise None."""
        print(f"ESP32 connected from {esp_ip}")
        while not self.commands.empty():  # Starts left over from before: ignore them
            self.commands.get_nowait()
        with self.lock:
            self.control = control
            self.busy = False
        self.hub.update_status(state='ready', esp=esp_ip, error=None)

        try:
            with control:
                while True:
                    # Wait for Start, but look at the sockets every 0.2 s
                    try:
                        comando = self.commands.get(timeout=0.2)
                    except queue.Empty:
                        new = self.check_idle(control)
                        if new is not None:
                            print("The ESP32 connected again; dropping the old connection")
                            return new
                        continue
                    if comando[0] == 'load':
                        self.load_model(control, *comando[1:])
                    else:
                        self.run_session(control, esp_ip, *comando[1:])
        except (ConnectionError, TimeoutError, OSError) as e:
            print(f"Lost the ESP32 {esp_ip}: {e}")
            self.hub.update_status(state='waiting', esp=None,
                                   error=f"ESP32 disconnected ({e})")
        finally:
            with self.lock:
                self.control = None
                self.busy = False
        return None

    def check_idle(self, control):
        """While idle, the ESP32 sends nothing. So if its socket becomes
        readable, it closed the connection. Also, a new connection waiting on
        the listener means the ESP32 restarted (RESET) and came back."""
        readable, _, _ = select.select([control, self.control_listener], [], [], 0)
        if self.control_listener in readable:
            return self.control_listener.accept()
        if control in readable and control.recv(1) == b"":
            raise ClientClosed("the ESP32 closed the control connection")
        return None

    def load_model(self, control, clave, payload):
        """Homework 2: send a model to the ESP32 (LOAD + payload) and wait for
        its LOAD_ACK. The ESP32 stores it in flash and uses it from then on."""
        try:
            print(f"Sending model '{clave}' to the ESP32 ({len(payload)} bytes)...")
            self.hub.update_status(error=None, cargando=clave)
            control.settimeout(LOAD_TIMEOUT)
            control.sendall(struct.pack(LOAD_FMT, LOAD_CODE, MODEL_IDS[clave], len(payload))
                            + payload)
            code, status = struct.unpack(LOAD_ACK_FMT, recv_exact(control, LOAD_ACK_SIZE))
            control.settimeout(CLIENT_TIMEOUT)
            if code != LOAD_CODE or status != LOAD_OK:
                motivo = LOAD_ERRORS.get(status, f"status {status}")
                raise ValueError(f"the ESP32 rejected the model: {motivo}")
            self.modelo_esp32 = {**info_esp32(clave, payload), 'bytes': len(payload),
                                 'cargado': datetime.now().strftime("%H:%M:%S")}
            print(f"Model '{clave}' active on the ESP32")
            self.hub.update_status(modelo_esp32=self.modelo_esp32, cargando=None)
        except (ConnectionError, TimeoutError, OSError):
            self.hub.update_status(cargando=None)
            raise                                  # serve_esp() drops the ESP32
        except Exception as e:                     # noqa: BLE001 - never kill this thread
            self.hub.update_status(error=f"Model not loaded: {e}", cargando=None)
        finally:
            with self.lock:
                self.busy = False

    def run_session(self, control, esp_ip, config, meta):
        """One session: CONFIG, ACK, samples, END.
        Homework 2: meta['modo'] == 'inferencia' -> no CSV of samples; the
        windows are classified on the RPi (InferenceFeed) or on the ESP32
        (PRED messages on the control channel), and every prediction goes to
        the page and to a PredictionLog CSV."""
        use_udp = config.transport == TRANSPORT_UDP
        inferencia = meta.get('modo') == 'inferencia'
        self._inferencia = inferencia     # for the summary note
        settings = {**describe_config(config), **meta}   # the page also shows the labels
        self.stop_event.clear()
        summary = {}                      # filled by the finisher summary.update

        try:
            # 0. UDP: throw away datagrams left from a previous session
            if use_udp:
                drain_udp(self.udp_sock)

            # 1. CONTROL: configure the ESP32 (INFER first if it must classify)
            control.settimeout(ACK_TIMEOUT)
            if inferencia and meta['donde'] == 'esp32':
                control.sendall(struct.pack(INFER_FMT, INFER_CODE, 1 if meta['signal'] else 0))
            send_config(control, config)
            status = receive_ack(control)          # TimeoutError if it doesn't answer
            control.settimeout(CLIENT_TIMEOUT)
            if status != ACK_OK:
                reason = STATUS_TEXT.get(status, f"unknown status {status}")
                print(f"ESP32 rejected the config ({reason})")
                self.hub.update_status(state='error', config=settings,
                                       error=f"ESP32 rejected the config: {reason}")
                return

            # 2. DATA: outputs for this session
            live = LiveFeed(self.hub, config)
            on_prediction = None
            if not inferencia:
                writer = CsvWriter(config, self.data_dir, meta)
                path = writer.csv_path
                consumers = [writer.write, live.add]
                finishers = [writer.close, print_summary, summary.update]
            else:
                log = PredictionLog(self.data_dir, meta['donde'], meta['modelo'])
                path = log.path
                on_result = self.publisher(log, meta)
                consumers = [live.add]
                finishers = [print_summary, summary.update, log.close]
                if meta['donde'] == 'rpi':
                    feed = InferenceFeed(self.motor, on_result)
                    consumers.append(feed.add)
                    finishers.insert(0, feed.close)   # finish the last windows first
                else:
                    clases = self.modelo_esp32['clases']

                    def on_prediction(i, confianza, t_us):
                        clase = clases[i] if i < len(clases) else f"#{i}"
                        on_result(clase, confianza, t_us / 1000)
            file = f"{path.parent.name}/{path.name}"

            self.hub.publish('session', {
                'config': settings,
                'file': file,
                'expected_interval_ms': 1000 / ODR_HZ[config.odr_code],
            })
            self.hub.update_status(state='running', error=None, config=settings,
                                   file=file, progress=live.progress())
            with self.lock:
                self.receiving = True
            print(f"Session started: {settings}")

            try:
                if inferencia and meta['donde'] == 'esp32' and not meta['signal']:
                    # Only predictions: the ESP32 opens no data connection
                    receive_predictions_only(control, config, finishers, on_prediction,
                                             CLIENT_TIMEOUT)
                elif use_udp:
                    receive_samples_udp(self.udp_sock, control, esp_ip, config,
                                        consumers, finishers, on_prediction)
                else:
                    data, data_address = self.data_listener.accept()
                    with data:
                        if data_address[0] != esp_ip:
                            raise ConnectionError(f"unexpected data connection from {data_address[0]}")
                        data.settimeout(CLIENT_TIMEOUT)
                        receive_samples_tcp(data, control, config, consumers, finishers,
                                            on_prediction)
            finally:
                with self.lock:
                    self.receiving = False
                live.flush()                       # the last few samples

            self.publish_summary(summary, config, live, file, problem=None)
            if summary['result'] == 'failed':
                self.hub.update_status(state='error', error="The ESP32 ended the session "
                                       "early: its sensor or its sending failed")
            else:
                self.hub.update_status(state='finished', error=None)

        except (ConnectionError, TimeoutError, OSError) as e:
            # Tell the page what happened, then let serve_esp() drop the ESP32
            if summary:
                self.publish_summary(summary, config, live, file, problem=str(e))
            raise
        finally:
            with self.lock:
                self.busy = False

    def publisher(self, log, meta):
        """on_result(clase, confianza, ms) for one inference session: save the
        prediction and send it to the page ('prediccion' event)."""
        def on_result(clase, confianza, ms):
            contadores = log.registrar(clase, confianza, ms)
            self.hub.publish('prediccion', {
                'clase': clase, 'confianza': confianza, 'ms': ms,
                'baja': confianza < UMBRAL_CONFIANZA,
                'donde': meta['donde'], 'modelo': meta['nombre'], **contadores,
            })
        return on_result

    def publish_summary(self, stats, config, live, file, problem):
        """Send the final counters, with a one-line note on how it ended
        (stats['result'] comes from the ESP32's END, see data_channel.py)."""
        progress = live.progress()
        reached = f"{progress['done']} / {progress['total']:g} {progress['unit']}"
        result = stats['result']
        if config.stop_mode == STOP_BY_TIME and progress['unit'] == 's':
            segundos = int(progress['done'])         # Homework 2: elapsed as mm:ss
            reached_inf = f"{segundos // 60:02d}:{segundos % 60:02d}"
        if result == 'interrupted':
            note = f"Interrupted: {problem or 'no END from the ESP32'}"
        elif result == 'stopped' and getattr(self, '_inferencia', False):
            note = f"Stopped by user after {reached_inf}"
        elif result == 'stopped':
            note = f"Stopped by user at {reached}"
        elif result == 'failed':
            note = f"Ended early by the ESP32 at {reached}"
        elif config.stop_mode == STOP_BY_TIME:
            note = f"Completed: {stats['expected']} samples in {config.limit / 1000:g} s"
        else:
            note = "Completed"
        self.hub.publish('summary', {**stats, 'file': file, 'note': note})
