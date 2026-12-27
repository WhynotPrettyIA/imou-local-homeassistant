import json
from onvif import ONVIFCamera
from zeep.transports import Transport

TOKEN = "VideoSource000"

def imaging_service():
    with open("/app/config.json") as f:
        c = json.load(f)

    camera = ONVIFCamera(
        c["camera_ip"],
        80,
        c["camera_user"],
        c["camera_password"],
        transport=Transport(timeout=5, operation_timeout=5)
    )

    return camera.create_imaging_service()


def read_mode(imaging):
    result = imaging.GetImagingSettings({
        "VideoSourceToken": TOKEN
    })

    mode = getattr(result, "IrCutFilter", None)

    for element in getattr(result, "_raw_elements", []) or []:
        if element.tag.endswith("}IrCutFilter"):
            mode = element.text

    if mode not in ("ON", "OFF", "AUTO"):
        raise RuntimeError("Mode ONVIF non reconnu")

    return mode


def get_mode():
    return read_mode(imaging_service())


def set_mode(mode):
    if mode not in ("ON", "OFF", "AUTO"):
        raise ValueError("Mode ONVIF invalide")

    imaging = imaging_service()

    imaging.SetImagingSettings({
        "VideoSourceToken": TOKEN,
        "ImagingSettings": {
            "IrCutFilter": mode
        },
        "ForcePersistence": False
    })

    actual = read_mode(imaging)

    if actual != mode:
        raise RuntimeError("Mode ONVIF non confirme")

    return actual
