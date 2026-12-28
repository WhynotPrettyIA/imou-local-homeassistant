# Imou Ranger Dual Pro — local Home Assistant integration

> **AI-generated experimental project — unmaintained and unsupported.**
>
> Developed with ChatGPT and tested by the owner on a personal Imou Ranger Dual Pro installation. The owner will not monitor issues, provide technical support, fix bugs, deliver security updates or maintain this project. The repository is intended to be archived. This is not an official Imou or Home Assistant integration. No independent security audit has been performed. Use at your own risk.

## Start here

This project provides local camera events and controls through DVRIP, ONVIF and MQTT. Optional video and microphone features use go2rtc and Home Assistant dashboard cards. You do not need the Imou Life Home Assistant integration.

| Feature | Component |
| --- | --- |
| Person, animal and motion events, including per-lens person/animal sensors | Python bridge + MQTT |
| PTZ, spotlight and siren | Python bridge + DVRIP |
| Smart tracking (physical control not working) | Known limitation — see below |
| Four night vision modes and saved mode restoration | Python bridge + ONVIF |
| Live video from both lenses | RTSP + go2rtc |
| Amplified outgoing microphone audio | Custom card + WebRTC Camera + go2rtc |

### Known limitation — Smart Tracking

The Smart Tracking switch in Home Assistant does not control actual physical PTZ auto-tracking on the tested Imou Ranger Dual Pro. Although DVRIP accepts changes to the `LeSmartTrack` configuration and confirms the updated value, the camera does not change its physical tracking behavior.

Extensive testing did not identify a working local command. Enable or disable Smart Tracking manually through the Imou Life application. Do not rely on the Home Assistant switch to disable physical tracking. All other validated local features remain unaffected.

Install Part A for detection and controls. Add Part B for video, then Part C for the microphone if desired. Commands in Part A run on your Linux Docker host (or an SSH session to that host), not in the Home Assistant YAML editor. Dashboard instructions run in the Home Assistant web interface.

## Part A — Local detection and controls

### Step 1 — Check the prerequisites

You need:

- One Imou Ranger Dual Pro, connected to your local network, with its local camera username and password. Find its IP address in your router and reserve it using DHCP if possible.
- Home Assistant with the MQTT integration configured and connected to a broker.
- A Linux host running Docker Engine and Docker Compose v2 (Unraid is suitable). This example uses Linux host networking; Docker Desktop on macOS/Windows is not covered.
- A broker that accepts this bridge's unauthenticated MQTT connection. **The bridge does not support MQTT credentials. Do not disable authentication on your existing broker.** If your broker requires credentials, stop here; this snapshot is not directly compatible. Any anonymous broker must be restricted to a trusted isolated network.
- Network access from the Docker host to camera TCP 37777 (DVRIP), TCP 80 (ONVIF) and your broker port (normally TCP 1883). Optional RTSP uses TCP 554. Do not forward these ports to the internet.

Check Docker in your terminal:

```sh
docker --version
docker compose version
```

Both commands should print version information. If they fail, install Docker and its Compose plugin using your host's supported installation procedure before continuing.

### Step 2 — Download the project

On the GitHub repository page, click **Code → Download ZIP**. Extract the archive on your Docker host, or transfer the extracted folder to that host. Open a terminal in the extracted folder. For example, if it is in your home directory:

```sh
cd ~/imou-local-homeassistant-main
ls -la
```

Adjust the directory name to match the extracted folder. On Unraid you can use a dedicated persistent directory under `/mnt/user/appdata/` instead. Do not overwrite an existing working bridge.

You should see `bridge.py`, `vision_nocturne.py`, `Dockerfile`, `compose.yaml`, `requirements.txt` and `config.example.json`.

### Step 3 — Obtain the external DVRIP client

The third-party file `imou_dvrip.py` is intentionally not included. Open its [upstream source page](https://github.com/home-assistant-plugins/imou-life/blob/main/scripts/imou_dvrip.py). Review the upstream terms and source before using it. If permitted, use GitHub's Raw or download-file control to save the Python file as `imou_dvrip.py` in the same folder as `bridge.py`. Do not save an HTML page or a `.txt` file instead.

```sh
ls -l bridge.py imou_dvrip.py
```

The client must expose `DvripClient` and `_recvn`, and support the login, RPC, socket and close interfaces used by the bridge. The upstream main branch can change; a compatible upstream commit has not been independently pinned or verified for this package. If the file is unavailable, its terms do not permit your intended use, or the interface differs, stop here rather than substituting an unknown client.

### Step 4 — Create your private configuration

Run:

```sh
cp config.example.json config.json
chmod 600 config.json
nano config.json
```

If nano is unavailable, use your preferred plain-text editor. Replace the placeholders in the copied file:

```json
{
  "camera_ip": "CAMERA_IP",
  "camera_user": "admin",
  "camera_password": "CHANGE_ME",
  "mqtt_host": "MQTT_IP",
  "mqtt_port": 1883,
  "person_code": "336700",
  "animal_code": "337600"
}
```

- `camera_ip`: your camera's local IP address, without `http://` or a port.
- `camera_user` and `camera_password`: local camera credentials, not your Imou cloud account.
- `mqtt_host`: the broker's reachable IP address or hostname, not necessarily the Home Assistant address.
- `mqtt_port`: your broker's TCP port.
- Leave the event codes unchanged for the tested model unless you have verified different codes on your firmware.

In nano, press Ctrl+O, Enter, then Ctrl+X to save and exit. JSON requires double quotes and no trailing comma. Escape quotes or backslashes inside passwords according to JSON rules. Never publish `config.json` or screenshots containing credentials.

Optional: add `"siren_duration": 2` as another JSON field (with the required comma between fields). The default is two seconds; the code limits this setting to 1–30 seconds.

### Step 5 — Build and check the Docker environment

From the project directory:

```sh
docker compose build
docker compose run --rm --no-deps --entrypoint python imou -c 'import paho.mqtt.client; import onvif; import zeep; from imou_dvrip import DvripClient, _recvn; print("Imports OK")'
```

The build installs Python dependencies. The second command checks imports without starting the bridge. Expected output: `Imports OK`. A successful import does not establish protocol compatibility or camera connectivity. The image uses a bind mount of this directory at `/app`; keep the source files in place.

### Step 6 — Start the bridge

Only run one instance. Stop any previous instance using the same camera/MQTT identifiers before starting this one.

```sh
docker compose up -d
docker compose ps
docker compose logs --tail=80 imou
```

The service should be running. Look for successful MQTT connection, camera login and event subscription in the logs (some messages are in French). To follow live logs:

```sh
docker compose logs -f imou
```

Press Ctrl+C to exit the log viewer; the detached service keeps running. The restart policy is `unless-stopped`.

### Step 7 — Find the device in Home Assistant

1. Open Home Assistant → **Settings → Devices & services**.
2. Open the **MQTT** integration. MQTT discovery must be enabled (normally the default).
3. Open its device list and look for **Véranda Imou DVRIP**.
4. Open the device to see the automatically discovered sensors and controls. No manual MQTT entity YAML is needed.

French names and the fixed `imou/veranda` topic are retained from the tested installation. Entity IDs can differ if Home Assistant already has similarly named entities. Rename display names in Home Assistant if desired; do not run a second copy of this bridge on the same broker because the MQTT client ID and discovery IDs are fixed.

### Step 8 — Test each feature

| Test | Expected result |
| --- | --- |
| DVRIP connection sensor | Connected/available |
| Walk in front of the camera | Person/motion sensors activate and subsequently clear |
| Animal passes in view | Animal sensor activates if camera AI detects it |
| Per-lens sensors | Corresponding objective 0 or 1 changes when its event arrives |
| PTZ direction button | PTZ lens moves briefly |
| Smart tracking switch | Known limitation: switch state changes do not control physical tracking; use Imou Life |
| White spotlight | Turns on and off |
| Siren | Short audible alert; warn nearby people before testing |
| Night vision selector | Check actual image and illumination for each mode |

Enable the relevant AI detections in the camera's own settings if necessary. This bridge does not configure every AI detection option. A missing event does not necessarily mean MQTT is broken.

Night vision labels: `Désactivé` (disabled), `Couleurs` (colour), `Infrarouge` (infrared), `Intelligent` (smart). The implementation combines ONVIF IrCutFilter with DVRIP spotlight control. Its mapping is specific to the tested camera; it does not guarantee identical behaviour on other firmware. The last selected mode is saved in `vision_nocturne_state.json` and restored at bridge startup. Manual spotlight control can clear the saved mode.

## Part B — Optional live video

### Step 9 — Configure go2rtc

Install a reachable go2rtc instance using the installation method appropriate to your Home Assistant or Docker host. The original installation used go2rtc 1.11.0. Open its existing configuration editor or `go2rtc.yaml`. Back up that file first.

Open the supplied `go2rtc.example.yaml`. Merge these entries into the existing `streams:` section (do not create a duplicate `streams:` key or delete unrelated cameras):

```yaml
streams:
  veranda_ptz:
    - "rtsp://admin:PASSWORD@CAMERA_IP:554/cam/realmonitor?channel=1&subtype=0#backchannel=0"
  veranda_fixe:
    - "rtsp://admin:PASSWORD@CAMERA_IP:554/cam/realmonitor?channel=2&subtype=0#backchannel=0"
  veranda_audio_bidirectionnel:
    - "rtsp://admin:PASSWORD@CAMERA_IP:554/cam/realmonitor?channel=1&subtype=0&unicast=true&proto=Onvif"
```

Replace `CAMERA_IP`, `PASSWORD` and, if needed, `admin`. URL-encode special characters in the RTSP credentials. Keep this configuration private. Restart go2rtc using its host/add-on controls.

Open the go2rtc web interface on your trusted LAN (normally `http://GO2RTC_IP:1984`). Test the PTZ and fixed video streams individually using its stream viewer. Browser codec support varies; if HEVC/H.265 does not play, check whether your camera can supply H.264 and test again. Do not open the dedicated microphone stream as a normal video stream. The `#backchannel=0` suffix on the two video streams is intentional.

### Step 10 — Add ONVIF to Home Assistant

1. Go to **Settings → Devices & services → Add integration**.
2. Search for **ONVIF** and select it.
3. Enter the camera's IP address, port 80 and local credentials if requested.
4. Open the discovered camera device and identify the camera entities corresponding to the two lenses. Copy their actual entity IDs from the entity settings.

The optional dashboard example needs the PTZ camera entity ID. ONVIF alone did not expose all AI events on the tested camera; that is why Part A uses DVRIP.

## Part C — Optional amplified microphone

### Step 11 — Install the dashboard dependencies

This part assumes HACS is installed. In HACS, find and install **Advanced Camera Card** (frontend) and **WebRTC Camera** by AlexxIT (integration). If a project is not listed, follow its official installation instructions rather than installing an unrelated similarly named package. Restart Home Assistant when required. Add the WebRTC Camera integration through **Settings → Devices & services → Add integration** if not already configured.

Tested original versions: Advanced Camera Card 8.3.0 and WebRTC Camera 3.7.1. Newer versions may change internal interfaces. This snapshot does not patch either project.

### Step 12 — Install the custom microphone card

Copy `imou-talk-card.js` from this repository into Home Assistant's `/config/www/` folder using your existing Samba, file editor or SSH access. Create the `www` directory if necessary. Do not put the file on the Docker host unless that is actually Home Assistant's configuration directory.

In Home Assistant:

1. Enable Advanced Mode in your user profile if the Resources menu is hidden.
2. Go to **Settings → Dashboards → ⋮ → Resources**.
3. Add a resource with URL `/local/imou-talk-card.js?v=1` and type **JavaScript module**.
4. Save and reload the browser. Restart Home Assistant if a newly created `www` folder is not served yet.

For YAML-managed dashboard resources, use the equivalent resource configuration instead of registering it twice.

### Step 13 — Create the dashboard card

Open `camera-card.example.yaml` from the repository. Replace `camera.REPLACE_WITH_ONVIF_ENTITY` with the actual PTZ ONVIF entity ID from Step 10. Replace both `GO2RTC_IP` placeholders with the reachable go2rtc host address. Keep the stream names consistent with Step 9.

In Home Assistant, open your dashboard → **Edit dashboard → Add card → Manual**. Paste the entire modified YAML, then save and exit edit mode. The example is one vertical stack containing one Advanced Camera Card and one hidden microphone card. Do not split them into separate stacks. Keep the title `Microphone sécurisé` and `imou_talk_toggle: true` unchanged; the JavaScript uses them.

For the fixed lens, add a separate video card using its ONVIF entity and `veranda_fixe` stream. Do not attach a second microphone to it. The supplied microphone example targets the PTZ lens.

### Step 14 — Test the microphone

1. Open Home Assistant through trusted HTTPS in a browser with microphone support. Grant microphone permission when requested.
2. Check that the video is visible before using the microphone.
3. Tap the microphone icon in the camera menu. Green means idle, orange means connecting, red means the WebRTC connection is active.
4. Speak briefly and ask someone near the camera to confirm sound. Keep the test device away from the camera speaker to avoid feedback.
5. Tap the icon again to stop. The script also stops the session after 60 seconds of connection.

The card uses a separate send-only WebRTC connection, PCMA/G.711 A-law at 8 kHz, microphone gain x4 and a compressor. Reduce `gain: 4` in the card YAML if the sound distorts. The signed WebSocket endpoint comes from WebRTC Camera and requires appropriate Home Assistant permissions; test with an authorized account. HTTPS is required for normal browser microphone access, but does not itself guarantee remote WebRTC connectivity. The example uses a local go2rtc URL for video; remote clients may not be able to reach it, and browsers may block mixed HTTP/HTTPS content. Do not expose go2rtc or camera ports publicly to work around this.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Docker build fails | Docker/Compose installation, internet access for dependency downloads, host architecture |
| `No module named imou_dvrip` | External Python file is present beside bridge.py and has the correct name |
| JSON error | Validate the private config syntax; do not paste credentials into public validators |
| MQTT connection refused | Broker address, port, firewall and authentication requirement; do not weaken broker security |
| No discovered device | HA connected to the same broker, discovery enabled, bridge logs, no duplicate instance |
| Camera unavailable | Local credentials, IP address, DVRIP TCP 37777, camera firmware |
| Motion works but no AI events | Camera AI settings and event codes; firmware differences |
| Night vision fails | ONVIF port 80, VideoSource000 token, firmware-specific IrCutFilter behaviour |
| Video unavailable | Test each RTSP stream separately, codec support, go2rtc reachability |
| Custom element not found | Resource URL/type, file location, browser reload |
| Microphone icon does nothing | Exit dashboard edit mode, check both cards are in the same stack, preserve title/event |
| Microphone permission denied | Trusted HTTPS and browser/OS permissions |
| EOF or codec negotiation error | Keep video and microphone streams separate; stop active audio sessions; camera reboot may be needed after failed backchannel negotiation |
| Remote audio/video fails | Check network reachability, HTTPS/mixed content, signed proxy permissions and WebRTC ICE connectivity |

Useful commands (run in the project directory):

```sh
docker compose ps
docker compose logs --tail=100 imou
docker compose restart imou
```

Logs may contain private information. Redact credentials, IP addresses, serial numbers and other identifiers before sharing. There is no support commitment from the repository owner.

## Stop, restart or uninstall

To stop the bridge and remove its container:

```sh
docker compose down
```

To start it again later:

```sh
docker compose up -d
```

The bind-mounted configuration, logs and saved night vision state remain on disk. To uninstall completely, stop the bridge, remove its dashboard cards and custom resource, and remove only its three go2rtc stream entries if no longer used. MQTT discovery messages are retained by the broker; the device may remain visible after stopping the bridge. Use your broker's management tools to remove only this project's retained discovery configuration topics (under `homeassistant`, with the exact IDs found in `bridge.py`), then remove the obsolete device/entities in Home Assistant if necessary. Do not clear the entire discovery tree or broker. Back up any files you need before deleting the project folder. Do not remove shared integrations used by other devices.

## Validation, limitations and credits

- Original working installation: one Imou Ranger Dual Pro, Home Assistant, Unraid, Python 3.12 Alpine, go2rtc 1.11.0, Advanced Camera Card 8.3.0 and WebRTC Camera 3.7.1.
- The simplified Docker image was successfully built on Unraid and imports of paho.mqtt.client, onvif and zeep passed in a network-isolated container. The complete fresh-install workflow, external client compatibility and modified packaging have not been tested end to end.
- No multi-camera support, MQTT credential support, independent security audit or guarantee of compatibility with other firmware. Some entity names and source comments remain French. Recording automations and continuous recording are not included in this package.
- The bridge, night vision module and microphone card were developed with AI assistance. The external DVRIP client is third-party code from the linked upstream project, which credits mcw0/DahuaConsole and haicen/DahuaHashCreator. It is not redistributed here.
- No blanket MIT license is asserted for this package pending confirmation of redistribution rights and licensing. Do not assume permission to redistribute or modify third-party code; check applicable terms first.
- The repository owner will not maintain or monitor this project. No future fixes or support are promised.
