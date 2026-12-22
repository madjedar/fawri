(function () {
  function pickMimeType() {
    if (typeof MediaRecorder === "undefined") return "";
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ];
    for (const c of candidates) {
      if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(c)) return c;
    }
    return "";
  }

  function extFromMime(mime) {
    if (!mime) return "webm";
    if (mime.includes("ogg")) return "ogg";
    if (mime.includes("mp4")) return "mp4";
    if (mime.includes("wav")) return "wav";
    return "webm";
  }

  let currentAudio = null;

  function stopSpeaking() {
    if (currentAudio) {
      try {
        currentAudio.pause();
        currentAudio.src = "";
      } catch (_) {}
      currentAudio = null;
    }
    if (typeof window !== "undefined" && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
  }

  function speakWithBrowser(text) {
    if (!window.speechSynthesis || !text) return;
    stopSpeaking();
    const isAr = /[\u0600-\u06FF]/.test(text);
    const utt = new SpeechSynthesisUtterance(text.slice(0, 600));
    const voices = window.speechSynthesis.getVoices() || [];
    const match = voices.find((v) =>
      isAr ? /^ar/i.test(v.lang) : /^en/i.test(v.lang)
    );
    if (match) {
      utt.voice = match;
      utt.lang = match.lang;
    } else {
      utt.lang = isAr ? "ar-SA" : "en-US";
    }
    window.speechSynthesis.speak(utt);
  }

  async function speakReply(text, opts = {}) {
    const clean = String(text || "").trim();
    if (!clean) return;
    const engine = opts.engine || "edge";
    stopSpeaking();
    if (engine === "browser") {
      speakWithBrowser(clean);
      return;
    }
    try {
      const resp = await fetch("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: clean }),
      });
      if (!resp.ok) {
        speakWithBrowser(clean);
        return;
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      currentAudio = audio;
      audio.onended = () => {
        URL.revokeObjectURL(url);
        if (currentAudio === audio) currentAudio = null;
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        if (currentAudio === audio) currentAudio = null;
        speakWithBrowser(clean);
      };
      await audio.play();
    } catch (_) {
      speakWithBrowser(clean);
    }
  }

  function createVoiceController(opts) {
    const {
      micBtn,
      liveBtn,
      onState = () => {},
      onTranscript = () => {},
      onError = () => {},
      isAgentBusy = () => false,
      getConfig = () => ({ language: "auto", silenceMs: 1200 }),
    } = opts;

    let stream = null;
    let pttRecorder = null;
    let pttChunks = [];
    let pttActive = false;

    let liveActive = false;
    let audioCtx = null;
    let analyser = null;
    let vadTimer = null;
    let liveRecorder = null;
    let liveChunks = [];
    let isSpeaking = false;
    let aboveCount = 0;
    let speechStartedAt = 0;
    let lastVoiceAt = 0;
    let noiseFloor = 0.008;
    let transcribing = false;

    function updateButtons() {
      if (micBtn) {
        micBtn.classList.toggle("voice-rec", pttActive);
        micBtn.title = pttActive ? "Stop & execute voice command" : "Push to talk (click to speak)";
      }
      if (liveBtn) {
        liveBtn.classList.toggle("voice-live", liveActive);
        liveBtn.classList.toggle("voice-hearing", liveActive && isSpeaking);
        liveBtn.title = liveActive
          ? isSpeaking
            ? "Live voice: hearing you…"
            : "Live voice ON (click to stop)"
          : "Live voice mode (auto-listen & execute)";
      }
    }

    async function ensureStream() {
      if (stream && stream.active) return stream;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("الميكروفون غير مدعوم في هذا المتصفح.");
      }
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      return stream;
    }

    function releaseStream() {
      if (stream) {
        stream.getTracks().forEach((t) => {
          try {
            t.stop();
          } catch (_) {}
        });
        stream = null;
      }
    }

    async function sendAudioForTranscription(blob, mime, mode) {
      if (!blob || blob.size < 900) {
        if (mode === "ptt") onState("idle", "");
        return;
      }
      transcribing = true;
      onState("transcribing", "Transcribing voice…");
      const cfg = getConfig() || {};
      const lang = cfg.language || "auto";
      const ext = extFromMime(mime || blob.type);
      try {
        const resp = await fetch(`/api/voice/transcribe?lang=${encodeURIComponent(lang)}`, {
          method: "POST",
          headers: {
            "Content-Type": (mime || blob.type || "audio/webm").split(";")[0],
            "X-Filename": `speech.${ext}`,
          },
          body: blob,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data.detail || `Voice HTTP ${resp.status}`);
        }
        const text = String(data.text || "").trim();
        if (text) {
          onState("ready", text);
          onTranscript(text, mode);
        } else {
          onState(liveActive ? "listening" : "idle", liveActive ? "Listening live…" : "");
        }
      } catch (err) {
        onError(err.message || "فشل تحويل الصوت إلى نص.");
        onState(liveActive ? "listening" : "error", err.message || "Voice error");
      } finally {
        transcribing = false;
        updateButtons();
      }
    }

    async function togglePTT() {
      if (liveActive) {
        stopLive();
      }
      stopSpeaking();
      if (pttActive && pttRecorder) {
        pttActive = false;
        try {
          pttRecorder.stop();
        } catch (_) {}
        updateButtons();
        return;
      }
      if (isAgentBusy() || transcribing) return;
      try {
        const s = await ensureStream();
        const mime = pickMimeType();
        pttChunks = [];
        pttRecorder = mime ? new MediaRecorder(s, { mimeType: mime }) : new MediaRecorder(s);
        pttRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) pttChunks.push(e.data);
        };
        pttRecorder.onstop = () => {
          const usedMime = pttRecorder ? pttRecorder.mimeType || mime : mime;
          const blob = new Blob(pttChunks, { type: usedMime || "audio/webm" });
          pttChunks = [];
          pttRecorder = null;
          if (!liveActive) releaseStream();
          sendAudioForTranscription(blob, usedMime, "ptt");
        };
        pttRecorder.start();
        pttActive = true;
        onState("recording", "Recording… click mic to execute");
        updateButtons();
      } catch (err) {
        onError(err.message || "تعذّر الوصول للميكروفون.");
        onState("error", err.message || "Mic permission denied");
      }
    }

    function stopLiveRecordingDiscard() {
      if (liveRecorder && liveRecorder.state !== "inactive") {
        try {
          liveRecorder.onstop = null;
          liveRecorder.stop();
        } catch (_) {}
      }
      liveRecorder = null;
      liveChunks = [];
      isSpeaking = false;
      aboveCount = 0;
    }

    function startLiveUtterance(s) {
      if (liveRecorder || !liveActive) return;
      const mime = pickMimeType();
      liveChunks = [];
      try {
        liveRecorder = mime ? new MediaRecorder(s, { mimeType: mime }) : new MediaRecorder(s);
      } catch (_) {
        liveRecorder = null;
        return;
      }
      liveRecorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) liveChunks.push(e.data);
      };
      const started = performance.now();
      liveRecorder.onstop = () => {
        const dur = performance.now() - started;
        const usedMime = liveRecorder ? liveRecorder.mimeType || mime : mime;
        const blob = new Blob(liveChunks, { type: usedMime || "audio/webm" });
        liveChunks = [];
        liveRecorder = null;
        if (liveActive && dur >= 350 && !isAgentBusy()) {
          sendAudioForTranscription(blob, usedMime, "live");
        }
      };
      liveRecorder.start();
      speechStartedAt = performance.now();
      lastVoiceAt = speechStartedAt;
      isSpeaking = true;
      onState("recording", "Live voice: hearing you…");
      updateButtons();
    }

    function stopLiveUtteranceAndSend() {
      isSpeaking = false;
      aboveCount = 0;
      if (liveRecorder && liveRecorder.state !== "inactive") {
        try {
          liveRecorder.stop();
        } catch (_) {}
      }
      updateButtons();
    }

    function stopLive() {
      liveActive = false;
      if (vadTimer) {
        clearInterval(vadTimer);
        vadTimer = null;
      }
      stopLiveRecordingDiscard();
      if (audioCtx) {
        try {
          audioCtx.close();
        } catch (_) {}
        audioCtx = null;
      }
      analyser = null;
      if (!pttActive) releaseStream();
      onState("idle", "");
      updateButtons();
    }

    async function toggleLive() {
      if (liveActive) {
        stopLive();
        return;
      }
      if (pttActive && pttRecorder) {
        pttActive = false;
        try {
          pttRecorder.onstop = null;
          pttRecorder.stop();
        } catch (_) {}
        pttRecorder = null;
      }
      stopSpeaking();
      try {
        const s = await ensureStream();
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) {
          throw new Error("Live VAD غير مدعوم في هذا المتصفح.");
        }
        audioCtx = new AudioCtx();
        const src = audioCtx.createMediaStreamSource(s);
        analyser = audioCtx.createAnalyser();
        analyser.fftSize = 512;
        src.connect(analyser);

        const buf = new Float32Array(analyser.fftSize);
        liveActive = true;
        noiseFloor = 0.008;
        isSpeaking = false;
        aboveCount = 0;
        onState("listening", "Live voice ON — speak anytime");
        updateButtons();

        vadTimer = setInterval(() => {
          if (!liveActive || !analyser) return;
          if (isAgentBusy() || transcribing) {
            if (isSpeaking) stopLiveRecordingDiscard();
            return;
          }
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) {
            sum += buf[i] * buf[i];
          }
          const rms = Math.sqrt(sum / buf.length);
          const threshold = Math.max(0.022, noiseFloor * 2.8);
          const now = performance.now();
          const cfg = getConfig() || {};
          const silenceMs = Math.max(500, Math.min(4000, Number(cfg.silenceMs || 1200)));

          if (!isSpeaking) {
            if (rms < threshold) {
              noiseFloor = noiseFloor * 0.94 + rms * 0.06;
              aboveCount = 0;
            } else {
              aboveCount += 1;
              if (aboveCount >= 3) {
                stopSpeaking();
                startLiveUtterance(s);
              }
            }
          } else {
            if (rms >= threshold * 0.8) {
              lastVoiceAt = now;
            }
            if (now - lastVoiceAt >= silenceMs || now - speechStartedAt >= 18000) {
              stopLiveUtteranceAndSend();
            }
          }
        }, 60);
      } catch (err) {
        stopLive();
        onError(err.message || "تعذّر تفعيل الصوت المباشر.");
        onState("error", err.message || "Live voice error");
      }
    }

    if (micBtn) micBtn.addEventListener("click", togglePTT);
    if (liveBtn) liveBtn.addEventListener("click", toggleLive);
    updateButtons();

    return {
      togglePTT,
      toggleLive,
      stopLive,
      isLive: () => liveActive,
      isRecording: () => pttActive || isSpeaking,
    };
  }

  window.LocalAgentVoice = {
    createVoiceController,
    speakReply,
    stopSpeaking,
  };
})();
