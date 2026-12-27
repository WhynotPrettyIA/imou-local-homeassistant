class ImouTalkCard extends HTMLElement {
    setConfig(config) {
        this.config = config;
        this.gainValue = config.gain ?? 4;

        if (this.shadowRoot) return;

        this.attachShadow({ mode: "open" });

        this.shadowRoot.innerHTML = `
            <style>
                ha-card {
                    padding: 14px;
                }
                .controls {
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    gap: 16px;
                }
                button {
                    border: none;
                    border-radius: 50%;
                    width: 48px;
                    height: 48px;
                    cursor: pointer;
                    display: grid;
                    place-items: center;
                    color: white;
                }
                #start { background: #388e3c; }
                #stop { background: #d32f2f; }
                button:disabled {
                    opacity: 0.3;
                    cursor: default;
                }
                #status {
                    text-align: center;
                    margin-top: 10px;
                    font-size: 13px;
                }
                .volume {
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    gap: 8px;
                    margin-top: 12px;
                }
                select {
                    color: var(--primary-text-color);
                    background: var(--card-background-color);
                    padding: 5px;
                }
            </style>
            <ha-card>
                <div class="controls">
                    <button id="start" title="Parler">
                        <ha-icon icon="mdi:microphone"></ha-icon>
                    </button>
                    <button id="stop" title="Raccrocher" disabled>
                        <ha-icon icon="mdi:phone-hangup"></ha-icon>
                    </button>
                </div>
                <div id="status">Microphone arrêté</div>
                <div class="volume">
                    <ha-icon icon="mdi:volume-high"></ha-icon>
                    <span>Amplification</span>
                    <select id="gain">
                        <option value="1">×1 (0 dB)</option>
                        <option value="2">×2 (+6 dB)</option>
                        <option value="4">×4 (+12 dB)</option>
                        <option value="8">×8 (+18 dB)</option>
                    </select>
                </div>
            </ha-card>
        `;

        const gain = this.shadowRoot.querySelector("#gain");
        gain.value = String(this.gainValue);

        gain.onchange = () => {
            this.gainValue = Number(gain.value);
            if (this.session?.gain) {
                this.session.gain.gain.value = this.gainValue;
            }
        };

        this.shadowRoot.querySelector("#start").onclick =
            () => this.start();

        this.shadowRoot.querySelector("#stop").onclick =
            () => this.stop();

        this.onPageHide = () => this.stop();
        this.onVisibility = () => {
            if (document.hidden) this.stop();
        };
    }

    set hass(hass) {
        this._hass = hass;
    }

    connectedCallback() {
        window.addEventListener("pagehide", this.onPageHide);
        document.addEventListener(
            "visibilitychange", this.onVisibility
        );
    }

    disconnectedCallback() {
        this.stop();
        window.removeEventListener("pagehide", this.onPageHide);
        document.removeEventListener(
            "visibilitychange", this.onVisibility
        );
    }

    status(message, active = false) {
        const el = this.shadowRoot.querySelector("#status");
        el.textContent = message;
        el.style.color = active
            ? "#4caf50"
            : "var(--primary-text-color)";
    }

    buttons(active) {
        this.shadowRoot.querySelector("#start").disabled = active;
        this.shadowRoot.querySelector("#stop").disabled = !active;
    }

    async start() {
        if (this.session) return;

        const s = {};
        this.session = s;

        this.buttons(true);
        this.status("Connexion en cours…");

        const current = () => this.session === s;

        const fail = err => {
            if (current()) {
                this.stop("Erreur : " + err.message);
            }
        };

        s.timer = setTimeout(() => {
            if (current()) this.stop("Délai de connexion dépassé");
        }, 20000);

        try {
            if (!navigator.mediaDevices?.getUserMedia) {
                throw new Error("Microphone indisponible : HTTPS requis");
            }

            s.ctx = new AudioContext();
            await s.ctx.resume();

            if (!current()) return;

            const mic = await navigator.mediaDevices.getUserMedia({
                audio: {
                    echoCancellation: false,
                    noiseSuppression: false,
                    autoGainControl: false
                }
            });

            if (!current()) {
                mic.getTracks().forEach(t => t.stop());
                return;
            }

            s.mic = mic;

            const source = s.ctx.createMediaStreamSource(mic);
            s.gain = s.ctx.createGain();
            s.gain.gain.value = this.gainValue;

            const limiter = s.ctx.createDynamicsCompressor();
            limiter.threshold.value = -6;
            limiter.knee.value = 0;
            limiter.ratio.value = 20;
            limiter.attack.value = 0.003;
            limiter.release.value = 0.1;

            s.destination = s.ctx.createMediaStreamDestination();

            source.connect(s.gain);
            s.gain.connect(limiter);
            limiter.connect(s.destination);

            const params = new URLSearchParams({
                url: this.config.stream ??
                    "veranda_audio_bidirectionnel",
                server: this.config.server ??
                    "http://GO2RTC_IP:1984"
            });

            const signed = await this._hass.callWS({
                type: "auth/sign_path",
                path: "/api/webrtc/ws?" + params.toString()
            });

            if (!current()) return;

            const url = new URL(signed.path, location.origin);
            url.protocol = location.protocol === "https:"
                ? "wss:" : "ws:";

            s.pc = new RTCPeerConnection();

            const audio = s.pc.addTransceiver(
                s.destination.stream.getAudioTracks()[0],
                { direction: "sendonly" }
            );

            const codecs = RTCRtpSender.getCapabilities("audio")
                .codecs.filter(c =>
                    c.mimeType.toLowerCase() === "audio/pcma" &&
                    c.clockRate === 8000
                );

            if (!codecs.length) {
                throw new Error("Codec PCMA indisponible");
            }

            audio.setCodecPreferences(codecs);

            s.ws = new WebSocket(url);

            const incoming = [];
            const outgoing = [];
            let offerSent = false;
            let processing = Promise.resolve();

            s.pc.onicecandidate = e => {
                if (!current() || !e.candidate) return;

                const msg = JSON.stringify({
                    type: "webrtc/candidate",
                    value: e.candidate.candidate
                });

                if (offerSent &&
                    s.ws.readyState === WebSocket.OPEN) {
                    s.ws.send(msg);
                } else {
                    outgoing.push(msg);
                }
            };

            s.ws.onopen = async () => {
                try {
                    const offer = await s.pc.createOffer();
                    if (!current()) return;

                    await s.pc.setLocalDescription(offer);
                    if (!current()) return;

                    s.ws.send(JSON.stringify({
                        type: "webrtc/offer",
                        value: s.pc.localDescription.sdp
                    }));

                    offerSent = true;
                    outgoing.forEach(msg => s.ws.send(msg));

                } catch (err) {
                    fail(err);
                }
            };

            s.ws.onmessage = e => {
                processing = processing.then(async () => {
                    if (!current()) return;

                    const msg = JSON.parse(e.data);

                    if (msg.type === "webrtc/answer") {
                        await s.pc.setRemoteDescription({
                            type: "answer",
                            sdp: msg.value
                        });

                        for (const candidate of incoming) {
                            if (!current()) return;
                            await s.pc.addIceCandidate(candidate);
                        }
                    }

                    if (msg.type === "webrtc/candidate" &&
                        msg.value) {
                        const candidate = {
                            candidate: msg.value,
                            sdpMid: "0"
                        };

                        if (s.pc.remoteDescription) {
                            await s.pc.addIceCandidate(candidate);
                        } else {
                            incoming.push(candidate);
                        }
                    }

                    if (msg.type === "error") {
                        throw new Error(msg.value);
                    }
                }).catch(fail);
            };

            s.ws.onerror = () => fail(
                new Error("Connexion WebSocket")
            );

            s.ws.onclose = () => {
                if (current()) this.stop("Connexion fermée");
            };

            s.pc.onconnectionstatechange = () => {
                if (!current()) return;

                const state = s.pc.connectionState;

                if (state === "connected") {
                    clearTimeout(s.timer);
                    this.status("Microphone actif — Parlez", true);

                    s.timer = setTimeout(() => {
                        if (current()) {
                            this.stop("Arrêt automatique");
                        }
                    }, 60000);
                }

                if (state === "failed" ||
                    state === "disconnected") {
                    this.stop("Connexion interrompue");
                }
            };

        } catch (err) {
            fail(err);
        }
    }

    stop(message = "Microphone arrêté") {
        const s = this.session;
        this.session = null;

        if (s) {
            clearTimeout(s.timer);
            s.mic?.getTracks().forEach(t => t.stop());
            s.destination?.stream.getTracks()
                .forEach(t => t.stop());
            s.pc?.close();
            s.ws?.close();

            if (s.ctx && s.ctx.state !== "closed") {
                s.ctx.close().catch(() => {});
            }
        }

        if (this.shadowRoot) {
            this.buttons(false);
            this.status(message);
        }
    }

    getCardSize() {
        return 2;
    }
}

if (!customElements.get("imou-talk-card")) {
    customElements.define("imou-talk-card", ImouTalkCard);
}

// Mode audio invisible
(() => {
    const original = ImouTalkCard.prototype.setConfig;

    ImouTalkCard.prototype.setConfig = function(config) {
        original.call(this, config);

        if (config.hidden === true) {
            this.style.display = "none";
        } else {
            this.style.removeProperty("display");
        }
    };
})();


// v5 : liaison limitée au vertical-stack de cette carte audio.
(() => {
    const proto = ImouTalkCard.prototype;
    const connected = proto.connectedCallback;
    const disconnected = proto.disconnectedCallback;
    const status = proto.status;
    const links = new WeakMap();

    function stackOf(el) {
        for (let node = el; node; node = node.parentElement || node.getRootNode()?.host) {
            if (node.localName === "hui-vertical-stack-card") return node;
        }
        return null;
    }

    function find(root, predicate, result = []) {
        if (!root) return result;
        for (const el of root.querySelectorAll("*")) {
            if (predicate(el)) result.push(el);
            if (el.shadowRoot) find(el.shadowRoot, predicate, result);
        }
        return result;
    }

    function paint(talk, link) {
        if (!link.acc) return;
        const s = talk.session;
        const color = s?.pc?.connectionState === "connected"
            ? "#f44336" : s ? "#ff9800" : "#4caf50";
        for (const button of find(link.acc.shadowRoot,
            el => el.localName === "button" &&
                el.getAttribute("title") === "Microphone sécurisé")) {
            if (button.style.getPropertyValue("color") !== color) {
                button.style.setProperty("color", color, "important");
            }
        }
    }

    function refresh(talk, link) {
        if (!talk.isConnected) return;
        const stack = stackOf(talk);
        const cards = stack ? find(stack, el =>
            el.localName === "advanced-camera-card" && stackOf(el) === stack) : [];
        if (stack?.shadowRoot) find(stack.shadowRoot, el =>
            el.localName === "advanced-camera-card" && stackOf(el) === stack, cards);
        const unique = [...new Set(cards)];
        const next = unique.length === 1 ? unique[0] : null;
        if (next !== link.acc) {
            link.acc?.removeEventListener("ll-custom", link.toggle, true);
            link.acc = next;
            next?.addEventListener("ll-custom", link.toggle, true);
        }
        paint(talk, link);
    }

    proto.connectedCallback = function() {
        connected.call(this);
        if (links.has(this)) return;
        const link = {acc: null, timer: null};
        link.toggle = e => {
            if (e.detail?.imou_talk_toggle !== true || !this.isConnected) return;
            if (this.session) this.stop(); else this.start();
        };
        links.set(this, link);
        refresh(this, link);
        // Contrôle local pour les menus recréés par ACC (plein écran, changement de vue).
        link.timer = setInterval(() => refresh(this, link), 2000);
    };

    proto.status = function(...args) {
        status.apply(this, args);
        const link = links.get(this);
        if (link) paint(this, link);
    };

    proto.disconnectedCallback = function() {
        const link = links.get(this);
        if (link) {
            clearInterval(link.timer);
            link.acc?.removeEventListener("ll-custom", link.toggle, true);
            links.delete(this);
        }
        disconnected.call(this);
    };
})();
