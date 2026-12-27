import os
import json
import time
import struct
import select
import signal
import logging
import threading
import queue
import vision_nocturne

from logging.handlers import RotatingFileHandler
from imou_dvrip import DvripClient, _recvn
import paho.mqtt.client as mqtt

# ==================================================
# CONFIGURATION
# ==================================================

with open("/app/config.json", encoding="utf-8") as f:
    CONFIG = json.load(f)

CAMERA_IP = CONFIG["camera_ip"]
CAMERA_USER = CONFIG["camera_user"]
CAMERA_PASSWORD = CONFIG["camera_password"]

MQTT_HOST = CONFIG["mqtt_host"]
MQTT_PORT = CONFIG["mqtt_port"]

PERSON_CODE = str(CONFIG["person_code"])
ANIMAL_CODE = str(CONFIG["animal_code"])

BASE = "imou/veranda"
DISCOVERY = "homeassistant"
KEEPALIVE_INTERVAL = 10
KEEPALIVE_TIMEOUT = 30
RECONNECT_DELAY = 15

# ==================================================
# JOURNALISATION
# ==================================================

os.makedirs("/app/logs", exist_ok=True)

logger = logging.getLogger("imou-dvrip")
logger.setLevel(logging.INFO)

formatter = logging.Formatter(
    "%(asctime)s | %(levelname)s | %(message)s"
)

file_handler = RotatingFileHandler(
    "/app/logs/bridge.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=3
)

file_handler.setFormatter(formatter)

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)

logger.addHandler(file_handler)
logger.addHandler(console_handler)

# ==================================================
# ETATS
# ==================================================

stop_event = threading.Event()
state_lock = threading.RLock()

camera_connected = False
ptz_lock = threading.Lock()
ptz_thread = None
PTZ_DIRECTIONS = {"droite": "Right", "gauche": "Left", "haut": "Up", "bas": "Down"}
PTZ_TOPIC = BASE + "/ptz/"
TRACK = BASE + "/suivi_intelligent"
track_queue = queue.Queue(maxsize=1)
track_thread = None
track_state = None
TRACK_POLL = 30

LIGHT = BASE + "/lumiere_blanche"
light_queue = queue.Queue(maxsize=1)
light_state = None
light_thread = None

VISION = BASE + "/vision_nocturne"
VISION_MODES = {
    "Désactivé": ("OFF", False),
    "Couleurs": ("OFF", True),
    "Infrarouge": ("ON", False),
    "Intelligent": ("AUTO", False)
}
vision_queue = queue.Queue(maxsize=1)
vision_lock = threading.RLock()
vision_state = None
vision_thread = None

SIREN = BASE + "/sirene"
SIREN_DURATION = max(1, min(30, int(CONFIG.get("siren_duration", 2))))
siren_queue = queue.Queue(maxsize=1)
siren_cancel = threading.Event()
siren_state = None
siren_thread = None

active = {
    "personne": set(),
    "animal": set(),
    "mouvement": set()
}

SENSORS = {
    "personne": ("Personne", "occupancy"),
    "animal": ("Animal", "occupancy"),
    "mouvement": ("Mouvement", "motion"),
    "personne_objectif_0": ("Personne objectif 0", "occupancy"),
    "personne_objectif_1": ("Personne objectif 1", "occupancy"),
    "animal_objectif_0": ("Animal objectif 0", "occupancy"),
    "animal_objectif_1": ("Animal objectif 1", "occupancy"),
    "dvrip_connexion": ("DVRIP connexion", "connectivity")
}

# ==================================================
# MQTT
# ==================================================

mq = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id="imou-dvrip-veranda"
)

mq.will_set(
    BASE + "/bridge/availability",
    "offline",
    qos=1,
    retain=True
)

mq.reconnect_delay_set(min_delay=2, max_delay=60)


def publish(topic, payload):
    return mq.publish(
        topic,
        payload,
        qos=1,
        retain=True
    )


def publish_discovery():
    for key, (name, device_class) in SENSORS.items():

        availability = [
            {
                "topic": BASE + "/bridge/availability"
            }
        ]

        if key != "dvrip_connexion":
            availability.append({
                "topic": BASE + "/camera/availability"
            })

        config = {
            "name": name,
            "unique_id": "imou_veranda_" + key,
            "default_entity_id": "binary_sensor.veranda_" + key,
            "state_topic": BASE + "/" + key + "/state",
            "payload_on": "ON",
            "payload_off": "OFF",
            "device_class": device_class,
            "availability": availability,
            "availability_mode": "all",
            "device": {
                "identifiers": ["imou_veranda_dvrip"],
                "name": "Véranda Imou DVRIP",
                "manufacturer": "Imou",
                "model": "Ranger Dual Pro"
            }
        }

        if key == "dvrip_connexion":
            config["entity_category"] = "diagnostic"

        publish(
            DISCOVERY + "/binary_sensor/imou_veranda/"
            + key + "/config",
            json.dumps(config, ensure_ascii=False)
        )


    for key in PTZ_DIRECTIONS:
        config = {
            "name": "PTZ " + key,
            "unique_id": "imou_veranda_ptz_" + key,
            "default_entity_id": "button.veranda_ptz_" + key,
            "command_topic": PTZ_TOPIC + key + "/set",
            "payload_press": "PRESS",
            "qos": 0,
            "retain": False,
            "availability": [
                {"topic": BASE + "/bridge/availability"},
                {"topic": BASE + "/camera/availability"}
            ],
            "availability_mode": "all",
            "device": {
                "identifiers": ["imou_veranda_dvrip"],
                "name": "Véranda Imou DVRIP",
                "manufacturer": "Imou",
                "model": "Ranger Dual Pro"
            }
        }
        publish(DISCOVERY + "/button/imou_veranda/ptz_" + key + "/config",
                json.dumps(config, ensure_ascii=False))



    config = {
        "name": "Suivi intelligent",
        "unique_id": "imou_veranda_suivi_intelligent",
        "default_entity_id": "switch.veranda_suivi_intelligent",
        "command_topic": TRACK + "/set",
        "state_topic": TRACK + "/state",
        "payload_on": "ON", "payload_off": "OFF",
        "optimistic": False, "retain": False, "qos": 1,
        "availability": [
            {"topic": BASE + "/bridge/availability"},
            {"topic": BASE + "/camera/availability"},
            {"topic": TRACK + "/availability"}
        ],
        "availability_mode": "all",
        "device": {"identifiers": ["imou_veranda_dvrip"],
                   "name": "Véranda Imou DVRIP", "manufacturer": "Imou",
                   "model": "Ranger Dual Pro"}
    }
    publish(DISCOVERY + "/switch/imou_veranda/suivi_intelligent/config",
            json.dumps(config, ensure_ascii=False))
    publish_light_discovery()
    publish_siren_discovery()
    publish_vision_discovery()


def publish_vision_discovery():
    config = {
        "name": "Vision nocturne",
        "unique_id": "imou_veranda_vision_nocturne",
        "default_entity_id": "select.veranda_vision_nocturne",
        "command_topic": VISION + "/set",
        "state_topic": VISION + "/state",
        "options": list(VISION_MODES),
        "optimistic": False,
        "retain": False,
        "qos": 1,
        "availability": [
            {"topic": BASE + "/bridge/availability"},
            {"topic": BASE + "/camera/availability"}
        ],
        "availability_mode": "all",
        "device": {
            "identifiers": ["imou_veranda_dvrip"],
            "name": "Véranda Imou DVRIP",
            "manufacturer": "Imou",
            "model": "Ranger Dual Pro"
        }
    }
    publish(
        DISCOVERY + "/select/imou_veranda/vision_nocturne/config",
        json.dumps(config, ensure_ascii=False)
    )


VISION_STATE_FILE = "/app/vision_nocturne_state.json"


def save_vision_mode(mode):
    try:
        temporary = VISION_STATE_FILE + ".tmp"
        with open(temporary, "w") as f:
            json.dump({"mode": mode}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, VISION_STATE_FILE)
        logger.info("Vision nocturne memorisee : %s", mode)
    except Exception as exc:
        logger.warning("Memorisation vision : %s", type(exc).__name__)


def load_vision_mode():
    try:
        with open(VISION_STATE_FILE) as f:
            mode = json.load(f).get("mode")
        if mode in VISION_MODES:
            return mode
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning("Lecture vision : %s", type(exc).__name__)
    return None


def publish_vision(value):
    global vision_state
    vision_state = value
    publish(VISION + "/state", value or "")


def vision_operation(mode):
    with vision_lock:
        if not camera_connected or stop_event.is_set():
            return

        ircut, white = VISION_MODES[mode]

        try:
            if not white:
                light_operation(False)
                if light_state is not False:
                    raise RuntimeError("Extinction non confirmee")

            vision_nocturne.set_mode(ircut)

            if white:
                light_operation(True)
                if light_state is not True:
                    raise RuntimeError("Eclairage non confirme")

            if not camera_connected:
                raise RuntimeError("Camera deconnectee")

            save_vision_mode(mode)
            publish_vision(mode)
            logger.info("Vision nocturne : %s", mode)

        except Exception as exc:
            publish_vision(None)
            logger.warning(
                "Vision nocturne : %s",
                type(exc).__name__
            )


def vision_loop():
    restore_pending = True

    while not stop_event.is_set():
        try:
            mode = vision_queue.get(timeout=1)
        except queue.Empty:
            if restore_pending and camera_connected:
                with vision_lock:
                    restore_pending = False
                    saved = load_vision_mode()
                    if saved is not None:
                        logger.info("Restauration vision nocturne : %s", saved)
                        vision_operation(saved)
            continue

        restore_pending = False
        vision_operation(mode)


def publish_light_discovery():
    config = {
        "name": "Lumière blanche",
        "unique_id": "imou_veranda_ptz_lumiere_blanche",
        "default_entity_id": "light.veranda_ptz_lumiere_blanche",
        "command_topic": LIGHT + "/set",
        "state_topic": LIGHT + "/state",
        "payload_on": "ON",
        "payload_off": "OFF",
        "optimistic": False,
        "retain": False,
        "qos": 1,
        "availability": [
            {"topic": BASE + "/bridge/availability"},
            {"topic": BASE + "/camera/availability"}
        ],
        "availability_mode": "all",
        "device": {
            "identifiers": ["imou_veranda_dvrip"],
            "name": "Véranda Imou DVRIP",
            "manufacturer": "Imou",
            "model": "Ranger Dual Pro"
        }
    }

    publish(
        DISCOVERY + "/light/imou_veranda/lumiere_blanche/config",
        json.dumps(config, ensure_ascii=False)
    )


def publish_light(value):
    global light_state
    with state_lock:
        light_state = value if camera_connected else None
        publish(
            LIGHT + "/state",
            "" if light_state is None else
            ("ON" if light_state else "OFF")
        )


def light_operation(target):
    for attempt in range(3):
        if stop_event.is_set() or not camera_connected:
            return

        if not ptz_lock.acquire(timeout=5):
            continue

        client = None

        try:
            if stop_event.is_set() or not camera_connected:
                return

            client = DvripClient(
                CAMERA_IP,
                CAMERA_USER,
                CAMERA_PASSWORD,
                timeout=5
            )

            client.login()

            params = {
                "channel": 0,
                "info": [{
                    "Type": 1,
                    "IO": 1 if target else 2,
                    "TriggerMode": 2
                }]
            }

            for retry in range(3):
                if stop_event.is_set() or not camera_connected:
                    return

                result = client.rpc(
                    "CoaxialControlIO.control",
                    params
                )

                if result.get("result") is True:
                    publish_light(target)
                    logger.info(
                        "Lumiere blanche : commande %s acceptee",
                        "ON" if target else "OFF"
                    )
                    return

                logger.warning(
                    "Lumiere blanche : commande refusee %s",
                    result.get("error")
                )

                if stop_event.wait(1):
                    return

        except Exception as exc:
            logger.warning(
                "Lumiere blanche : %s",
                type(exc).__name__
            )

        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                ptz_lock.release()

        if stop_event.wait(1):
            return

    publish_light(None)
    logger.warning("Lumiere blanche : etat inconnu")


def light_loop():
    while not stop_event.is_set():
        try:
            target = light_queue.get(timeout=1)
        except queue.Empty:
            continue

        if camera_connected:
            with vision_lock:
                light_operation(target)
                save_vision_mode(None)
                publish_vision(None)


def publish_siren_discovery():
    config = {
        "name": "Sirene",
        "unique_id": "imou_veranda_ptz_sirene",
        "default_entity_id": "siren.veranda_ptz_sirene",
        "command_topic": SIREN + "/set",
        "command_template": "{{ value }}",
        "support_duration": False,
        "support_volume_set": False,
        "state_topic": SIREN + "/state",
        "payload_on": "ON",
        "payload_off": "OFF",
        "optimistic": False,
        "retain": False,
        "qos": 1,
        "availability": [
            {"topic": BASE + "/bridge/availability"},
            {"topic": BASE + "/camera/availability"}
        ],
        "availability_mode": "all",
        "device": {
            "identifiers": ["imou_veranda_dvrip"],
            "name": "Véranda Imou DVRIP",
            "manufacturer": "Imou",
            "model": "Ranger Dual Pro"
        }
    }

    publish(
        DISCOVERY + "/siren/imou_veranda/sirene/config",
        json.dumps(config, ensure_ascii=False)
    )


def publish_siren(value):
    global siren_state

    with state_lock:
        siren_state = value

        publish(
            SIREN + "/state",
            "" if value is None else
            ("ON" if value else "OFF")
        )


def siren_rpc(client, target):
    params = {
        "channel": 0,
        "info": [{
            "Type": 2,
            "IO": 1 if target else 2,
            "TriggerMode": 2
        }]
    }

    for attempt in range(3):
        result = client.rpc(
            "CoaxialControlIO.control",
            params
        )

        if result.get("result") is True:
            publish_siren(target)
            logger.info(
                "Sirene : commande %s acceptee",
                "ON" if target else "OFF"
            )
            return True

        time.sleep(0.5)

    return False


def siren_operation(target):
    client = None
    confirmed_off = False

    with ptz_lock:
        try:
            if target and (
                stop_event.is_set()
                or siren_cancel.is_set()
                or not camera_connected
            ):
                return True

            client = DvripClient(
                CAMERA_IP,
                CAMERA_USER,
                CAMERA_PASSWORD,
                timeout=5
            )

            client.login()

            if target:
                try:
                    if (
                        not stop_event.is_set()
                        and not siren_cancel.is_set()
                        and siren_rpc(client, True)
                    ):
                        deadline = time.monotonic() + SIREN_DURATION

                        while (
                            time.monotonic() < deadline
                            and not stop_event.is_set()
                            and not siren_cancel.is_set()
                            and camera_connected
                        ):
                            siren_cancel.wait(0.1)

                finally:
                    confirmed_off = siren_rpc(client, False)

            else:
                confirmed_off = siren_rpc(client, False)

        except Exception as exc:
            logger.error(
                "Sirene : %s",
                type(exc).__name__
            )

        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    if not confirmed_off:
        publish_siren(None)
        logger.error(
            "Sirene : arret non confirme, nouvelle tentative"
        )

    return confirmed_off


def siren_loop():
    pending_off = False

    while not stop_event.is_set():
        if pending_off:
            pending_off = not siren_operation(False)

            if pending_off:
                stop_event.wait(1)

            continue

        try:
            target = siren_queue.get(timeout=0.5)
        except queue.Empty:
            continue

        pending_off = not siren_operation(target)

    if pending_off or siren_state is True:
        siren_operation(False)


def publish_track(value):
    global track_state
    with state_lock:
        track_state = value if camera_connected else None
        if track_state is not None:
            publish(TRACK + "/state", "ON" if track_state else "OFF")
        publish(TRACK + "/availability", "online" if track_state is not None else "offline")


def read_track(client):
    for attempt in range(5):
        result = client.rpc("configManager.getConfig", {"name": "LeSmartTrack"})
        table = (result.get("params") or {}).get("table")
        if (result.get("result") is True and isinstance(table, list)
                and len(table) == 1 and isinstance(table[0], dict)
                and type(table[0].get("Enable")) is bool):
            return table
        logger.warning("Lecture suivi %s/5 : result=%s error=%s", attempt + 1,
                       result.get("result"), result.get("error"))
        if stop_event.wait(1):
            break
    raise RuntimeError("Lecture suivi non confirmée")


def track_operation(target):
    for attempt in range(2 if target is None else 5):
        if stop_event.is_set() or not camera_connected:
            return
        if not ptz_lock.acquire(timeout=1):
            continue
        client = None
        try:
            client = DvripClient(CAMERA_IP, CAMERA_USER, CAMERA_PASSWORD, timeout=5)
            client.login()
            table = read_track(client)
            if target is not None and table[0]["Enable"] != target:
                if stop_event.is_set() or not camera_connected:
                    return
                table[0]["Enable"] = target
                result = client.rpc("configManager.setConfig", {"name": "LeSmartTrack", "table": table})
                if result.get("result") is not True:
                    logger.warning("Écriture suivi refusée : %s", result.get("error"))
            actual = read_track(client)[0]["Enable"] if target is not None else table[0]["Enable"]
            publish_track(actual)
            logger.info("Suivi intelligent : %s confirmé", actual)
            if target is None or actual == target:
                return
        except Exception as exc:
            logger.warning("Suivi intelligent session %s : %s : %s", attempt + 1, type(exc).__name__, str(exc))
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                ptz_lock.release()
        if stop_event.wait(2):
            return
    publish_track(None)
    logger.warning("Suivi intelligent : état non confirmé")


def track_loop():
    next_poll = 0
    while not stop_event.is_set():
        try:
            target = track_queue.get(timeout=1)
        except queue.Empty:
            if not camera_connected:
                next_poll = 0
                continue
            if time.monotonic() < next_poll:
                continue
            target = None
        if camera_connected:
            track_operation(target)
        next_poll = time.monotonic() + TRACK_POLL


def ptz_move(direction):
    client = DvripClient(CAMERA_IP, CAMERA_USER, CAMERA_PASSWORD, timeout=3)
    try:
        if stop_event.is_set():
            return
        client.login()
        obj = client.rpc("ptz.factory.instance", {"channel": 0}).get("result")
        if type(obj) is not int or obj <= 0:
            raise RuntimeError("Instance PTZ indisponible")
        params = {"channel": 0, "code": direction, "arg1": 0, "arg2": 2, "arg3": 0}
        if stop_event.is_set():
            return
        try:
            if client.rpc("ptz.start", params, {"object": obj}).get("result") is not True:
                raise RuntimeError("PTZ start refusé")
            stop_event.wait(0.5)
        finally:
            if client.rpc("ptz.stop", params, {"object": obj}).get("result") is not True:
                raise RuntimeError("PTZ stop non confirmé")
        logger.info("PTZ %s : OK", direction)
    except Exception as exc:
        logger.error("PTZ %s : %s ; vérifier arrêt moteur", direction, type(exc).__name__)
    finally:
        try:
            client.close()
        finally:
            ptz_lock.release()


def publish_states():
    with state_lock:
        states = {
            "personne": bool(active["personne"]),
            "animal": bool(active["animal"]),
            "mouvement": bool(active["mouvement"]),
            "personne_objectif_0": 0 in active["personne"],
            "personne_objectif_1": 1 in active["personne"],
            "animal_objectif_0": 0 in active["animal"],
            "animal_objectif_1": 1 in active["animal"],
            "dvrip_connexion": camera_connected
        }

        for key, value in states.items():
            publish(
                BASE + "/" + key + "/state",
                "ON" if value else "OFF"
            )


def set_camera_connected(value):
    global camera_connected

    with state_lock:
        camera_connected = value

        for indexes in active.values():
            indexes.clear()

        if not value:
            publish_track(None)
            publish_light(None)
            publish_vision(None)
            siren_cancel.set()
            publish(BASE + "/camera/availability", "offline")

        publish_states()

        if value:
            publish(BASE + "/camera/availability", "online")


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        logger.error("Connexion MQTT refusée : %s", reason_code)
        return

    logger.info("Connexion MQTT OK")

    client.subscribe(DISCOVERY + "/status", qos=1)
    client.subscribe(PTZ_TOPIC + "+/set", qos=0)
    client.subscribe(TRACK + "/set", qos=1)
    client.subscribe(LIGHT + "/set", qos=1)
    client.subscribe(SIREN + "/set", qos=1)
    client.subscribe(VISION + "/set", qos=1)

    with state_lock:
        publish_discovery()
        publish_states()

        publish(
            BASE + "/camera/availability",
            "online" if camera_connected else "offline"
        )

        publish_track(track_state)
        publish_light(light_state)
        publish_siren(siren_state)
        publish_vision(vision_state)
        publish(BASE + "/bridge/availability", "online")


def on_disconnect(client, userdata, flags, reason_code, properties):
    logger.warning("Déconnexion MQTT : %s", reason_code)


def on_message(client, userdata, message):
    global ptz_thread

    if message.topic == VISION + "/set":
        if message.retain or stop_event.is_set() or not camera_connected:
            return

        mode = message.payload.decode("utf-8", errors="replace")

        if mode not in VISION_MODES:
            return

        try:
            vision_queue.get_nowait()
        except queue.Empty:
            pass

        try:
            vision_queue.put_nowait(mode)
        except queue.Full:
            pass

        return

    if message.topic == SIREN + "/set":
        if (
            message.retain
            or message.payload not in (b"ON", b"OFF")
            or stop_event.is_set()
        ):
            return

        if message.payload == b"OFF":
            siren_cancel.set()

            try:
                siren_queue.get_nowait()
            except queue.Empty:
                pass

            try:
                siren_queue.put_nowait(False)
            except queue.Full:
                pass

        elif camera_connected and siren_state is not True:
            siren_cancel.clear()

            try:
                siren_queue.put_nowait(True)
            except queue.Full:
                pass

        return

    if message.topic == LIGHT + "/set":
        if (message.retain
                or message.payload not in (b"ON", b"OFF")
                or stop_event.is_set()
                or not camera_connected):
            return

        try:
            light_queue.put_nowait(message.payload == b"ON")
        except queue.Full:
            try:
                light_queue.get_nowait()
            except queue.Empty:
                pass
            light_queue.put_nowait(message.payload == b"ON")

        return

    if message.topic == TRACK + "/set":
        if message.retain or message.payload not in (b"ON", b"OFF") or stop_event.is_set() or not camera_connected:
            return
        try:
            track_queue.put_nowait(message.payload == b"ON")
        except queue.Full:
            try:
                track_queue.get_nowait()
            except queue.Empty:
                pass
            track_queue.put_nowait(message.payload == b"ON")
        return
    if message.topic.startswith(PTZ_TOPIC):
        if message.retain or message.payload != b"PRESS" or stop_event.is_set():
            return
        key = message.topic[len(PTZ_TOPIC):].removesuffix("/set")
        if key not in PTZ_DIRECTIONS or message.topic != PTZ_TOPIC + key + "/set":
            return
        with state_lock:
            if not camera_connected:
                return
        if not ptz_lock.acquire(blocking=False):
            logger.info("PTZ occupé : commande ignorée")
            return
        try:
            ptz_thread = threading.Thread(target=ptz_move, args=(PTZ_DIRECTIONS[key],), daemon=True)
            ptz_thread.start()
        except Exception:
            ptz_lock.release()
            logger.exception("Impossible de démarrer le thread PTZ")
        return
    if message.topic == DISCOVERY + "/status" and message.payload == b"online":
        logger.info("Home Assistant en ligne : MQTT Discovery")
        publish_discovery()
        publish_states()


mq.on_connect = on_connect
mq.on_disconnect = on_disconnect
mq.on_message = on_message

# ==================================================
# EVENEMENTS DVRIP
# ==================================================


def handle_event(event):

    if not isinstance(event, dict):
        return

    code = event.get("Code")
    action = event.get("Action")

    try:
        index = int(event.get("Index", 0))
    except (ValueError, TypeError):
        logger.warning("Index DVRIP invalide")
        return

    data = event.get("Data") or {}

    if not isinstance(data, dict):
        data = {}

    intelligent_code = str(data.get("event", ""))

    category = None

    if code == "VideoMotion":
        category = "mouvement"

    elif code == "Intelligent":

        if intelligent_code == PERSON_CODE:
            category = "personne"

        elif intelligent_code == ANIMAL_CODE:
            category = "animal"

    if category is None:
        logger.info(
            "Evenement non classe : Code=%s Event=%s "
            "Index=%s Action=%s",
            code, intelligent_code, index, action
        )
        return

    if action not in ("Start", "Stop"):
        logger.info(
            "Action non geree : %s | %s",
            category, action
        )
        return

    with state_lock:

        if action == "Start":
            active[category].add(index)

        elif action == "Stop":
            active[category].discard(index)

        logger.info(
            "%s | objectif=%s | %s | actifs=%s",
            category.upper(),
            index,
            action,
            sorted(active[category])
        )

        publish_states()


def handle_message(message):

    if not isinstance(message, dict):
        return

    if message.get("method") != "client.notifyEventStream":
        return

    params = message.get("params") or {}

    for event in params.get("eventList", []):
        handle_event(event)

# ==================================================
# ENVOI DVRIP ASYNCHRONE
# Code issu du test de 30 minutes
# ==================================================


def envoyer(client, method, params):

    client._rid += 1
    rid = client._rid

    data = json.dumps({
        "method": method,
        "params": params,
        "id": rid,
        "session": client.session_id
    }).encode("latin-1")

    header = (
        struct.pack(">I", 0xF6000000)
        + struct.pack("<I", len(data))
        + struct.pack("<I", rid)
        + struct.pack("<I", 0)
        + struct.pack("<I", len(data))
        + struct.pack("<I", 0)
        + struct.pack("<I", client.session_id)
        + struct.pack("<I", 0)
    )

    client.sock.sendall(header + data)

    return rid

# ==================================================
# CONNEXION CAMERA
# ==================================================


def camera_loop():

    while not stop_event.is_set():

        client = DvripClient(
            CAMERA_IP,
            CAMERA_USER,
            CAMERA_PASSWORD,
            timeout=5
        )

        try:
            logger.info("Connexion DVRIP à %s", CAMERA_IP)

            client.login()

            logger.info("Authentification DVRIP OK")

            result = client.rpc(
                "eventManager.attach",
                {"codes": ["All"]}
            )

            if not result.get("result"):
                raise RuntimeError("Souscription refusée")

            logger.info("Souscription DVRIP OK")

            set_camera_connected(True)

            last_keepalive = time.monotonic()
            last_reply = last_keepalive
            pending = set()

            while not stop_event.is_set():

                now = time.monotonic()

                if now - last_reply > KEEPALIVE_TIMEOUT:
                    raise TimeoutError(
                        "Absence de réponse keepalive"
                    )

                if now - last_keepalive >= KEEPALIVE_INTERVAL:

                    rid = envoyer(
                        client,
                        "global.keepAlive",
                        {"timeout": 60, "active": True}
                    )

                    pending.add(rid)
                    last_keepalive = now

                ready, _, _ = select.select(
                    [client.sock], [], [], 1
                )

                if not ready:
                    continue

                header = _recvn(client.sock, 32)
                length = struct.unpack("<I", header[4:8])[0]

                if length > 4 * 1024 * 1024:
                    raise RuntimeError(
                        "Taille de message DVRIP anormale"
                    )

                if not length:
                    continue

                body = _recvn(client.sock, length)

                try:
                    message = json.loads(body)
                except (ValueError, UnicodeError):
                    logger.warning("Message DVRIP non JSON")
                    continue

                if not isinstance(message, dict):
                    continue

                rid = message.get("id")

                if rid in pending and "result" in message:

                    if not message["result"]:
                        raise RuntimeError("Keepalive refusé")

                    pending.discard(rid)
                    last_reply = time.monotonic()

                handle_message(message)

        except Exception as exc:
            logger.error(
                "DVRIP : %s : %s",
                type(exc).__name__,
                str(exc)
            )

        finally:
            set_camera_connected(False)
            client.close()

        if not stop_event.is_set():
            logger.info(
                "Reconnexion dans %s secondes",
                RECONNECT_DELAY
            )
            stop_event.wait(RECONNECT_DELAY)

# ==================================================
# ARRET PROPRE
# ==================================================


def shutdown(signum, frame):
    stop_event.set()


signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)

# ==================================================
# DEMARRAGE
# ==================================================

logger.info("Démarrage passerelle Imou DVRIP MQTT")

mq.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
mq.loop_start()
track_thread = threading.Thread(target=track_loop, daemon=True)
track_thread.start()
light_thread = threading.Thread(
    target=light_loop,
    daemon=True
)
light_thread.start()

siren_thread = threading.Thread(
    target=siren_loop,
    daemon=True
)
siren_thread.start()

vision_thread = threading.Thread(
    target=vision_loop,
    daemon=True
)
vision_thread.start()

try:
    camera_loop()

finally:
    stop_event.set()
    track_thread.join(timeout=8)
    light_thread.join(timeout=8)
    vision_thread.join(timeout=20)
    siren_cancel.set()
    siren_thread.join(timeout=15)
    if ptz_thread is not None:
        ptz_thread.join(timeout=8)
    set_camera_connected(False)

    if mq.is_connected():
        result = publish(
            BASE + "/bridge/availability",
            "offline"
        )
        result.wait_for_publish(timeout=3)

    mq.disconnect()
    mq.loop_stop()

    logger.info("Passerelle arrêtée")
