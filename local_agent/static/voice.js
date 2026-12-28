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

  function cleanSpokenText(raw) {
    return String(raw || "")
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/https?:\/\/\S+/g, "")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/\*([^*]+)\*/g, "$1")
      .replace(/^#+\s*/gm, "")
      .replace(/^\s*[-•*]\s+/gm, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function splitIntoSpokenChunks(raw, maxLen = 240) {
    const clean = cleanSpokenText(raw);
    if (!clean || clean.length < 2) return [];
    const parts = clean.match(/[^.!؟?؛;\n]+[.!؟?؛;\n]*/g) || [clean];
    const chunks = [];
    let buf = "";
    for (const part of parts) {
      const piece = part.trim();
      if (!piece) continue;
      if (!buf) {
        buf = piece;
      } else if (buf.length < 14 || buf.length + 1 + piece.length <= maxLen) {
        buf = `${buf} ${piece}`;
      } else {
        chunks.push(buf);
        buf = piece;
      }
      if (buf.length >= maxLen) {
        chunks.push(buf.slice(0, maxLen).trim());
        buf = buf.slice(maxLen).trim();
      }
    }
    if (buf) chunks.push(buf);
    return chunks.filter((c) => c.length >= 2);
  }

  let currentAudio = null;
  let globalActiveQueue = null;
  let globalSpeaking = false;
  let globalLastEndedAt = 0;

  function setGlobalSpeaking(flag) {
    if (globalSpeaking && !flag) {
      globalLastEndedAt = performance.now();
    }
    globalSpeaking = flag;
  }

  function stopSpeaking() {
    if (globalActiveQueue) {
      globalActiveQueue.cancel();
      return;
    }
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
    setGlobalSpeaking(false);
  }

  function speakWithBrowserPromise(text, isCancelled) {
    return new Promise((resolve) => {
      if (!window.speechSynthesis || !text || isCancelled()) {
        resolve();
        return;
      }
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
      let settled = false;
      const done = () => {
        if (!settled) {
          settled = true;
          resolve();
        }
      };
      utt.onend = done;
      utt.onerror = done;
      window.speechSynthesis.speak(utt);
    });
  }

  function createSpeechQueue(opts = {}) {
    const getEngine =
      typeof opts.getEngine === "function"
        ? opts.getEngine
        : () => opts.engine || "edge";
    const onSpeakingChange = opts.onSpeakingChange || (() => {});

    let items = [];
    let running = false;
    let genId = 0;
    let activeAbort = null;
    let activeAudio = null;
    let activeUrl = null;
    let spokeAnyInTurn = false;
    let lastEndedAt = 0;

    function fetchChunkBlob(text, engine, signal) {
      if (engine === "browser") return Promise.resolve(null);
      return fetch("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
        signal,
      })
        .then((resp) => (resp.ok ? resp.blob() : null))
        .catch(() => null);
    }

    function playBlob(blob, myGen) {
      return new Promise((resolve) => {
        if (!blob || myGen !== genId) {
          resolve(false);
          return;
        }
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        activeAudio = audio;
        activeUrl = url;
        currentAudio = audio;
        let done = false;
        const finish = (ok) => {
          if (done) return;
          done = true;
          URL.revokeObjectURL(url);
          if (activeAudio === audio) activeAudio = null;
          if (activeUrl === url) activeUrl = null;
          if (currentAudio === audio) currentAudio = null;
          resolve(ok);
        };
        audio.onended = () => finish(true);
        audio.onerror = () => finish(false);
        audio.play().catch(() => finish(false));
      });
    }

    async function pump() {
      if (running) return;
      running = true;
      const myGen = genId;
      globalActiveQueue = api;
      setGlobalSpeaking(true);
      onSpeakingChange(true);

      let prefetched = null;
      let prefetchedFor = null;
      try {
        while (items.length > 0 && myGen === genId) {
          const item = items.shift();
          const engine = item.engine || getEngine() || "edge";
          const ctrl = new AbortController();
          activeAbort = ctrl;

          let blobPromise =
            prefetched && prefetchedFor === item
              ? prefetched
              : fetchChunkBlob(item.text, engine, ctrl.signal);
          prefetched = null;
          prefetchedFor = null;

          // Prefetch the very next sentence in parallel for gapless speech.
          if (items.length > 0 && engine !== "browser") {
            const nextItem = items[0];
            const nextEngine = nextItem.engine || getEngine() || "edge";
            prefetchedFor = nextItem;
            prefetched = fetchChunkBlob(nextItem.text, nextEngine, ctrl.signal);
          }

          const blob = await blobPromise;
          if (myGen !== genId) break;
          if (blob) {
            const played = await playBlob(blob, myGen);
            if (!played && myGen === genId) {
              await speakWithBrowserPromise(item.text, () => myGen !== genId);
            }
          } else if (myGen === genId) {
            await speakWithBrowserPromise(item.text, () => myGen !== genId);
          }
        }
      } finally {
        activeAbort = null;
        if (myGen === genId) {
          running = false;
          lastEndedAt = performance.now();
          setGlobalSpeaking(false);
          onSpeakingChange(false);
        }
      }
    }

    const api = {
      resetTurn() {
        spokeAnyInTurn = false;
      },
      didSpeakInTurn() {
        return spokeAnyInTurn;
      },
      enqueue(text, overrideEngine) {
        const chunks = splitIntoSpokenChunks(text);
        if (!chunks.length) return;
        const eng = overrideEngine || getEngine() || "edge";
        spokeAnyInTurn = true;
        for (const chunk of chunks) {
          items.push({ text: chunk, engine: eng });
        }
        pump();
      },
      cancel() {
        genId += 1;
        items = [];
        running = false;
        if (activeAbort) {
          try {
            activeAbort.abort();
          } catch (_) {}
          activeAbort = null;
        }
        if (activeAudio) {
          try {
            activeAudio.pause();
            activeAudio.src = "";
          } catch (_) {}
          activeAudio = null;
        }
        if (activeUrl) {
          try {
            URL.revokeObjectURL(activeUrl);
          } catch (_) {}
          activeUrl = null;
        }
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
        lastEndedAt = performance.now();
        setGlobalSpeaking(false);
        onSpeakingChange(false);
      },
      isSpeaking() {
        return running || items.length > 0;
      },
      lastEndedAt() {
        return Math.max(lastEndedAt, globalLastEndedAt);
      },
    };
    return api;
  }

  async function speakReply(text, opts = {}) {
    const clean = String(text || "").trim();
    if (!clean) return;
    stopSpeaking();
    const q = createSpeechQueue({ engine: opts.engine || "edge" });
    q.enqueue(clean, opts.engine || "edge");
  }

  function createVoiceController(opts) {
    const {
      micBtn,
      liveBtn,
      onState = () => {},
      onTranscript = () => {},
      onError = () => {},
      isAgentBusy = () => false,
      getConfig = () => ({ language: "auto", silenceMs: 1200, ttsEngine: "edge" }),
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
    let liveErrorStreak = 0;
    let voicedFrames = 0;
    let peakRms = 0;
    let startNoiseFloor = 0.008;

    const speechQueue = createSpeechQueue({
      getEngine: () => {
        const cfg = getConfig() || {};
        return cfg.ttsEngine || "edge";
      },
      onSpeakingChange: (playing) => {
        updateButtons();
        if (!liveActive || isSpeaking || transcribing) return;
        if (playing) {
          onState("speaking", "Speaking… talk to interrupt");
        } else {
          onState("listening", "Live voice ON — speak anytime");
        }
      },
    });

    function updateButtons() {
      const assistantSpeaking = speechQueue.isSpeaking();
      if (micBtn) {
        micBtn.classList.toggle("voice-rec", pttActive);
        micBtn.title = pttActive
          ? "Stop & execute voice command"
          : "Push to talk (click to speak)";
      }
      if (liveBtn) {
        liveBtn.classList.toggle("voice-live", liveActive);
        liveBtn.classList.toggle("voice-hearing", liveActive && isSpeaking);
        liveBtn.classList.toggle(
          "voice-speaking",
          liveActive && assistantSpeaking && !isSpeaking
        );
        liveBtn.title = liveActive
          ? isSpeaking
            ? "Live sync: hearing command…"
            : "Live sync ON — speak commands directly (click to stop)"
          : "Live sync mode (silent instant command execution)";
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

    function createRecorder(s, mime) {
      if (mime) {
        try {
          return new MediaRecorder(s, { mimeType: mime });
        } catch (_) {}
      }
      return new MediaRecorder(s);
    }

    async function sendAudioForTranscription(blob, mime, mode) {
      if (!blob || blob.size < 512) {
        if (mode === "ptt") onState("idle", "");
        return;
      }
      transcribing = true;
      onState("transcribing", "Transcribing voice…");
      const cfg = getConfig() || {};
      const lang = cfg.language || "auto";
      const ext = extFromMime(mime || blob.type);
      let shouldStopLive = false;
      try {
        const resp = await fetch(
          `/api/voice/transcribe?lang=${encodeURIComponent(lang)}`,
          {
            method: "POST",
            headers: {
              "Content-Type": (mime || blob.type || "audio/webm").split(";")[0],
              "X-Filename": `speech.${ext}`,
            },
            body: blob,
          }
        );
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          const msg =
            resp.status === 429
              ? "تم بلوغ حد الطلبات — انتظر دقيقة وأعد تشغيل Live"
              : data.detail || `Voice HTTP ${resp.status}`;
          const err = new Error(msg);
          err.status = resp.status;
          throw err;
        }
        liveErrorStreak = 0;
        const text = String(data.text || "").trim();
        if (text) {
          onState("ready", text);
          onTranscript(text, mode);
        } else {
          onState(
            liveActive ? "listening" : "idle",
            liveActive ? "Listening live…" : ""
          );
        }
      } catch (err) {
        const msg = err.message || "فشل تحويل الصوت إلى نص.";
        onError(msg);
        if (mode === "live" && liveActive) {
          liveErrorStreak += 1;
          const fatal =
            err.status === 401 ||
            err.status === 403 ||
            err.status === 429 ||
            /كود الدعوة|GROQ_API_KEY|انتهت جلسة|انتهت حصتك/i.test(msg);
          if (fatal || liveErrorStreak >= 3) {
            shouldStopLive = true;
          } else {
            onState("listening", msg);
          }
        } else {
          onState("error", msg);
        }
      } finally {
        transcribing = false;
        if (shouldStopLive) {
          stopLive();
          onState("error", "Live voice stopped — check voice/server settings");
        } else {
          updateButtons();
        }
      }
    }

    async function togglePTT() {
      if (liveActive) {
        stopLive();
      }
      speechQueue.cancel();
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
        const rec = createRecorder(s, mime);
        pttRecorder = rec;
        rec.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) pttChunks.push(e.data);
        };
        rec.onstop = () => {
          const usedMime = rec.mimeType || mime;
          const blob = new Blob(pttChunks, { type: usedMime || "audio/webm" });
          pttChunks = [];
          pttRecorder = null;
          if (!liveActive) releaseStream();
          sendAudioForTranscription(blob, usedMime, "ptt");
        };
        rec.start();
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
      let rec;
      try {
        rec = createRecorder(s, mime);
        liveRecorder = rec;
      } catch (_) {
        liveRecorder = null;
        return;
      }
      rec.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) liveChunks.push(e.data);
      };
      const started = performance.now();
      rec.onstop = () => {
        const dur = performance.now() - started;
        const usedMime = rec.mimeType || mime;
        const blob = new Blob(liveChunks, { type: usedMime || "audio/webm" });
        const uttVoiced = voicedFrames;
        const uttPeak = peakRms;
        const uttFloor = startNoiseFloor;
        liveChunks = [];
        voicedFrames = 0;
        peakRms = 0;
        if (liveRecorder === rec) liveRecorder = null;
        // Local zero-cost noise gate: drop clicks, coughs, and background rustle before calling Whisper!
        const minPeak = Math.max(0.024, uttFloor * 3.0);
        const likelyNoise = dur < 320 || uttVoiced < 4 || uttPeak < minPeak;
        if (liveActive && !likelyNoise) {
          sendAudioForTranscription(blob, usedMime, "live");
        } else if (liveActive && likelyNoise) {
          onState("listening", "Live sync ON — filtered noise");
        }
      };
      rec.start();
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
      speechQueue.cancel();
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
      speechQueue.cancel();
      try {
        const s = await ensureStream();
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) {
          throw new Error("Live VAD غير مدعوم في هذا المتصفح.");
        }
        audioCtx = new AudioCtx();
        if (audioCtx.state === "suspended") {
          await audioCtx.resume().catch(() => {});
        }
        const track = (s.getAudioTracks && s.getAudioTracks()[0]) || null;
        if (track) {
          track.onended = () => {
            if (liveActive) {
              stopLive();
              onError("انقطع الميكروفون — تم إيقاف الوضع المباشر.");
            }
          };
        }
        const src = audioCtx.createMediaStreamSource(s);
        analyser = audioCtx.createAnalyser();
        analyser.fftSize = 512;
        src.connect(analyser);

        const buf = new Float32Array(analyser.fftSize);
        liveActive = true;
        liveErrorStreak = 0;
        noiseFloor = 0.008;
        isSpeaking = false;
        aboveCount = 0;
        onState("listening", "Live sync ON — speak commands directly");
        updateButtons();

        vadTimer = setInterval(() => {
          if (!liveActive || !analyser) return;
          if (transcribing) return;
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) {
            sum += buf[i] * buf[i];
          }
          const rms = Math.sqrt(sum / buf.length);
          const threshold = Math.max(0.015, noiseFloor * 2.6);
          const now = performance.now();
          const cfg = getConfig() || {};
          const configuredSilence = Math.max(400, Math.min(4000, Number(cfg.silenceMs || 1200)));
          const assistantSpeaking = speechQueue.isSpeaking();

          // Echo-tail guard only if the user explicitly enabled TTS replies.
          if (!isSpeaking && !assistantSpeaking && now - speechQueue.lastEndedAt() < 240) {
            aboveCount = 0;
            return;
          }

          if (!isSpeaking) {
            if (assistantSpeaking) {
              const bargeThreshold = Math.max(0.055, threshold * 2.4);
              if (rms >= bargeThreshold) {
                aboveCount += 1;
                if (aboveCount >= 4) {
                  aboveCount = 0;
                  voicedFrames = 4;
                  peakRms = rms;
                  startNoiseFloor = noiseFloor;
                  speechQueue.cancel();
                  startLiveUtterance(s);
                }
              } else {
                aboveCount = 0;
              }
              return;
            }
            if (rms < threshold) {
              noiseFloor = noiseFloor * 0.94 + rms * 0.06;
              aboveCount = 0;
            } else {
              aboveCount += 1;
              if (aboveCount >= 2) {
                voicedFrames = 2;
                peakRms = rms;
                startNoiseFloor = noiseFloor;
                startLiveUtterance(s);
              }
            }
          } else {
            if (rms > peakRms) peakRms = rms;
            if (rms >= threshold * 0.85) {
              voicedFrames += 1;
              lastVoiceAt = now;
            }
            // Ultra-snappy instant-action cutoff in Live mode (480ms short command, 620ms longer).
            const spokenMs = now - speechStartedAt;
            const liveSilenceMs =
              spokenMs < 1800
                ? Math.min(configuredSilence, 480)
                : Math.min(configuredSilence, 620);
            if (now - lastVoiceAt >= liveSilenceMs || spokenMs >= 16000) {
              stopLiveUtteranceAndSend();
            }
          }
        }, 50);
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
      isSpeaking: () => speechQueue.isSpeaking(),
      enqueueSpeech: (text, eng) => speechQueue.enqueue(text, eng),
      cancelSpeech: () => speechQueue.cancel(),
      resetSpeechTurn: () => speechQueue.resetTurn(),
      didSpeakInTurn: () => speechQueue.didSpeakInTurn(),
    };
  }

  window.LocalAgentVoice = {
    createSpeechQueue,
    createVoiceController,
    splitIntoSpokenChunks,
    speakReply,
    stopSpeaking,
  };
})();
