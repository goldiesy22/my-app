import streamlit as st
import streamlit.components.v1 as components
from openai import OpenAI
from collections import Counter
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
import pandas as pd
import tempfile
import base64
import struct
import wave
import math
import os
import re
import io
import random

# 💡 한국 표준시(KST, UTC+9) 설정
KST = timezone(timedelta(hours=9))

def get_kst_now():
    return datetime.now(KST)

# 💡 깃허브 유출 방지: Secrets에서 키를 가져오며 앞뒤 공백/줄바꿈 자동 제거
API_KEY = st.secrets["OPENAI_API_KEY"].strip()
client = OpenAI(api_key=API_KEY)

st.set_page_config(page_title="맞춤형 기초학력 지원 앱", layout="wide")

# ==========================================
# 0. 커스텀 녹음기 (1초 지연 빨간불 점등 + 실시간 음파 파형)
# ==========================================
RECORDER_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<style>
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; }
  body { margin: 0; padding: 6px 2px; background: transparent; }
  .rec-card {
    border: 2px solid #E2E8F0;
    border-radius: 16px;
    padding: 14px 18px;
    background: #FFFFFF;
    box-shadow: 0 2px 8px rgba(0,0,0,0.04);
    transition: border-color 0.25s ease, background-color 0.25s ease;
  }
  .rec-card.warming { border-color: #F59E0B; background: #FFFBEB; }
  .rec-card.recording { border-color: #EF4444; background: #FEF2F2; }
  .top-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 10px;
  }
  .status-wrap { display: flex; align-items: center; gap: 10px; }
  .led {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #CBD5E1;
    flex-shrink: 0;
  }
  .led.warming {
    background: #F59E0B;
    box-shadow: 0 0 8px rgba(245, 158, 11, 0.7);
  }
  .led.recording {
    background: #EF4444;
    box-shadow: 0 0 12px rgba(239, 68, 68, 0.9);
    animation: pulse 1s infinite;
  }
  @keyframes pulse {
    0% { transform: scale(1); opacity: 1; }
    50% { transform: scale(1.25); opacity: 0.75; }
    100% { transform: scale(1); opacity: 1; }
  }
  .status-text { font-size: 15px; font-weight: 700; color: #334155; }
  .status-text.warming { color: #B45309; }
  .status-text.recording { color: #DC2626; }
  .btn-rec {
    border: none;
    border-radius: 12px;
    padding: 10px 18px;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
    color: #FFFFFF;
    background: #2563EB;
    transition: transform 0.1s ease, background 0.2s ease;
  }
  .btn-rec:hover { background: #1D4ED8; }
  .btn-rec:active { transform: scale(0.98); }
  .btn-rec.warming { background: #D97706; }
  .btn-rec.recording { background: #DC2626; }
  .btn-rec.recording:hover { background: #B91C1C; }
  canvas {
    width: 100%;
    height: 76px;
    display: block;
    border-radius: 10px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
  }
  .err-msg { color: #DC2626; font-size: 13px; margin-top: 6px; display: none; }
</style>
</head>
<body>
<div class="rec-card" id="card">
  <div class="top-row">
    <div class="status-wrap">
      <div class="led" id="led"></div>
      <div class="status-text" id="statusText">버튼을 누르면 1초 뒤 빨간 불이 켜져요</div>
    </div>
    <button class="btn-rec" id="actionBtn" type="button">🎤 눌러서 녹음 시작하기</button>
  </div>
  <canvas id="waveCanvas" width="760" height="76"></canvas>
  <div class="err-msg" id="errMsg"></div>
</div>

<script>
  let isStreamlitReady = false;
  let readyInterval = null;

  function sendToStreamlit(type, data) {
    window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: type }, data), "*");
  }

  function setFrameHeight() {
    sendToStreamlit("streamlit:setFrameHeight", { height: document.body.scrollHeight + 8 });
  }

  function notifyReady() {
    sendToStreamlit("streamlit:componentReady", { apiVersion: 1 });
  }

  window.addEventListener("message", function(event) {
    if (event.data && event.data.type === "streamlit:render") {
      isStreamlitReady = true;
      if (readyInterval) {
        clearInterval(readyInterval);
        readyInterval = null;
      }
      setFrameHeight();
    }
  });

  // Streamlit 부모 프레임이 준비될 때까지 componentReady 핸드셰이크 보장
  notifyReady();
  window.addEventListener("load", notifyReady);
  readyInterval = setInterval(function() {
    if (isStreamlitReady) {
      clearInterval(readyInterval);
      readyInterval = null;
      return;
    }
    notifyReady();
  }, 200);
  setTimeout(setFrameHeight, 80);

  const card = document.getElementById("card");
  const led = document.getElementById("led");
  const statusText = document.getElementById("statusText");
  const actionBtn = document.getElementById("actionBtn");
  const errMsg = document.getElementById("errMsg");
  const canvas = document.getElementById("waveCanvas");
  const ctx = canvas.getContext("2d");

  let state = "idle";
  let audioCtx = null;
  let mediaStream = null;
  let sourceNode = null;
  let analyser = null;
  let processor = null;
  let pcmChunks = [];
  let inputSampleRate = 44100;
  let warmTimer = null;
  let secTimer = null;
  let elapsedSec = 0;
  let animId = null;

  function showError(msg) {
    errMsg.textContent = msg;
    errMsg.style.display = "block";
    setFrameHeight();
  }

  function drawIdleWave() {
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "#CBD5E1";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(16, h / 2);
    ctx.lineTo(w - 16, h / 2);
    ctx.stroke();
  }
  drawIdleWave();

  function drawLiveWave() {
    if (state === "idle" || !analyser) return;
    animId = requestAnimationFrame(drawLiveWave);

    const w = canvas.width;
    const h = canvas.height;
    const bufferLength = analyser.fftSize;
    const dataArray = new Uint8Array(bufferLength);
    analyser.getByteTimeDomainData(dataArray);

    ctx.clearRect(0, 0, w, h);

    ctx.strokeStyle = "#E2E8F0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, h / 2);
    ctx.lineTo(w, h / 2);
    ctx.stroke();

    ctx.lineWidth = 3;
    ctx.strokeStyle = (state === "recording") ? "#EF4444" : "#F59E0B";
    ctx.beginPath();

    const sliceWidth = w / bufferLength;
    let x = 0;
    for (let i = 0; i < bufferLength; i++) {
      const v = dataArray[i] / 128.0;
      const y = (v * h) / 2;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
      x += sliceWidth;
    }
    ctx.lineTo(w, h / 2);
    ctx.stroke();
  }

  function downsampleBuffer(buffer, sampleRate, outRate) {
    if (outRate >= sampleRate) return buffer;
    const ratio = sampleRate / outRate;
    const newLength = Math.round(buffer.length / ratio);
    const result = new Float32Array(newLength);
    let offsetResult = 0;
    let offsetBuffer = 0;
    while (offsetResult < result.length) {
      const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
      let accum = 0, count = 0;
      for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
        accum += buffer[i];
        count++;
      }
      result[offsetResult] = count > 0 ? accum / count : 0;
      offsetResult++;
      offsetBuffer = nextOffsetBuffer;
    }
    return result;
  }

  function encodeWAV(samples, sampleRate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    function writeString(offset, str) {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    }
    writeString(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeString(8, "WAVE");
    writeString(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(36, "data");
    view.setUint32(40, samples.length * 2, true);

    let offset = 44;
    for (let i = 0; i < samples.length; i++, offset += 2) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return buffer;
  }

  function arrayBufferToBase64(buffer) {
    let binary = "";
    const bytes = new Uint8Array(buffer);
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  async function startRecording() {
    errMsg.style.display = "none";
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
        }
      });
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AudioContextClass();
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      inputSampleRate = audioCtx.sampleRate;

      sourceNode = audioCtx.createMediaStreamSource(mediaStream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.8;

      processor = audioCtx.createScriptProcessor(4096, 1, 1);
      pcmChunks = [];

      processor.onaudioprocess = function(e) {
        if (state === "warming") {
          // 예열 중에는 최근 2개 청크(~0.18초)만 유지해 첫 음절 잘림 방지 및 앞부분 긴 무음 제거
          const channelData = e.inputBuffer.getChannelData(0);
          pcmChunks.push(new Float32Array(channelData));
          if (pcmChunks.length > 2) {
            pcmChunks.shift();
          }
        } else if (state === "recording") {
          const channelData = e.inputBuffer.getChannelData(0);
          pcmChunks.push(new Float32Array(channelData));
        }
      };

      sourceNode.connect(analyser);
      analyser.connect(processor);
      processor.connect(audioCtx.destination);

      state = "warming";
      card.className = "rec-card warming";
      led.className = "led warming";
      statusText.className = "status-text warming";
      statusText.textContent = "⏳ 마이크 켜는 중... (1초 뒤 빨간 불이 켜지면 말하세요)";
      actionBtn.className = "btn-rec warming";
      actionBtn.textContent = "⏹️ 녹음 취소";
      drawLiveWave();

      warmTimer = setTimeout(function() {
        if (state !== "warming") return;
        state = "recording";
        elapsedSec = 0;
        card.className = "rec-card recording";
        led.className = "led recording";
        statusText.className = "status-text recording";
        statusText.textContent = "🔴 녹음 중! 지금 또박또박 읽어보세요 (0초)";
        actionBtn.className = "btn-rec recording";
        actionBtn.textContent = "⏹️ 다 읽었어요 (녹음 끝내기)";

        secTimer = setInterval(function() {
          elapsedSec += 1;
          statusText.textContent = `🔴 녹음 중! 지금 또박또박 읽어보세요 (${elapsedSec}초)`;
        }, 1000);
      }, 1000);

    } catch (err) {
      showError("⚠️ 마이크 권한을 허용해 주세요: " + err.message);
    }
  }

  function stopAndSendRecording() {
    clearTimeout(warmTimer);
    clearInterval(secTimer);
    if (animId) cancelAnimationFrame(animId);

    const prevState = state;
    state = "idle";

    try { if (processor) { processor.disconnect(); processor = null; } } catch (e) {}
    try { if (analyser) { analyser.disconnect(); analyser = null; } } catch (e) {}
    try { if (sourceNode) { sourceNode.disconnect(); sourceNode = null; } } catch (e) {}
    if (mediaStream) {
      mediaStream.getTracks().forEach(t => t.stop());
      mediaStream = null;
    }
    if (audioCtx) {
      audioCtx.close().catch(() => {});
      audioCtx = null;
    }

    card.className = "rec-card";
    led.className = "led";
    statusText.className = "status-text";
    actionBtn.className = "btn-rec";
    actionBtn.textContent = "🎤 눌러서 녹음 시작하기";
    drawIdleWave();

    if (prevState === "warming" || pcmChunks.length === 0) {
      statusText.textContent = "빨간 불이 켜진 뒤에 읽고 끝내기 버튼을 눌러주세요!";
      return;
    }

    let totalLen = 0;
    for (const chunk of pcmChunks) totalLen += chunk.length;

    if (totalLen < Math.floor(inputSampleRate * 0.1)) {
      statusText.textContent = "녹음 시간이 너무 짧아요. 빨간 불이 켜진 뒤 또박또박 읽고 끝내기를 눌러주세요!";
      return;
    }

    statusText.textContent = "✅ 녹음 완료! AI 선생님이 확인하고 있어요...";

    try {
      const merged = new Float32Array(totalLen);
      let offset = 0;
      for (const chunk of pcmChunks) {
        merged.set(chunk, offset);
        offset += chunk.length;
      }

      const downsampled = downsampleBuffer(merged, inputSampleRate, 16000);
      const wavBuffer = encodeWAV(downsampled, 16000);
      const b64 = arrayBufferToBase64(wavBuffer);

      notifyReady();
      sendToStreamlit("streamlit:setComponentValue", {
        value: { b64: b64, nonce: String(Date.now()) },
        dataType: "json"
      });
    } catch (err) {
      showError("⚠️ 녹음 데이터 전송 중 오류가 발생했어요: " + err.message);
    }
  }

  actionBtn.addEventListener("click", function() {
    if (state === "idle") {
      startRecording();
    } else {
      stopAndSendRecording();
    }
  });
</script>
</body>
</html>
"""

@st.cache_resource
def get_waveform_recorder_component():
    comp_dir = os.path.join(tempfile.gettempdir(), "kst_waveform_recorder_v3")
    os.makedirs(comp_dir, exist_ok=True)
    index_path = os.path.join(comp_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(RECORDER_HTML)
    return components.declare_component("kst_waveform_recorder_v3", path=comp_dir)

waveform_recorder = get_waveform_recorder_component()

def render_waveform_mic(key: str):
    """새로운 녹음이 완료되었을 때만 WAV 바이트를 반환"""
    res = waveform_recorder(key=key, default=None)
    if isinstance(res, dict) and res.get("b64") and res.get("nonce"):
        nonce_key = f"_handled_nonce_{key}"
        if st.session_state.get(nonce_key) != res["nonce"]:
            st.session_state[nonce_key] = res["nonce"]
            return base64.b64decode(res["b64"])
    return None

# ==========================================
# 0-1. 의미단위(어절) 내부 글자 간 1초 이상 공백 감지 헬퍼
# ==========================================
def normalize_korean_only(text: str) -> str:
    return re.sub(r"[^가-힣0-9]", "", text)

def split_meaning_units(sentences: list[str]) -> list[str]:
    """문장 리스트에서 각 의미단위(어절, 문장부호 제거) 리스트를 반환"""
    units = []
    for sent in sentences:
        for raw_w in sent.split():
            clean_w = normalize_korean_only(raw_w)
            if clean_w:
                units.append(clean_w)
    return units

def _extract_word_tokens(whisper_words) -> list[dict]:
    tokens = []
    if not whisper_words:
        return tokens
    for item in whisper_words:
        if isinstance(item, dict):
            w = item.get("word", "")
            st_t = item.get("start", 0.0)
            en_t = item.get("end", 0.0)
        else:
            w = getattr(item, "word", "")
            st_t = getattr(item, "start", 0.0)
            en_t = getattr(item, "end", 0.0)
        cw = normalize_korean_only(str(w))
        if cw:
            tokens.append({"word": cw, "start": float(st_t), "end": float(en_t)})
    return tokens

def _find_internal_silences_in_window(wav_bytes: bytes, win_start: float, win_end: float, min_pause_sec: float = 1.0):
    """특정 시간 구간 [win_start, win_end] 내에서 발화 사이의 무음 구간(>= min_pause_sec)을 찾아 반환"""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
            samples = struct.unpack(f"<{len(frames)//2}h", frames)
            if not samples:
                return []

            step = max(1, int(rate * 0.02))  # 20ms 단위 분석
            energies = []
            for i in range(0, len(samples), step):
                chunk = samples[i:i+step]
                rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
                energies.append(rms)

            global_peak = max(energies) if energies else 0
            if global_peak < 250:
                return []
            thresh = max(250.0, global_peak * 0.12)

            i_start = max(0, int(win_start / 0.02))
            i_end = min(len(energies), int(math.ceil(win_end / 0.02)))
            sub_active = [e > thresh for e in energies[i_start:i_end]]
            if not any(sub_active):
                return []

            first_sp = sub_active.index(True)
            last_sp = len(sub_active) - 1 - sub_active[::-1].index(True)
            if last_sp <= first_sp:
                return []

            silences = []
            run_start = None
            for idx in range(first_sp, last_sp + 1):
                if not sub_active[idx]:
                    if run_start is None:
                        run_start = idx
                else:
                    if run_start is not None:
                        dur = (idx - run_start) * 0.02
                        if dur >= min_pause_sec:
                            silences.append({
                                "start": (i_start + run_start) * 0.02,
                                "end": (i_start + idx) * 0.02,
                                "dur": dur,
                                "speech_first": (i_start + first_sp) * 0.02,
                                "speech_last": (i_start + last_sp + 1) * 0.02,
                            })
                        run_start = None
            return silences
    except Exception:
        return []

def detect_intra_unit_pauses(target_sentences: list[str], wav_bytes: bytes, whisper_words, min_pause_sec: float = 1.0):
    """
    의미단위(어절) 내부의 글자들 사이에서 min_pause_sec(1.0초) 이상의 간격이 발생한 경우를 감지.
    """
    units = split_meaning_units(target_sentences)
    clean_tokens = _extract_word_tokens(whisper_words)
    if not units or not clean_tokens:
        return []

    target_chars = []
    char_to_unit = []
    for u_idx, u in enumerate(units):
        for ch in u:
            target_chars.append(ch)
            char_to_unit.append(u_idx)
    target_str = "".join(target_chars)

    spoken_chars = []
    char_to_token = []
    for t_idx, tok in enumerate(clean_tokens):
        for ch in tok["word"]:
            spoken_chars.append(ch)
            char_to_token.append(t_idx)
    spoken_str = "".join(spoken_chars)

    if not target_str or not spoken_str:
        return []

    sm = SequenceMatcher(None, target_str, spoken_str)
    token_unit_votes = [dict() for _ in clean_tokens]
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                u_idx = char_to_unit[i1 + offset]
                t_idx = char_to_token[j1 + offset]
                token_unit_votes[t_idx][u_idx] = token_unit_votes[t_idx].get(u_idx, 0) + 1

    unit_tokens = [[] for _ in units]
    last_u = 0
    for t_idx, tok in enumerate(clean_tokens):
        votes = token_unit_votes[t_idx]
        if votes:
            best_u = max(votes.items(), key=lambda x: x[1])[0]
            last_u = best_u
        else:
            best_u = last_u
        unit_tokens[best_u].append(tok)

    violations = []
    for u_idx, u_text in enumerate(units):
        toks = unit_tokens[u_idx]
        if not toks:
            continue

        if len(toks) >= 2:
            has_long_gap = False
            max_gap = 0.0
            parts = [toks[0]["word"]]
            for k in range(len(toks) - 1):
                gap = max(0.0, toks[k + 1]["start"] - toks[k]["end"])
                if gap >= min_pause_sec:
                    has_long_gap = True
                    max_gap = max(max_gap, gap)
                    parts.append(f"[ ⏸️ {gap:.1f}초 공백 ]")
                parts.append(toks[k + 1]["word"])
            if has_long_gap:
                violations.append({
                    "unit": u_text,
                    "broken_display": " ".join(parts),
                    "max_gap": round(max_gap, 1),
                })
                continue

        for tok in toks:
            w_str = tok["word"]
            if len(w_str) >= 2 and (tok["end"] - tok["start"]) >= min_pause_sec:
                silences = _find_internal_silences_in_window(wav_bytes, tok["start"], tok["end"], min_pause_sec)
                if silences:
                    sp_first = silences[0]["speech_first"]
                    sp_last = silences[0]["speech_last"]
                    total_sil = sum(s["dur"] for s in silences)
                    total_sp = max(0.05, (sp_last - sp_first) - total_sil)

                    pieces = []
                    prev_sp_start = sp_first
                    prev_char_idx = 0
                    elapsed_sp = 0.0
                    max_gap = 0.0

                    for s in silences:
                        elapsed_sp += max(0.0, s["start"] - prev_sp_start)
                        ratio = min(0.99, max(0.01, elapsed_sp / total_sp))
                        char_idx = max(prev_char_idx + 1, min(len(w_str) - 1, round(len(w_str) * ratio)))
                        pieces.append(w_str[prev_char_idx:char_idx])
                        pieces.append(f"[ ⏸️ {s['dur']:.1f}초 공백 ]")
                        prev_char_idx = char_idx
                        prev_sp_start = s["end"]
                        max_gap = max(max_gap, s["dur"])
                        if prev_char_idx >= len(w_str) - 1:
                            break

                    pieces.append(w_str[prev_char_idx:])
                    violations.append({
                        "unit": u_text,
                        "broken_display": " ".join(pieces),
                        "max_gap": round(max_gap, 1),
                    })
                    break

    return violations

def render_intra_pause_feedback(violations: list[dict]):
    """의미단위 내 1초 이상 공백이 감지되었을 때 공백 위치를 시각적으로 피드백"""
    items_html = "".join(
        f"<li style='margin: 6px 0; font-size: 18px;'>"
        f"원래 의미단위: <b>'{v['unit']}'</b> &nbsp;➡️&nbsp; "
        f"<span style='color: #DC2626; font-weight: 800;'>{v['broken_display']}</span>"
        f"</li>"
        for v in violations
    )
    st.markdown(
        f"<div style='background-color: #FEF2F2; border: 2px solid #F87171; border-radius: 14px; padding: 16px 20px; margin: 10px 0;'>"
        f"<div style='font-size: 16px; font-weight: 800; color: #B91C1C; margin-bottom: 6px;'>"
        f"⏸️ 의미단위 안의 글자 사이가 1초 이상 떨어져 공백이 생겼어요!</div>"
        f"<ul style='margin: 6px 0 8px 18px; padding: 0; color: #1E293B;'>{items_html}</ul>"
        f"<div style='font-size: 14px; color: #7F1D1D;'>"
        f"💡 같은 의미단위(<code>/</code> 사이) 안의 글자들은 중간에 멈추지 말고 한 번에 이어서 붙여 읽어보세요!</div>"
        f"</div>",
        unsafe_allow_html=True
    )

# ==========================================
# 0-2. 음성 자료 지원(TTS 읽어주기) 헬퍼
# ==========================================
def _prepend_silence_to_wav(wav_bytes: bytes, silence_sec: float = 0.3) -> bytes:
    """WAV 오디오 앞부분에 무음 구간을 삽입해 재생 시작 시 첫 음절 잘림 방지"""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf_in:
        nchannels = wf_in.getnchannels()
        sampwidth = wf_in.getsampwidth()
        framerate = wf_in.getframerate()
        frames = wf_in.readframes(wf_in.getnframes())
    
    silence_bytes = b"\x00" * (int(framerate * silence_sec) * nchannels * sampwidth)
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as wf_out:
        wf_out.setnchannels(nchannels)
        wf_out.setsampwidth(sampwidth)
        wf_out.setframerate(framerate)
        wf_out.writeframes(silence_bytes + frames)
    return out_buf.getvalue()

def prepare_tts_audio(slot_key: str, text_to_read: str, speed: float = 0.82, label: str = ""):
    """텍스트를 음성으로 변환해 세션에 저장 (자동 재생하지 않고 플레이어 준비)"""
    if "tts_cache" not in st.session_state:
        st.session_state.tts_cache = {}
    if "active_tts" not in st.session_state:
        st.session_state.active_tts = {}
    
    cache_key = f"wav_pad03:{speed}:{text_to_read}"
    if cache_key not in st.session_state.tts_cache:
        with st.spinner("🔊 선생님 목소리를 준비하고 있어요..."):
            try:
                speech = client.audio.speech.create(
                    model="tts-1",
                    voice="nova",
                    input=text_to_read,
                    speed=speed,
                    response_format="wav"
                )
                padded_wav = _prepend_silence_to_wav(speech.content, silence_sec=0.3)
                st.session_state.tts_cache[cache_key] = (padded_wav, "audio/wav")
            except Exception:
                speech = client.audio.speech.create(
                    model="tts-1",
                    voice="nova",
                    input=text_to_read,
                    speed=speed
                )
                st.session_state.tts_cache[cache_key] = (speech.content, "audio/mp3")
    
    audio_bytes, audio_fmt = st.session_state.tts_cache[cache_key]
    st.session_state.active_tts[slot_key] = {
        "bytes": audio_bytes,
        "format": audio_fmt,
        "label": label
    }

def render_tts_player(slot_key: str):
    """준비된 음성이 있으면 자동 재생 없이 플레이어를 표시해 사용자가 재생 버튼(▶)을 눌러 듣도록 제공"""
    active = st.session_state.get("active_tts", {}).get(slot_key)
    if active:
        label_prefix = f"**[{active['label']}]** " if active.get("label") else ""
        st.caption(f"👇 {label_prefix}아래 플레이어의 **재생 버튼(▶)**을 눌러 소리를 들어보세요!")
        st.audio(active["bytes"], format=active["format"])

# ==========================================
# 1. 비슷한 글자 찾기 데이터 (초등 1·2학년 교과서 및 일상생활 한 글자 낱말 통합)
# ==========================================
CHOSUNG = ['ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ']
JUNGSUNG = ['ㅏ', 'ㅐ', 'ㅑ', 'ㅒ', 'ㅓ', 'ㅔ', 'ㅕ', 'ㅖ', 'ㅗ', 'ㅘ', 'ㅙ', 'ㅚ', 'ㅛ', 'ㅜ', 'ㅝ', 'ㅞ', 'ㅟ', 'ㅠ', 'ㅡ', 'ㅢ', 'ㅣ']
JONGSUNG = ['', 'ㄱ', 'ㄲ', 'ㄳ', 'ㄴ', 'ㄵ', 'ㄶ', 'ㄷ', 'ㄹ', 'ㄺ', 'ㄻ', 'ㄼ', 'ㄽ', 'ㄾ', 'ㄿ', 'ㅀ', 'ㅁ', 'ㅂ', 'ㅄ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ']

SINGLE_CHAR_WORDS = [
    # 받침 없는 한 글자 낱말
    "개", "게", "귀", "나", "너", "뒤", "무", "배", "벼", "비",
    "새", "소", "시", "자", "쥐", "차", "코", "키", "파", "해", "혀",
    # 받침 있는 한 글자 낱말
    "강", "곰", "공", "국", "글", "김", "길", "꿈", "꽃", "눈",
    "달", "닭", "돌", "땅", "떡", "말", "몸", "물", "문", "발",
    "밤", "밥", "방", "뱀", "별", "병", "봄", "북", "불", "빵",
    "산", "상", "섬", "손", "숲", "실", "약", "양", "옷", "왕",
    "입", "집", "창", "책", "춤", "컵", "콩", "탑", "팔", "풀",
    "흙", "힘"
]

def generate_word(exclude_word=None):
    """교과서·실생활 한 글자 낱말 목록에서 직전 글자와 겹치지 않게 랜덤 반환"""
    while True:
        word = random.choice(SINGLE_CHAR_WORDS)
        if word != exclude_word:
            return word

def decompose_syllable(char: str):
    code = ord(char) - 0xAC00
    cho = CHOSUNG[code // 588]
    jung = JUNGSUNG[(code % 588) // 28]
    jong = JONGSUNG[code % 28]
    return cho, jung, jong

def render_k1_feedback(fb: dict):
    """[국어 1] AI 선생님 피드백 UI 렌더링 (리런 후에도 유지)"""
    if not fb:
        return
    if fb.get("audio_bytes"):
        st.caption("🎧 내가 방금 녹음한 소리:")
        st.audio(fb["audio_bytes"], format="audio/wav")

    if fb.get("type") == "error_msg":
        st.error(fb["message"])
        return
    if fb.get("type") == "warning_msg":
        st.warning(fb["message"])
        return

    st.info(f"🎤 학생이 낸 소리: **{fb['spoken_text']}**")
    st.error(f"💡 **'{fb['spoken_char']}'**(으)로 들렸어요! **{fb['wrong_desc']}** 부분을 구별해서 다시 읽어볼까요?")

    t_cho, t_jung, t_jong = fb["t_cho"], fb["t_jung"], fb["t_jong"]
    cho_html = f"<span style='color: #DC2626;'>{t_cho}</span>" if not fb["cho_ok"] else t_cho
    jung_html = f"<span style='color: #2563EB;'>{t_jung}</span>" if not fb["jung_ok"] else t_jung

    if t_jong != "":
        jong_html = f"<span style='color: #16A34A;'>{t_jong}</span>" if not fb["jong_ok"] else t_jong
        jamo_desc = f"정답은 <b>{cho_html}</b> + <b>{jung_html}</b> + <b>{jong_html}</b> 예요."
    else:
        jamo_desc = f"정답은 받침 없는 <b>{cho_html}</b> + <b>{jung_html}</b> 예요."

    st.markdown(
        f"<div style='background-color: #FFFBEB; border: 2px solid #F59E0B; border-radius: 14px; padding: 14px 18px; margin-top: 8px; text-align: center;'>"
        f"<div style='font-size: 20px; color: #1E293B; margin-bottom: 6px;'>{jamo_desc}</div>"
        f"<div style='font-size: 14px; color: #92400E;'>👆 위의 <b>🔊 글자 소리 들어보기</b> 버튼을 눌러 선생님 소리와 비교한 뒤 다시 녹음해 보세요!</div>"
        f"</div>",
        unsafe_allow_html=True
    )

# ==========================================
# 2. 띄어 읽기 연습 데이터 (초등 1~2학년 수준 2어절 / 3어절)
# ==========================================
SENTENCES_2_EOJEOL = [
    "나비가 날아간다.",
    "강아지가 달린다.",
    "꽃이 피었습니다.",
    "구름이 흘러간다.",
    "바람이 붑니다.",
    "아기가 웃습니다.",
    "새가 노래한다.",
    "비가 내립니다.",
    "사과가 맛있습니다.",
    "학교에 갑니다.",
    "책을 읽습니다.",
    "친구를 만났습니다.",
    "별이 반짝인다.",
    "나무가 자랍니다.",
    "고양이가 잠잔다."
]

SENTENCES_3_EOJEOL = [
    "아버지가 방에 들어가신다.",
    "아기가 방에서 놀아요.",
    "동생이 우유를 마신다.",
    "고양이가 생선을 먹는다.",
    "선생님이 책을 읽으신다.",
    "친구가 공을 던진다.",
    "엄마가 사과를 깎으신다.",
    "다람쥐가 도토리를 줍는다.",
    "개구리가 연못에 빠졌다.",
    "하늘에 무지개가 떴다.",
    "아이들이 운동장에서 논다.",
    "참새가 나무에 앉았다.",
    "할머니가 꽃을 가꾸신다.",
    "우리가 교실을 청소한다.",
    "형아가 연을 날린다."
]

def generate_sentence(stage, exclude_sentence=None):
    pool = SENTENCES_2_EOJEOL if stage == 1 else SENTENCES_3_EOJEOL
    while True:
        sentence = random.choice(pool)
        if sentence != exclude_sentence:
            return sentence

def format_slash_hint(sentence):
    """문장의 의미단위(어절) 사이에 빗금(/)을 삽입하여 반환"""
    end_punct = sentence[-1] if sentence[-1] in [".", "!", "?"] else ""
    body = sentence[:-1] if end_punct else sentence
    return " / ".join(body.split()) + end_punct

def format_phrased_tts_text(sentence):
    """TTS가 의미단위(어절)마다 실제로 숨을 고르며 끊어 읽도록 쉼표 간격 부여"""
    end_punct = sentence[-1] if sentence[-1] in [".", "!", "?"] else "."
    body = sentence[:-1] if sentence[-1] in [".", "!", "?"] else sentence
    return ", ".join(body.split()) + end_punct

# ==========================================
# 3. 긴 글 읽기 연습 데이터 (1단계: 짧은 문단 / 2단계: 긴 문단)
# ==========================================
PARAGRAPHS_SHORT = [
    {
        "unit": "1학년 국어 · 나와 가족",
        "sentences": [
            "우리 가족은 모두 네 명입니다.",
            "아침마다 다 같이 모여 맛있게 밥을 먹습니다.",
            "나는 우리 가족을 정말 사랑합니다."
        ]
    },
    {
        "unit": "1학년 국어 · 학교와 이웃",
        "sentences": [
            "아침에 일찍 일어나 가방을 메고 학교에 갑니다.",
            "교실 문을 열고 친구들에게 반갑게 인사합니다.",
            "오늘도 선생님과 재미있는 공부를 합니다."
        ]
    },
    {
        "unit": "1학년 국어 · 문장 부호 살려 읽기",
        "sentences": [
            "봄비가 촉촉하게 내립니다.",
            "땅속에서 작은 새싹이 고개를 내밉니다.",
            "와, 노란 개나리꽃도 활짝 피었습니다!"
        ]
    },
    {
        "unit": "1학년 국어 · 자연과 동물",
        "sentences": [
            "하얀 토끼가 풀밭에서 깡충깡충 뜁니다.",
            "귀를 쫑긋 세우고 주위를 둘러봅니다.",
            "달콤한 당근을 찾았는지 기분이 좋아 보입니다."
        ]
    },
    {
        "unit": "1학년 국어 · 바른 생활",
        "sentences": [
            "점심시간에 친구들과 운동장에서 공놀이를 했습니다.",
            "종이 울리자 손을 깨끗이 씻고 교실로 들어왔습니다.",
            "자리에 바르게 앉아 다음 수업을 준비합니다."
        ]
    }
]

PARAGRAPHS_LONG = [
    {
        "unit": "2학년 국어 · 겪은 일 나타내기",
        "sentences": [
            "주말에 가족과 함께 가까운 공원에 다녀왔습니다.",
            "시원한 바람이 불어서 산책하기에 딱 좋았습니다.",
            "연못 위에서 헤엄치는 오리 가족도 보았습니다.",
            "다음에 또 놀러 오자고 약속하며 집으로 돌아왔습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 분위기를 살려 읽기",
        "sentences": [
            "깊은 밤 숲속에 조용히 달빛이 비칩니다.",
            "부엉이 한 마리가 나뭇가지에 앉아 노래를 부릅니다.",
            "풀벌레들도 작은 목소리로 장단을 맞춥니다.",
            "숲속 친구들이 모두 행복한 꿈을 꾸며 잠이 듭니다."
        ]
    },
    {
        "unit": "2학년 국어 · 마음을 전해요",
        "sentences": [
            "친구가 미술 시간에 색연필을 빌려주었습니다.",
            "덕분에 멋진 그림을 끝까지 완성할 수 있었습니다.",
            "나는 친구에게 고맙다고 진심을 담아 말했습니다.",
            "서로 돕고 배려하니 우리 반이 더욱 따뜻해졌습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 장면을 상상하며",
        "sentences": [
            "여름 방학에 할머니 댁 마당에서 수박을 먹었습니다.",
            "빨갛고 시원한 수박이 입안에서 사르르 녹았습니다.",
            "밤하늘에는 반짝이는 별들이 가득 떠 있었습니다.",
            "평상에 누워 별자리를 찾던 시간이 오래 기억에 남습니다."
        ]
    },
    {
        "unit": "2학년 국어 · 서로 존중해요",
        "sentences": [
            "친구와 이야기할 때는 상대방의 눈을 바라봅니다.",
            "친구가 말을 마칠 때까지 끝까지 귀 기울여 듣습니다.",
            "고운 말로 대답하면 듣는 사람도 기분이 좋아집니다.",
            "우리는 서로의 마음을 아끼는 멋진 이학년입니다."
        ]
    }
]

def generate_paragraph(stage, exclude_text=None):
    pool = PARAGRAPHS_SHORT if stage == 1 else PARAGRAPHS_LONG
    while True:
        item = random.choice(pool)
        full_text = " ".join(item["sentences"])
        if full_text != exclude_text:
            return item

def evaluate_paragraph_reading(target_sentences, spoken_text):
    target_full = " ".join(target_sentences)
    norm_target = normalize_korean_only(target_full)
    norm_spoken = normalize_korean_only(spoken_text)
    
    if not norm_spoken:
        return 0.0, []
    
    ratio = SequenceMatcher(None, norm_target, norm_spoken).ratio()
    accuracy = round(ratio * 100, 1)
    
    target_words = [re.sub(r"[^\w가-힣]", "", w) for w in target_full.split()]
    spoken_words = [re.sub(r"[^\w가-힣]", "", w) for w in spoken_text.split()]
    
    missing_or_wrong = []
    for tw in target_words:
        if not tw:
            continue
        if tw in spoken_words or tw in norm_spoken:
            continue
        best_sim = max([SequenceMatcher(None, tw, sw).ratio() for sw in spoken_words], default=0.0)
        if best_sim < 0.7:
            missing_or_wrong.append(tw)
            
    return accuracy, missing_or_wrong

# ==========================================
# 4. 수학 학습 데이터 (초등 1·2학년 교육과정 맞춤형)
# ==========================================

COMPARE_TEMPLATES_G1 = [
    ("9까지의 수", "바구니에 사과 {n1}개와 배 {n2}개가 있습니다.", "어느 과일이 더 많나요?", "두 과일의 개수를 비교해 보세요."),
    ("9까지의 수", "책상 위에 연필 {n1}자루와 지우개 {n2}개가 있습니다.", "어느 학용품이 더 적은가요?", "두 학용품의 수를 비교해 보세요."),
    ("9까지의 수", "운동장에 강아지 {n1}마리와 고양이 {n2}마리가 있습니다.", "어느 동물이 더 많나요?", "두 동물의 수를 비교해 보세요."),
    ("9까지의 수", "접시에 딸기 {n1}개와 귤 {n2}개가 놓여 있습니다.", "어느 과일이 더 적은가요?", "두 과일의 수를 비교해 보세요."),
    ("9까지의 수", "꽃병에 장미 {n1}송이와 튤립 {n2}송이가 꽂혀 있습니다.", "어느 꽃이 더 많나요?", "두 꽃의 송이 수를 비교해 보세요."),
    ("9까지의 수", "민수는 사탕 {n1}개, 지수는 사탕 {n2}개를 가지고 있습니다.", "누가 더 많이 가지고 있나요?", "두 친구의 사탕 수를 비교해 보세요."),
    ("50까지의 수", "구슬이 빨간 통에 {n1}개, 파란 통에 {n2}개 들어 있습니다.", "어느 통에 구슬이 더 많나요?", "두 통의 구슬 수를 비교해 보세요."),
    ("50까지의 수", "서연이는 딱지 {n1}장, 도윤이는 딱지 {n2}장을 모았습니다.", "누가 더 많이 모았나요?", "두 친구의 딱지 수를 비교해 보세요."),
    ("50까지의 수", "꽃밭에 나비 {n1}마리와 꿀벌 {n2}마리가 날아다닙니다.", "어느 곤충이 더 많은가요?", "두 곤충의 수를 비교해 보세요."),
    ("50까지의 수", "상자 안에 초록 블록 {n1}개와 노란 블록 {n2}개가 있습니다.", "어느 블록이 더 적은가요?", "두 블록의 개수를 비교해 보세요."),
    ("50까지의 수", "학급 문고에 동화책 {n1}권과 위인전 {n2}권이 있습니다.", "어느 책이 더 많나요?", "두 책의 권수를 비교해 보세요."),
    ("50까지의 수", "하은이는 종이학 {n1}마리, 시우는 종이학 {n2}마리를 접었습니다.", "누가 더 많이 접었나요?", "두 친구의 종이학 수를 비교해 보세요."),
    ("100까지의 수", "도서관 책꽂이에 그림책 {n1}권과 과학책 {n2}권이 있습니다.", "어느 책이 더 많나요?", "두 책의 권수를 비교해 보세요."),
    ("100까지의 수", "과수원에서 오전에 귤 {n1}개, 오후에 귤 {n2}개를 땄습니다.", "언제 귤을 더 많이 땄나요?", "오전과 오후의 귤 수를 비교해 보세요."),
    ("100까지의 수", "색종이가 하늘색 {n1}장, 분홍색 {n2}장 있습니다.", "어느 색종이가 더 적은가요?", "두 색종이의 장수를 비교해 보세요."),
    ("100까지의 수", "농장에 병아리 {n1}마리와 오리 {n2}마리가 있습니다.", "어느 동물이 더 많은가요?", "두 동물의 수를 비교해 보세요."),
    ("100까지의 수", "수족관에 금붕어 {n1}마리와 열대어 {n2}마리가 헤엄치고 있습니다.", "어느 물고기가 더 적은가요?", "두 물고기의 수를 비교해 보세요."),
    ("100까지의 수", "지민이는 스티커 {n1}장, 현우는 스티커 {n2}장을 가지고 있습니다.", "누가 더 많이 가지고 있나요?", "두 친구의 스티커 수를 비교해 보세요."),
]

COMPARE_TEMPLATES_G2 = [
    ("세 자리 수", "학교 도서관에 동화책 {n1}권과 과학책 {n2}권이 있습니다.", "어느 책이 더 많나요?", "두 책의 권수를 비교해 보세요."),
    ("세 자리 수", "과수원에서 어제는 사과 {n1}개, 오늘은 사과 {n2}개를 땄습니다.", "언제 사과를 더 많이 땄나요?", "어제와 오늘의 사과 수를 비교해 보세요."),
    ("세 자리 수", "줄넘기를 지훈이는 {n1}번, 하은이는 {n2}번 넘었습니다.", "누가 더 많이 넘었나요?", "두 친구의 줄넘기 횟수를 비교해 보세요."),
    ("세 자리 수", "큰 상자에는 블록 {n1}개, 작은 상자에는 블록 {n2}개가 들어 있습니다.", "어느 상자에 블록이 더 적은가요?", "두 상자의 블록 수를 비교해 보세요."),
    ("세 자리 수", "문구점에 공책 {n1}권과 스케치북 {n2}권이 있습니다.", "어느 학용품이 더 많나요?", "두 학용품의 수를 비교해 보세요."),
    ("세 자리 수", "농장에 젖소 {n1}마리와 양 {n2}마리가 있습니다.", "어느 동물이 더 적은가요?", "두 동물의 수를 비교해 보세요."),
    ("세 자리 수", "빵집에서 오전에는 식빵 {n1}개, 오후에는 식빵 {n2}개를 구웠습니다.", "언제 식빵을 더 많이 구웠나요?", "오전과 오후의 식빵 수를 비교해 보세요."),
    ("세 자리 수", "미술실에 크레파스 {n1}자루와 색연필 {n2}자루가 있습니다.", "어느 미술 도구가 더 많은가요?", "두 미술 도구의 수를 비교해 보세요."),
    ("세 자리 수", "연못에 잉어 {n1}마리와 붕어 {n2}마리가 살고 있습니다.", "어느 물고기가 더 많은가요?", "두 물고기의 수를 비교해 보세요."),
    ("네 자리 수", "놀이공원에 토요일에는 {n1}명, 일요일에는 {n2}명이 방문했습니다.", "어느 날에 사람이 더 많았나요?", "토요일과 일요일의 방문객 수를 비교해 보세요."),
    ("네 자리 수", "마을 도서관에 {n1}권, 학교 도서관에 {n2}권의 책이 있습니다.", "어느 도서관에 책이 더 많나요?", "두 도서관의 책 수를 비교해 보세요."),
    ("네 자리 수", "양계장에 병아리 {n1}마리와 닭 {n2}마리가 있습니다.", "어느 동물이 더 적은가요?", "두 동물의 수를 비교해 보세요."),
    ("네 자리 수", "박물관에 지난주에는 {n1}명, 이번 주에는 {n2}명이 다녀갔습니다.", "언제 관람객이 더 많았나요?", "지난주와 이번 주의 관람객 수를 비교해 보세요."),
    ("네 자리 수", "공장에서 이번 달에 장난감 {n1}개, 지난달에 장난감 {n2}개를 만들었습니다.", "언제 장난감을 더 많이 만들었나요?", "이번 달과 지난달의 생산량을 비교해 보세요."),
    ("네 자리 수", "수목원에 소나무 {n1}그루와 단풍나무 {n2}그루가 심어져 있습니다.", "어느 나무가 더 많은가요?", "두 나무의 그루 수를 비교해 보세요."),
    ("네 자리 수", "체육관에 탁구공 {n1}개와 배드민턴 셔틀콕 {n2}개가 있습니다.", "어느 운동용품이 더 적은가요?", "두 운동용품의 수를 비교해 보세요."),
    ("네 자리 수", "서점에 이번 주에 새 책 {n1}권, 지난주에 새 책 {n2}권이 들어왔습니다.", "언제 새 책이 더 많이 들어왔나요?", "이번 주와 지난주의 책 수를 비교해 보세요."),
    ("네 자리 수", "축제에 첫째 날에는 {n1}명, 둘째 날에는 {n2}명이 참여했습니다.", "어느 날에 더 많이 참여했나요?", "첫째 날과 둘째 날의 참여자 수를 비교해 보세요."),
]

def _generate_curriculum_number_pair(grade: str, unit_cat: str, rel: str):
    """교육과정 단원과 목표 부등호(>, <, =)에 맞는 두 자연수 (n1, n2) 생성"""
    if grade == "1학년":
        if unit_cat == "9까지의 수":
            a = random.randint(1, 9)
            if rel == "=":
                return a, a
            b = random.choice([x for x in range(1, 10) if x != a])
            hi, lo = max(a, b), min(a, b)
            return (hi, lo) if rel == ">" else (lo, hi)
        elif unit_cat == "50까지의 수":
            a = random.randint(11, 50)
            if rel == "=":
                return a, a
            if random.random() < 0.5:
                tens = a // 10
                low_b = max(10, tens * 10)
                high_b = min(50, tens * 10 + 9)
                cands = [x for x in range(low_b, high_b + 1) if x != a]
                b = random.choice(cands) if cands else (a - 1 if a > 10 else a + 1)
            else:
                b = random.choice([x for x in range(10, 51) if x != a])
            hi, lo = max(a, b), min(a, b)
            return (hi, lo) if rel == ">" else (lo, hi)
        else:  # 100까지의 수
            a = random.randint(21, 99)
            if rel == "=":
                return a, a
            mode = random.choice(["same_tens", "swapped_digits", "general"])
            if mode == "swapped_digits" and (a // 10) != (a % 10) and (a % 10) >= 2:
                b = (a % 10) * 10 + (a // 10)
            elif mode == "same_tens":
                tens = a // 10
                cands = [x for x in range(tens * 10, tens * 10 + 10) if x != a]
                b = random.choice(cands)
            else:
                b = random.choice([x for x in range(20, 100) if x != a])
            hi, lo = max(a, b), min(a, b)
            return (hi, lo) if rel == ">" else (lo, hi)
    else:  # 2학년
        if unit_cat == "세 자리 수":
            a = random.randint(120, 989)
            if rel == "=":
                return a, a
            pattern = random.choice(["diff_hundreds", "same_hundreds", "same_tens", "zero_trap"])
            if pattern == "same_hundreds":
                hu = a // 100
                b = hu * 100 + random.randint(10, 99)
                if b == a:
                    b = hu * 100 + ((a % 100 + 15) % 90 + 10)
            elif pattern == "same_tens":
                prefix = a // 10
                ones_cands = [d for d in range(1, 10) if d != (a % 10)]
                b = prefix * 10 + random.choice(ones_cands)
            elif pattern == "zero_trap":
                hu = random.randint(2, 9)
                d = random.randint(1, 9)
                a, b = hu * 100 + d, hu * 100 + d * 10
            else:
                b = random.choice([x for x in range(110, 999) if (x // 100) != (a // 100)])
            hi, lo = max(a, b), min(a, b)
            return (hi, lo) if rel == ">" else (lo, hi)
        else:  # 네 자리 수
            a = random.randint(1200, 9800)
            if rel == "=":
                return a, a
            pattern = random.choice(["diff_digits", "diff_thousands", "same_thousands", "same_hundreds", "zero_trap"])
            if pattern == "diff_digits":
                a = random.randint(750, 990)
                b = random.randint(1050, 2400)
            elif pattern == "same_thousands":
                th = a // 1000
                b = th * 1000 + random.randint(100, 950)
                if b == a:
                    b += 100
            elif pattern == "same_hundreds":
                prefix = a // 100
                b = prefix * 100 + random.randint(10, 90)
                if b == a:
                    b += 10
            elif pattern == "zero_trap":
                th = random.randint(2, 8)
                d = random.randint(1, 9)
                a, b = th * 1000 + d * 10, th * 1000 + d * 100
            else:
                b = random.choice([x for x in range(1100, 9900) if (x // 1000) != (a // 1000)])
            hi, lo = max(a, b), min(a, b)
            return (hi, lo) if rel == ">" else (lo, hi)

def generate_compare_word_problem(grade: str, exclude_text=None):
    templates = COMPARE_TEMPLATES_G1 if grade == "1학년" else COMPARE_TEMPLATES_G2
    rel = random.choice([">", "<", "="])
    while True:
        unit_cat, setup_tmpl, diff_q, eq_q = random.choice(templates)
        n1, n2 = _generate_curriculum_number_pair(grade, unit_cat, rel)
        q_part = eq_q if n1 == n2 else diff_q
        text = f"{setup_tmpl.format(n1=n1, n2=n2)} {q_part}"
        if text != exclude_text:
            return {
                "unit": f"{grade} 수학 · {unit_cat}",
                "text": text,
                "n1": n1,
                "n2": n2,
            }

def get_place_compare_hint(n1: int, n2: int) -> str:
    """두 수의 자릿수별 비교 원리 설명 생성"""
    if len(str(n1)) != len(str(n2)):
        return f"**{n1}**은(는) {len(str(n1))}자리 수이고, **{n2}**은(는) {len(str(n2))}자리 수예요. 자릿수가 많은 쪽이 더 큽니다!"
    if n1 == n2:
        return f"**{n1}**과(와) **{n2}**은(는) 모든 자리의 숫자가 같으므로 크기가 **같아요(=)**!"
    
    place_names = ["일의 자리", "십의 자리", "백의 자리", "천의 자리"]
    s1, s2 = str(n1), str(n2)
    length = len(s1)
    for idx in range(length):
        if s1[idx] != s2[idx]:
            p_name = place_names[length - 1 - idx]
            bigger = n1 if int(s1[idx]) > int(s2[idx]) else n2
            return f"가장 높은 자리부터 차례대로 비교하면 **{p_name}** 숫자(`{s1[idx]}`와 `{s2[idx]}`)가 달라요! 따라서 **{bigger}**이(가) 더 큽니다."
    return ""

WORD_PROBLEMS_G1 = [
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "사과가 3개, 배가 2개 있습니다. 모두 몇 개일까요?", "n1": 3, "op": "+", "n2": 2, "ans": 5, "e1": "🍎", "e2": "🍐"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "딸기가 4개, 바나나가 5개 있습니다. 과일은 모두 몇 개일까요?", "n1": 4, "op": "+", "n2": 5, "ans": 9, "e1": "🍓", "e2": "🍌"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "강아지 2마리와 고양이 4마리가 놀고 있습니다. 동물은 모두 몇 마리일까요?", "n1": 2, "op": "+", "n2": 4, "ans": 6, "e1": "🐶", "e2": "🐱"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "빨간 풍선 5개와 파란 풍선 3개가 있습니다. 풍선은 모두 몇 개일까요?", "n1": 5, "op": "+", "n2": 3, "ans": 8, "e1": "🎈", "e2": "🔵"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "연필이 6자루, 공책이 2권 있습니다. 학용품은 모두 몇 개일까요?", "n1": 6, "op": "+", "n2": 2, "ans": 8, "e1": "✏️", "e2": "📒"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "병아리 4마리가 있었는데 3마리가 더 왔습니다. 병아리는 모두 몇 마리일까요?", "n1": 4, "op": "+", "n2": 3, "ans": 7, "e1": "🐤", "e2": "🐤"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "사탕이 6개 있었습니다. 그중에서 2개를 먹었습니다. 남은 사탕은 몇 개일까요?", "n1": 6, "op": "-", "n2": 2, "ans": 4, "e1": "🍬", "e2": "🍬"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "주차장에 자동차가 7대 있었습니다. 3대가 떠났다면 남은 자동차는 몇 대일까요?", "n1": 7, "op": "-", "n2": 3, "ans": 4, "e1": "🚗", "e2": "🚗"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "쿠키가 8개 있었습니다. 동생에게 5개를 주었습니다. 남은 쿠키는 몇 개일까요?", "n1": 8, "op": "-", "n2": 5, "ans": 3, "e1": "🍪", "e2": "🍪"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "토끼가 당근 9개를 가지고 있었습니다. 4개를 먹었다면 남은 당근은 몇 개일까요?", "n1": 9, "op": "-", "n2": 4, "ans": 5, "e1": "🥕", "e2": "🥕"},
    {"unit": "1학년 수학 · 덧셈과 뺄셈", "text": "초콜릿이 7개, 사탕이 4개 있습니다. 초콜릿이 사탕보다 몇 개 더 많을까요?", "n1": 7, "op": "-", "n2": 4, "ans": 3, "e1": "🍫", "e2": "🍬"},
]

WORD_PROBLEMS_G2 = [
    {"unit": "2학년 수학 · 곱셈구구 (2단)", "text": "접시 4개에 사과가 2개씩 담겨 있습니다. 사과는 모두 몇 개일까요?", "n1": 2, "op": "×", "n2": 4, "ans": 8, "e1": "🍎", "e2": "🍎"},
    {"unit": "2학년 수학 · 곱셈구구 (3단)", "text": "바구니 3개에 딸기가 3개씩 들어 있습니다. 딸기는 모두 몇 개일까요?", "n1": 3, "op": "×", "n2": 3, "ans": 9, "e1": "🍓", "e2": "🍓"},
    {"unit": "2학년 수학 · 곱셈구구 (3단)", "text": "세발자전거 4대의 바퀴는 모두 몇 개일까요? (자전거 1대에 바퀴 3개)", "n1": 3, "op": "×", "n2": 4, "ans": 12, "e1": "🛞", "e2": "🛞"},
    {"unit": "2학년 수학 · 곱셈구구 (4단)", "text": "자동차 3대의 바퀴는 모두 몇 개일까요? (자동차 1대에 바퀴 4개)", "n1": 4, "op": "×", "n2": 3, "ans": 12, "e1": "🚗", "e2": "🚗"},
    {"unit": "2학년 수학 · 곱셈구구 (5단)", "text": "한 줄에 병아리가 5마리씩 4줄 서 있습니다. 병아리는 모두 몇 마리일까요?", "n1": 5, "op": "×", "n2": 4, "ans": 20, "e1": "🐤", "e2": "🐤"},
    {"unit": "2학년 수학 · 곱셈구구 (6단)", "text": "상자 3개에 쿠키가 6개씩 들어 있습니다. 쿠키는 모두 몇 개일까요?", "n1": 6, "op": "×", "n2": 3, "ans": 18, "e1": "🍪", "e2": "🍪"},
    {"unit": "2학년 수학 · 곱셈구구 (7단)", "text": "일주일은 7일입니다. 3주일은 모두 며칠일까요?", "n1": 7, "op": "×", "n2": 3, "ans": 21, "e1": "📅", "e2": "📅"},
    {"unit": "2학년 수학 · 곱셈구구 (8단)", "text": "문어 2마리의 다리는 모두 몇 개일까요? (문어 1마리에 다리 8개)", "n1": 8, "op": "×", "n2": 2, "ans": 16, "e1": "🐙", "e2": "🐙"},
    {"unit": "2학년 수학 · 곱셈구구 (9단)", "text": "한 봉지에 사탕이 9개씩 2봉지 있습니다. 사탕은 모두 몇 개일까요?", "n1": 9, "op": "×", "n2": 2, "ans": 18, "e1": "🍬", "e2": "🍬"},
    {"unit": "2학년 수학 · 덧셈과 뺄셈", "text": "구슬이 8개 있었는데 친구에게 5개를 더 받았습니다. 구슬은 모두 몇 개일까요?", "n1": 8, "op": "+", "n2": 5, "ans": 13, "e1": "🔵", "e2": "🔵"},
    {"unit": "2학년 수학 · 덧셈과 뺄셈", "text": "연필이 9자루 있었습니다. 그중에서 4자루를 동생에게 주었습니다. 남은 연필은 몇 자루일까요?", "n1": 9, "op": "-", "n2": 4, "ans": 5, "e1": "✏️", "e2": "✏️"},
]

def generate_word_problem(grade: str, exclude_text=None):
    pool = WORD_PROBLEMS_G1 if grade == "1학년" else WORD_PROBLEMS_G2
    while True:
        prob = random.choice(pool)
        if prob["text"] != exclude_text:
            return prob

SINO_DIGITS = ["", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구"]
NATIVE_ONES = ["", "하나", "둘", "셋", "넷", "다섯", "여섯", "일곱", "여덟", "아홉"]
NATIVE_TENS = ["", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔"]

def generate_read_number(grade: str, exclude_num=None):
    """1학년: 1~99 (두 자릿수 중심) / 2학년: 100~9999 (세 자리·네 자리 수)"""
    while True:
        if grade == "1학년":
            if random.random() < 0.85:
                tens = random.randint(1, 9)
                ones = random.randint(1, 9)
                num = tens * 10 + ones
            else:
                num = random.choice([10, 20, 30, 40, 50, 60, 70, 80, 90, 5, 7, 8, 9])
        else:
            if random.random() < 0.5:
                num = random.randint(101, 999)
            else:
                if random.random() < 0.45:
                    th = random.randint(1, 9)
                    hu = random.choice([0, random.randint(1, 9)])
                    te = 0 if hu != 0 else random.randint(1, 9)
                    on = random.randint(0, 9)
                    num = th * 1000 + hu * 100 + te * 10 + on
                else:
                    num = random.randint(1001, 9999)
        if num != exclude_num:
            return num

def get_place_readings(num: int):
    """숫자를 천·백·십·일의 자리별로 분해하여 한자어·고유어 읽기 반환"""
    thousands = num // 1000
    hundreds = (num % 1000) // 100
    tens = (num % 100) // 10
    ones = num % 10

    places = []
    if thousands > 0:
        sino_th = "천" if thousands == 1 else f"{SINO_DIGITS[thousands]}천"
        places.append({"label": "천의 자리", "digit": thousands, "val": thousands * 1000, "sino": sino_th, "native": None})
    if hundreds > 0:
        sino_hu = "백" if hundreds == 1 else f"{SINO_DIGITS[hundreds]}백"
        places.append({"label": "백의 자리", "digit": hundreds, "val": hundreds * 100, "sino": sino_hu, "native": None})
    if tens > 0:
        sino_te = "십" if tens == 1 else f"{SINO_DIGITS[tens]}십"
        nat_te = NATIVE_TENS[tens] if num < 100 else None
        places.append({"label": "십의 자리", "digit": tens, "val": tens * 10, "sino": sino_te, "native": nat_te})
    if ones > 0:
        sino_on = SINO_DIGITS[ones]
        nat_on = NATIVE_ONES[ones] if num < 100 else None
        places.append({"label": "일의 자리", "digit": ones, "val": ones, "sino": sino_on, "native": nat_on})
    return places

def format_full_readings(num: int):
    places = get_place_readings(num)
    sino_full = "".join(p["sino"] for p in places)
    if num < 100:
        native_full = "".join(p["native"] for p in places if p["native"])
        return sino_full, native_full
    return sino_full, None

def parse_sino_places(text: str):
    clean = text.replace(" ", "").strip()
    pattern = r"^([일이삼사오육칠팔구]?천)?([일이삼사오육칠팔구]?백)?([일이삼사오육칠팔구]?십)?([일이삼사오육칠팔구])?$"
    m = re.match(pattern, clean)
    if not m or clean == "":
        return None
    return {
        "천의 자리": m.group(1) or "",
        "백의 자리": m.group(2) or "",
        "십의 자리": m.group(3) or "",
        "일의 자리": m.group(4) or "",
    }

def parse_native_places(text: str):
    clean = text.replace(" ", "").strip()
    tens_pat = "(" + "|".join(NATIVE_TENS[1:]) + ")?"
    ones_pat = "(" + "|".join(NATIVE_ONES[1:]) + ")?"
    m = re.match(f"^{tens_pat}{ones_pat}$", clean)
    if not m or clean == "":
        return None
    return {
        "십의 자리": m.group(1) or "",
        "일의 자리": m.group(2) or "",
    }

def diagnose_reading_attempt(num: int, user_text: str, mode_type: str):
    clean = user_text.replace(" ", "").strip()
    sino_target, native_target = format_full_readings(num)
    target_str = sino_target if mode_type == "sino" else native_target

    if clean == target_str:
        return True, [], ""

    places = get_place_readings(num)
    expected_map = {p["label"]: (p["sino"] if mode_type == "sino" else (p["native"] or "")) for p in places}

    parsed = parse_sino_places(clean) if mode_type == "sino" else parse_native_places(clean)
    relevant_labels = [p["label"] for p in places]
    if mode_type == "sino":
        all_labels = ["천의 자리", "백의 자리", "십의 자리", "일의 자리"]
        check_labels = [lbl for lbl in all_labels if expected_map.get(lbl, "") != "" or (parsed and parsed.get(lbl, "") != "")]
    else:
        all_labels = ["십의 자리", "일의 자리"]
        check_labels = [lbl for lbl in all_labels if expected_map.get(lbl, "") != "" or (parsed and parsed.get(lbl, "") != "")]

    if not check_labels:
        check_labels = relevant_labels

    if parsed is None:
        html_parts = []
        for p in places:
            exp_val = p["sino"] if mode_type == "sino" else p["native"]
            html_parts.append(f"<span style='color: #DC2626; font-weight: 800;'>{p['label']}({p['digit']} → {exp_val})</span>")
        return False, relevant_labels, " + ".join(html_parts)

    wrong_places = []
    html_parts = []
    for lbl in check_labels:
        exp_chunk = expected_map.get(lbl, "")
        got_chunk = parsed.get(lbl, "")
        digit_val = next((p["digit"] for p in places if p["label"] == lbl), 0)
        if exp_chunk == got_chunk:
            html_parts.append(f"<span style='color: #16A34A; font-weight: 700;'>✔ {lbl}({digit_val} → {exp_chunk})</span>")
        else:
            wrong_places.append(lbl)
            if exp_chunk == "":
                html_parts.append(f"<span style='color: #DC2626; font-weight: 800;'>✘ {lbl}(0은 읽지 않음)</span>")
            else:
                html_parts.append(f"<span style='color: #DC2626; font-weight: 800;'>✘ {lbl}({digit_val} → {exp_chunk})</span>")

    return False, wrong_places, " &nbsp;|&nbsp; ".join(html_parts)

# ==========================================
# 5. 실제 학습 이력 기록(Logging) 및 학생 등록 관리
# ==========================================
def get_registered_student_name(grade: str, class_name: str, number: int):
    """학년·반·번호로 이미 등록된 학생 이름이 있으면 반환, 없으면 None 반환"""
    key = (grade, class_name, int(number))
    if "registered_students" not in st.session_state:
        st.session_state.registered_students = {}
    if key in st.session_state.registered_students:
        return st.session_state.registered_students[key]
    
    for entry in st.session_state.get("learning_logs", []):
        if (
            entry.get("학년") == grade
            and entry.get("반") == class_name
            and int(entry.get("번호", -1)) == int(number)
            and entry.get("이름") not in (None, "", "미입력")
        ):
            st.session_state.registered_students[key] = entry["이름"]
            return entry["이름"]
    return None

def log_attempt(subject, activity, question, student_answer, is_correct, error_type, hint_used=False, tts_used=False):
    s_info = st.session_state.student_info or {"grade": "미입력", "class": "미입력", "number": 0, "name": "미입력"}
    student_label = f"{s_info['grade']} {s_info['class']} {s_info['number']}번 {s_info['name']}"
    
    support_tags = []
    if hint_used:
        support_tags.append("의미단위/시각힌트")
    if tts_used:
        support_tags.append("음성지원")
    support_str = ", ".join(support_tags) if support_tags else "미사용"
    
    st.session_state.learning_logs.insert(0, {
        "시간(KST)": get_kst_now().strftime("%Y-%m-%d %H:%M:%S"),
        "학년": s_info["grade"],
        "반": s_info["class"],
        "번호": s_info["number"],
        "이름": s_info["name"],
        "학생 식별": student_label,
        "영역": subject,
        "활동": activity,
        "문제": question,
        "학생 응답": student_answer,
        "결과": "정답" if is_correct else "오답",
        "오류 유형": "없음" if is_correct else error_type,
        "힌트 사용": support_str
    })

# ==========================================
# 세션 상태(Session State) 초기화
# ==========================================
if "student_info" not in st.session_state:
    st.session_state.student_info = None

if "registered_students" not in st.session_state:
    st.session_state.registered_students = {}

if "learning_logs" not in st.session_state:
    st.session_state.learning_logs = []

if "active_tts" not in st.session_state:
    st.session_state.active_tts = {}

# [국어 1] 비슷한 글자 찾기 상태
if "k1_streak" not in st.session_state:
    st.session_state.k1_streak = 0
if "k1_target" not in st.session_state:
    st.session_state.k1_target = generate_word()
if "k1_solved" not in st.session_state:
    st.session_state.k1_solved = False
if "k1_q_count" not in st.session_state:
    st.session_state.k1_q_count = 0
if "k1_last_spoken" not in st.session_state:
    st.session_state.k1_last_spoken = ""
if "k1_tts_used" not in st.session_state:
    st.session_state.k1_tts_used = False
if "k1_feedback" not in st.session_state:
    st.session_state.k1_feedback = None

# [국어 2] 띄어 읽기 연습 상태
if "k2_stage" not in st.session_state:
    st.session_state.k2_stage = 1
if "k2_target" not in st.session_state:
    st.session_state.k2_target = generate_sentence(1)
if "k2_solved" not in st.session_state:
    st.session_state.k2_solved = False
if "k2_q_count" not in st.session_state:
    st.session_state.k2_q_count = 0
if "k2_last_spoken" not in st.session_state:
    st.session_state.k2_last_spoken = ""
if "show_slash_hint" not in st.session_state:
    st.session_state.show_slash_hint = False
if "k2_tts_used" not in st.session_state:
    st.session_state.k2_tts_used = False

# [국어 3] 긴 글 읽기 연습 상태
if "k3_stage" not in st.session_state:
    st.session_state.k3_stage = 1
if "k3_target" not in st.session_state:
    st.session_state.k3_target = generate_paragraph(1)
if "k3_solved" not in st.session_state:
    st.session_state.k3_solved = False
if "k3_q_count" not in st.session_state:
    st.session_state.k3_q_count = 0
if "k3_last_spoken" not in st.session_state:
    st.session_state.k3_last_spoken = ""
if "k3_last_acc" not in st.session_state:
    st.session_state.k3_last_acc = 0.0
if "k3_show_guide" not in st.session_state:
    st.session_state.k3_show_guide = False
if "k3_tts_used" not in st.session_state:
    st.session_state.k3_tts_used = False

# [수학 공통] 선택 학년 상태
if "math_grade" not in st.session_state:
    st.session_state.math_grade = "1학년"

# [수학 1] 문장제 수 크기 비교 상태
if "m1_prob" not in st.session_state:
    st.session_state.m1_prob = generate_compare_word_problem("1학년")
if "m1_show_hint" not in st.session_state:
    st.session_state.m1_show_hint = False
if "m1_solved" not in st.session_state:
    st.session_state.m1_solved = False
if "m1_q_count" not in st.session_state:
    st.session_state.m1_q_count = 0

# [수학 2] 차근차근 식 세우기 상태
if "m2_prob" not in st.session_state:
    st.session_state.m2_prob = WORD_PROBLEMS_G1[0]
if "m2_show_hint" not in st.session_state:
    st.session_state.m2_show_hint = False
if "m2_solved" not in st.session_state:
    st.session_state.m2_solved = False
if "m2_q_count" not in st.session_state:
    st.session_state.m2_q_count = 0

# [수학 3] 숫자 읽기 상태
if "m3_num" not in st.session_state:
    st.session_state.m3_num = 95
if "m3_show_hint" not in st.session_state:
    st.session_state.m3_show_hint = False
if "m3_tts_used" not in st.session_state:
    st.session_state.m3_tts_used = False
if "m3_solved" not in st.session_state:
    st.session_state.m3_solved = False
if "m3_q_count" not in st.session_state:
    st.session_state.m3_q_count = 0

def reset_math_for_grade(grade: str):
    st.session_state.math_grade = grade
    
    st.session_state.m1_prob = generate_compare_word_problem(grade)
    st.session_state.m1_show_hint = False
    st.session_state.m1_solved = False
    st.session_state.m1_q_count += 1
    
    st.session_state.m2_prob = generate_word_problem(grade)
    st.session_state.m2_show_hint = False
    st.session_state.m2_solved = False
    st.session_state.m2_q_count += 1
    
    st.session_state.m3_num = 95 if grade == "1학년" else generate_read_number("2학년")
    st.session_state.m3_show_hint = False
    st.session_state.m3_tts_used = False
    st.session_state.m3_solved = False
    st.session_state.m3_q_count += 1

def reset_student_progress():
    st.session_state.active_tts = {}
    
    st.session_state.k1_streak = 0
    st.session_state.k1_target = generate_word()
    st.session_state.k1_solved = False
    st.session_state.k1_last_spoken = ""
    st.session_state.k1_tts_used = False
    st.session_state.k1_feedback = None
    st.session_state.k1_q_count += 1
    
    st.session_state.k2_stage = 1
    st.session_state.k2_target = generate_sentence(1)
    st.session_state.k2_solved = False
    st.session_state.k2_last_spoken = ""
    st.session_state.show_slash_hint = False
    st.session_state.k2_tts_used = False
    st.session_state.k2_q_count += 1
    
    st.session_state.k3_stage = 1
    st.session_state.k3_target = generate_paragraph(1)
    st.session_state.k3_solved = False
    st.session_state.k3_last_spoken = ""
    st.session_state.k3_last_acc = 0.0
    st.session_state.k3_show_guide = False
    st.session_state.k3_tts_used = False
    st.session_state.k3_q_count += 1
    
    default_g = st.session_state.student_info["grade"] if st.session_state.student_info else "1학년"
    reset_math_for_grade(default_g)

# --- 왼쪽 사이드바 (메뉴 선택) ---
st.sidebar.title("메뉴 선택")
mode = st.sidebar.radio("어디로 들어갈까요?", ["학생용", "교사용"])

# ==========================================
# 1. 학생용 화면
# ==========================================
if mode == "학생용":
    # ------------------------------------------
    # [STEP 0] 학생 정보(학년, 반, 번호, 이름) 입력창
    # ------------------------------------------
    if st.session_state.student_info is None:
        st.title("🎒 즐거운 배움터 입장하기")
        st.write("공부를 시작하기 전에 **학년, 반, 번호, 이름**을 입력해 주세요! *(학년·반·번호당 한 명의 학생만 등록할 수 있어요)*")
        
        with st.form("student_login_form"):
            col1, col2, col3, col4 = st.columns([1.2, 1.2, 1.2, 2])
            with col1:
                grade_in = st.selectbox("학년", ["1학년", "2학년"])
            with col2:
                class_in = st.selectbox("반", [f"{i}반" for i in range(1, 11)])
            with col3:
                number_in = st.number_input("번호", min_value=1, max_value=40, value=1, step=1)
            with col4:
                name_in = st.text_input("이름", placeholder="예: 김민준")
            
            submitted = st.form_submit_button("🚀 학습 시작하기", type="primary", use_container_width=True)
            
            if submitted:
                clean_name = name_in.strip()
                if clean_name == "":
                    st.warning("⚠️ 이름을 입력해 주세요!")
                else:
                    existing_name = get_registered_student_name(grade_in, class_in, int(number_in))
                    if existing_name is not None and existing_name != clean_name:
                        st.error(
                            f"🚫 **{grade_in} {class_in} {int(number_in)}번**은 이미 **{existing_name}** 학생으로 등록되어 있습니다! "
                            f"학년·반·번호당 학생은 한 명만 등록할 수 있어요."
                        )
                    else:
                        st.session_state.registered_students[(grade_in, class_in, int(number_in))] = clean_name
                        st.session_state.student_info = {
                            "grade": grade_in,
                            "class": class_in,
                            "number": int(number_in),
                            "name": clean_name
                        }
                        reset_student_progress()
                        st.rerun()
    
    # ------------------------------------------
    # [STEP 1] 학생 정보 입력 완료 후 학습 화면
    # ------------------------------------------
    else:
        s_info = st.session_state.student_info
        
        top_col1, top_col2 = st.columns([4, 1.2])
        with top_col1:
            st.title("🎒 즐거운 배움터")
            st.markdown(f"👋 **{s_info['grade']} {s_info['class']} {s_info['number']}번 {s_info['name']}** 학생, 오늘도 힘차게 공부해 보자!")
        with top_col2:
            st.write("")
            if st.button("🔄 학생 변경", use_container_width=True):
                st.session_state.student_info = None
                st.rerun()
        
        tab_korean, tab_math = st.tabs(["📖 국어", "🧮 수학"])
        
        # ==========================================
        # --- 국어 학습 탭 ---
        # ==========================================
        with tab_korean:
            korean_choice = st.radio(
                "어떤 연습을 할까요?",
                ["1. 비슷한 글자 찾기", "2. 띄어 읽기 연습", "3. 긴 글 읽기 연습"],
                horizontal=True
            )
            st.divider()
            
            # ------------------------------------------
            # [국어 1] 비슷한 글자 찾기 (교과서·실생활 한 글자 낱말 통합 연습)
            # ------------------------------------------
            if korean_choice == "1. 비슷한 글자 찾기":
                st.subheader("1. 비슷한 글자 찾기")
                
                col_stat1, col_stat2 = st.columns([3, 1])
                with col_stat1:
                    st.write("교과서와 일상생활에서 자주 쓰는 한 글자 낱말을 소리를 듣고 비슷하게 들리는 글자와 구별해 또박또박 발음해 보자!")
                with col_stat2:
                    st.metric(label="연속 정답 기록", value=f"{st.session_state.k1_streak}개 연속")
                
                target_word = st.session_state.k1_target
                t_cho, t_jung, t_jong = decompose_syllable(target_word)
                k1_slot = f"k1_{st.session_state.k1_q_count}"
                
                st.markdown(
                    f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 14px; margin: 10px 0;'>"
                    f"<h1 style='text-align: center; font-size: 110px; margin: 0; color: #0F172A;'>{target_word}</h1>"
                    f"</div>",
                    unsafe_allow_html=True
                )
                
                if st.button("🔊 글자 소리 들어보기", key=f"k1_tts_btn_{st.session_state.k1_q_count}", use_container_width=True):
                    st.session_state.k1_tts_used = True
                    prepare_tts_audio(k1_slot, target_word, speed=0.8, label="글자 소리")
                
                render_tts_player(k1_slot)
                
                st.write("")
                
                if st.session_state.k1_solved:
                    if st.session_state.k1_last_spoken:
                        st.info(f"🎤 학생이 낸 소리: **{st.session_state.k1_last_spoken}**")
                    
                    st.success("🎉 참 잘했어요! 한 글자 낱말을 정확하게 발음했네요!")
                    
                    if st.button("➡️ 다음 글자 연습하기", type="primary", use_container_width=True):
                        st.session_state.k1_target = generate_word(exclude_word=target_word)
                        st.session_state.k1_solved = False
                        st.session_state.k1_last_spoken = ""
                        st.session_state.k1_tts_used = False
                        st.session_state.k1_feedback = None
                        st.session_state.k1_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 소리를 먼저 들어본 뒤, 녹음 버튼을 누르고 **1초 후 빨간 불이 켜지면** 또박또박 읽어보세요!")
                    
                    audio_bytes = render_waveform_mic(key=f"k_mic_1_{st.session_state.k1_q_count}")
                    
                    if audio_bytes:
                        with st.spinner("AI 선생님이 목소리를 듣고 있어요... 🤖"):
                            audio_file = io.BytesIO(audio_bytes)
                            audio_file.name = "record.wav"
                            
                            try:
                                # 단일 음절 발음 인식 정확도를 높이기 위한 한 글자 낱말 예시 프롬프트
                                stt_prompt = "개, 게, 귀, 나, 너, 뒤, 무, 배, 벼, 비, 새, 소, 시, 자, 쥐, 차, 코, 키, 파, 해, 혀, 강, 곰, 공, 국, 글, 김, 길, 꿈, 꽃, 눈, 달, 닭, 돌, 땅, 떡, 말, 몸, 물, 문, 발, 밤, 밥, 방, 뱀, 별, 병, 봄, 북, 불, 빵, 산, 상, 섬, 손, 숲, 실, 약, 양, 옷, 왕, 입, 집, 창, 책, 춤, 컵, 콩, 탑, 팔, 풀, 흙, 힘."
                                
                                transcript = client.audio.transcriptions.create(
                                    model="whisper-1", 
                                    file=audio_file,
                                    language="ko",
                                    prompt=stt_prompt
                                )
                                
                                spoken_text = transcript.text.strip()
                                hangul_chars = [ch for ch in spoken_text if '가' <= ch <= '힣']
                                
                                if len(hangul_chars) > 0:
                                    counts = Counter(hangul_chars)
                                    max_count = counts.most_common(1)[0][1]
                                    
                                    if counts[target_word] == max_count:
                                        log_attempt("국어", "비슷한 글자 찾기", target_word, spoken_text, True, "없음", tts_used=st.session_state.k1_tts_used)
                                        st.session_state.k1_solved = True
                                        st.session_state.k1_last_spoken = spoken_text
                                        st.session_state.k1_streak += 1
                                        st.session_state.k1_feedback = None
                                        st.rerun()
                                    else:
                                        st.session_state.k1_streak = 0
                                        spoken_char = counts.most_common(1)[0][0]
                                        spoken_cho, spoken_jung, spoken_jong = decompose_syllable(spoken_char)
                                        
                                        cho_ok = (spoken_cho == t_cho)
                                        jung_ok = (spoken_jung == t_jung)
                                        jong_ok = (spoken_jong == t_jong)
                                        
                                        wrong_parts = []
                                        if not cho_ok:
                                            wrong_parts.append("자음(첫소리)")
                                        if not jung_ok:
                                            wrong_parts.append("모음(가운뎃소리)")
                                        if not jong_ok:
                                            wrong_parts.append("받침(끝소리)")
                                        
                                        wrong_desc = ", ".join(wrong_parts) if wrong_parts else "발음"
                                        log_attempt("국어", "비슷한 글자 찾기", target_word, spoken_char, False, f"{wrong_desc} 오류", tts_used=st.session_state.k1_tts_used)
                                        
                                        st.session_state.k1_feedback = {
                                            "type": "mismatch",
                                            "audio_bytes": audio_bytes,
                                            "spoken_text": spoken_text,
                                            "spoken_char": spoken_char,
                                            "wrong_desc": wrong_desc,
                                            "t_cho": t_cho,
                                            "t_jung": t_jung,
                                            "t_jong": t_jong,
                                            "cho_ok": cho_ok,
                                            "jung_ok": jung_ok,
                                            "jong_ok": jong_ok,
                                        }
                                        st.rerun()
                                else:
                                    st.session_state.k1_feedback = {
                                        "type": "error_msg",
                                        "audio_bytes": audio_bytes,
                                        "message": "💡 무슨 말인지 잘 못 들었어요. 빨간 불이 켜진 뒤 마이크 가까이에서 다시 크고 또박또박 말해볼까요?"
                                    }
                                    st.rerun()
                                    
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.session_state.k1_feedback = {
                                        "type": "warning_msg",
                                        "message": "⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 연결과 권한을 확인해 주세요!"
                                    }
                                else:
                                    st.session_state.k1_feedback = {
                                        "type": "error_msg",
                                        "message": f"❌ 시스템 오류가 발생했습니다: {e}"
                                    }
                                st.rerun()

                    # 저장된 AI 선생님 피드백이 있으면 렌더링 (소리 듣기 버튼 클릭 시에도 유지)
                    if st.session_state.k1_feedback:
                        render_k1_feedback(st.session_state.k1_feedback)
                    
                    st.write("")
                    if st.button("🔄 다른 글자로 바꾸기", key="skip_word_btn"):
                        st.session_state.k1_target = generate_word(exclude_word=target_word)
                        st.session_state.k1_tts_used = False
                        st.session_state.k1_feedback = None
                        st.session_state.k1_q_count += 1
                        st.rerun()

            # ------------------------------------------
            # [국어 2] 띄어 읽기 연습 (의미단위 내 1초 이상 공백 감지 포함)
            # ------------------------------------------
            elif korean_choice == "2. 띄어 읽기 연습":
                st.subheader("2. 띄어 읽기 연습")
                
                eojeol_options = ["1단계: 2어절 문장 (예: 나비가 날아간다)", "2단계: 3어절 문장 (예: 아버지가 방에 들어가신다)"]
                selected_eojeol_label = st.radio(
                    "연습할 문장 길이를 선택하세요:",
                    eojeol_options,
                    index=st.session_state.k2_stage - 1,
                    horizontal=True
                )
                selected_eojeol_stage = 1 if selected_eojeol_label == eojeol_options[0] else 2
                
                if selected_eojeol_stage != st.session_state.k2_stage:
                    st.session_state.k2_stage = selected_eojeol_stage
                    st.session_state.k2_target = generate_sentence(selected_eojeol_stage)
                    st.session_state.k2_solved = False
                    st.session_state.k2_last_spoken = ""
                    st.session_state.show_slash_hint = False
                    st.session_state.k2_tts_used = False
                    st.session_state.k2_q_count += 1
                    st.rerun()
                
                st.write("같은 의미단위(`/`) 안의 글자들은 붙여 읽고, 의미단위(`/`)가 표시된 곳에서만 숨을 살짝 고르며 읽어보자!")
                
                target_sentence = st.session_state.k2_target
                slashed_sentence = format_slash_hint(target_sentence)
                k2_slot = f"k2_{st.session_state.k2_q_count}"
                
                if st.session_state.show_slash_hint:
                    st.markdown(
                        f"<div style='background-color: #FFF9EB; border: 2px solid #F59E0B; border-radius: 16px; padding: 24px; margin: 12px 0; text-align: center;'>"
                        f"<div style='font-size: 14px; font-weight: 700; color: #B45309; margin-bottom: 6px;'>✂️ 의미단위(/) 끊어 읽기 표시</div>"
                        f"<h2 style='margin: 0; font-size: 36px; color: #D97706;'>{slashed_sentence}</h2>"
                        f"</div>",
                        unsafe_allow_html=True
                    )
                else:
                    st.markdown(
                        f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 24px; margin: 12px 0; text-align: center;'>"
                        f"<h2 style='margin: 0; font-size: 36px; color: #0F172A;'>{target_sentence}</h2>"
                        f"</div>",
                        unsafe_allow_html=True
                    )
                
                sup_c1, sup_c2 = st.columns(2)
                with sup_c1:
                    if st.button("🔊 의미단위로 끊어 소리 듣기", key=f"k2_tts_btn_{st.session_state.k2_q_count}", use_container_width=True):
                        st.session_state.k2_tts_used = True
                        phrased_text = format_phrased_tts_text(target_sentence)
                        prepare_tts_audio(k2_slot, phrased_text, speed=0.8, label="의미단위 끊어 읽기")
                with sup_c2:
                    slash_btn_label = "📖 의미단위(/) 표시 숨기기" if st.session_state.show_slash_hint else "✂️ 의미단위(/) 끊어 읽기 표시 보기"
                    if st.button(slash_btn_label, key=f"k2_slash_toggle_{st.session_state.k2_q_count}", use_container_width=True):
                        st.session_state.show_slash_hint = not st.session_state.show_slash_hint
                        st.rerun()
                
                render_tts_player(k2_slot)
                
                st.write("")
                
                if st.session_state.k2_solved:
                    if st.session_state.k2_last_spoken:
                        st.info(f"🎤 학생이 낸 소리: **{st.session_state.k2_last_spoken}**")
                    st.success("🎉 참 잘했어요! 의미단위 안의 글자들은 붙여 읽고, 의미단위에 맞게 띄어 읽었네요!")
                    
                    if st.button("➡️ 다음 문장 연습하기", type="primary", use_container_width=True):
                        st.session_state.k2_target = generate_sentence(st.session_state.k2_stage, exclude_sentence=target_sentence)
                        st.session_state.k2_solved = False
                        st.session_state.k2_last_spoken = ""
                        st.session_state.show_slash_hint = False
                        st.session_state.k2_tts_used = False
                        st.session_state.k2_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 **의미단위(/) 표시**나 **끊어 소리 듣기**를 먼저 활용해 본 뒤, 녹음 버튼을 누르고 읽어보세요!")
                    
                    audio_bytes_2 = render_waveform_mic(key=f"k_mic_2_{st.session_state.k2_q_count}")
                    
                    if audio_bytes_2:
                        st.audio(audio_bytes_2, format="audio/wav")
                        
                        with st.spinner("AI 선생님이 띄어 읽기와 의미단위 간격을 분석하고 있어요... 🤖"):
                            audio_file_2 = io.BytesIO(audio_bytes_2)
                            audio_file_2.name = "record_2.wav"
                            
                            try:
                                transcript_2 = client.audio.transcriptions.create(
                                    model="whisper-1", 
                                    file=audio_file_2,
                                    language="ko",
                                    prompt="어린이가 끊어 읽는 곳에 따라 띄어쓰기를 구분하여 받아씁니다.",
                                    response_format="verbose_json",
                                    timestamp_granularities=["word"]
                                )
                                
                                spoken_text_2 = transcript_2.text.strip()
                                whisper_words_2 = getattr(transcript_2, "words", None) or []
                                clean_spoken_2 = re.sub(r"[.,!?]", "", spoken_text_2).strip()
                                clean_target_2 = re.sub(r"[.,!?]", "", target_sentence).strip()
                                
                                st.info(f"🎤 학생이 낸 소리: **{clean_spoken_2}**")
                                
                                spoken_words = clean_spoken_2.split()
                                target_words = clean_target_2.split()
                                intra_pauses_2 = detect_intra_unit_pauses([target_sentence], audio_bytes_2, whisper_words_2, min_pause_sec=1.0)
                                
                                if intra_pauses_2:
                                    broken_summary = ", ".join([v["broken_display"] for v in intra_pauses_2])
                                    log_attempt(
                                        "국어", "띄어 읽기 연습", target_sentence,
                                        f"{clean_spoken_2} ({broken_summary})", False, "의미단위 내 끊어 읽기(1초 이상 공백) 오류",
                                        hint_used=st.session_state.show_slash_hint, tts_used=st.session_state.k2_tts_used
                                    )
                                    st.session_state.show_slash_hint = True
                                    st.error(f"❌ 틀렸어요! 같은 의미단위 안의 글자를 1초 이상 띄어서 읽었어요. **{slashed_sentence}** 표시를 보며 다시 읽어볼까요?")
                                    render_intra_pause_feedback(intra_pauses_2)
                                elif spoken_words == target_words:
                                    log_attempt("국어", "띄어 읽기 연습", target_sentence, clean_spoken_2, True, "없음", hint_used=st.session_state.show_slash_hint, tts_used=st.session_state.k2_tts_used)
                                    st.session_state.k2_solved = True
                                    st.session_state.k2_last_spoken = clean_spoken_2
                                    st.rerun()
                                else:
                                    err_type = "띄어 읽기 오류"
                                    log_attempt("국어", "띄어 읽기 연습", target_sentence, clean_spoken_2, False, err_type, hint_used=st.session_state.show_slash_hint, tts_used=st.session_state.k2_tts_used)
                                    
                                    st.session_state.show_slash_hint = True
                                    if "아버지가" in clean_target_2 and "가방에" in clean_spoken_2:
                                        st.error("💡 아뿔싸! 아버지가 '가방'에 들어가셨네요. 의미단위(`/`) 표시가 있는 곳에서 끊어 다시 읽어볼까요?")
                                    elif "".join(spoken_words) == "".join(target_words):
                                        st.warning(f"💡 띄어 읽는 위치가 달라졌어요! **{slashed_sentence}** 처럼 빗금(`/`)이 있는 곳에서 숨을 고르며 다시 읽어볼까요?")
                                    else:
                                        st.warning(f"💡 글자가 빠졌거나 이어져서 다른 말처럼 들렸어요. **{slashed_sentence}** 표시를 보며 다시 읽어볼까요?")
                                    
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.warning("⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 상태를 확인해 주세요!")
                                else:
                                    st.error(f"❌ 시스템 오류가 발생했습니다: {e}")

                    st.write("")
                    if st.button("🔄 다른 문장으로 바꾸기", key="skip_sentence_btn"):
                        st.session_state.k2_target = generate_sentence(st.session_state.k2_stage, exclude_sentence=target_sentence)
                        st.session_state.show_slash_hint = False
                        st.session_state.k2_tts_used = False
                        st.session_state.k2_q_count += 1
                        st.rerun()

            # ------------------------------------------
            # [국어 3] 긴 글 읽기 연습 (1단계: 짧은 문단 / 2단계: 긴 문단 + 의미단위 내 1초 이상 공백 감지)
            # ------------------------------------------
            elif korean_choice == "3. 긴 글 읽기 연습":
                st.subheader("3. 긴 글 읽기 연습")
                
                para_options = [
                    "1단계: 짧은 문단",
                    "2단계: 긴 문단"
                ]
                selected_para_label = st.radio(
                    "연습할 글의 길이를 선택하세요:",
                    para_options,
                    index=st.session_state.k3_stage - 1,
                    horizontal=True
                )
                selected_para_stage = 1 if selected_para_label == para_options[0] else 2
                
                if selected_para_stage != st.session_state.k3_stage:
                    st.session_state.k3_stage = selected_para_stage
                    st.session_state.k3_target = generate_paragraph(selected_para_stage)
                    st.session_state.k3_solved = False
                    st.session_state.k3_last_spoken = ""
                    st.session_state.k3_last_acc = 0.0
                    st.session_state.k3_show_guide = False
                    st.session_state.k3_tts_used = False
                    st.session_state.k3_q_count += 1
                    st.rerun()
                
                para_item = st.session_state.k3_target
                sentences = para_item["sentences"]
                full_paragraph = " ".join(sentences)
                k3_slot = f"k3_{st.session_state.k3_q_count}"
                
                st.caption(f"📚 관련 단원: **{para_item['unit']}** ({len(sentences)}문장)")
                st.write("같은 의미단위(`/`) 안의 글자들은 붙여 읽고, 의미단위와 문장 끝(`.`, `!`)에서만 숨을 고르며 읽어보자!")
                
                if st.session_state.k3_show_guide:
                    guided_lines = "<br>".join([f"<b>{idx+1}.</b> {format_slash_hint(s)}" for idx, s in enumerate(sentences)])
                    st.markdown(
                        f"<div style='background-color: #FFF9EB; border: 2px solid #F59E0B; border-radius: 16px; padding: 24px; font-size: 24px; line-height: 1.9; color: #1E293B; margin: 12px 0;'>"
                        f"<div style='font-size: 14px; font-weight: 700; color: #B45309; margin-bottom: 8px;'>✂️ 문장별 의미단위(/) 끊어 읽기 표시</div>"
                        f"{guided_lines}</div>",
                        unsafe_allow_html=True
                    )
                else:
                    st.markdown(
                        f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 24px; font-size: 25px; line-height: 1.9; color: #0F172A; margin: 12px 0;'>&nbsp;&nbsp;{full_paragraph}</div>",
                        unsafe_allow_html=True
                    )
                
                btn_c1, btn_c2 = st.columns(2)
                with btn_c1:
                    if st.button("🔊 문단 전체 소리 들어보기", key=f"k3_tts_btn_{st.session_state.k3_q_count}", use_container_width=True):
                        st.session_state.k3_tts_used = True
                        prepare_tts_audio(k3_slot, full_paragraph, speed=0.82, label="문단 전체 읽기")
                with btn_c2:
                    guide_label = "📖 원래 문단 모양으로 보기" if st.session_state.k3_show_guide else "✂️ 의미단위(/) 끊어 읽기 표시 보기"
                    if st.button(guide_label, key=f"k3_guide_btn_{st.session_state.k3_q_count}", use_container_width=True):
                        st.session_state.k3_show_guide = not st.session_state.k3_show_guide
                        st.rerun()
                
                render_tts_player(k3_slot)
                
                st.write("")
                
                if st.session_state.k3_solved:
                    if st.session_state.k3_last_spoken:
                        st.info(f"🎤 학생이 읽은 내용: **{st.session_state.k3_last_spoken}**")
                    st.balloons()
                    st.success(f"🎉 와, 긴 글을 의미단위별로 끝까지 멋지게 읽었어요! (읽기 정확도: **{st.session_state.k3_last_acc}%**)")
                    
                    if st.button("➡️ 다음 글 읽기 연습하기", type="primary", use_container_width=True):
                        st.session_state.k3_target = generate_paragraph(st.session_state.k3_stage, exclude_text=full_paragraph)
                        st.session_state.k3_solved = False
                        st.session_state.k3_last_spoken = ""
                        st.session_state.k3_last_acc = 0.0
                        st.session_state.k3_show_guide = False
                        st.session_state.k3_tts_used = False
                        st.session_state.k3_q_count += 1
                        st.rerun()
                
                else:
                    st.info("👇 **문단 전체 소리 들어보기**와 **의미단위(/) 끊어 읽기 표시**를 활용하며 천천히 끝까지 읽어보세요!")
                    
                    audio_bytes_3 = render_waveform_mic(key=f"k_mic_3_{st.session_state.k3_q_count}")
                    
                    if audio_bytes_3:
                        st.audio(audio_bytes_3, format="audio/wav")
                        
                        with st.spinner("AI 선생님이 긴 글 읽기와 의미단위 간격을 분석하고 있어요... 🤖"):
                            audio_file_3 = io.BytesIO(audio_bytes_3)
                            audio_file_3.name = "record_3.wav"
                            
                            try:
                                transcript_3 = client.audio.transcriptions.create(
                                    model="whisper-1",
                                    file=audio_file_3,
                                    language="ko",
                                    prompt="초등학교 1, 2학년 어린이가 짧은 이야기를 소리 내어 읽는 음성입니다.",
                                    response_format="verbose_json",
                                    timestamp_granularities=["word"]
                                )
                                
                                spoken_text_3 = transcript_3.text.strip()
                                whisper_words_3 = getattr(transcript_3, "words", None) or []
                                st.info(f"🎤 학생이 읽은 내용: **{spoken_text_3}**")
                                
                                acc, missed_words = evaluate_paragraph_reading(sentences, spoken_text_3)
                                intra_pauses_3 = detect_intra_unit_pauses(sentences, audio_bytes_3, whisper_words_3, min_pause_sec=1.0)
                                summary_q = f"[{para_item['unit']}] {sentences[0]} 외 {len(sentences)-1}문장"
                                
                                if intra_pauses_3:
                                    broken_summary = ", ".join([v["broken_display"] for v in intra_pauses_3])
                                    log_attempt(
                                        "국어", "긴 글 읽기 연습", summary_q,
                                        f"정확도 {acc}% / {broken_summary}", False, "의미단위 내 끊어 읽기(1초 이상 공백) 오류",
                                        hint_used=st.session_state.k3_show_guide, tts_used=st.session_state.k3_tts_used
                                    )
                                    st.session_state.k3_show_guide = True
                                    st.error(f"❌ 틀렸어요! 같은 의미단위 안의 글자 사이가 1초 이상 떨어져 잘못 띄어 읽었어요. (읽기 정확도: **{acc}%**)")
                                    render_intra_pause_feedback(intra_pauses_3)
                                    if acc < 85.0 and missed_words:
                                        sample_missed = ", ".join([f"**'{w}'**" for w in missed_words[:4]])
                                        st.warning(f"💡 추가로 {sample_missed} 부분도 빠뜨리거나 다르게 읽었어요. 위의 **의미단위(/) 표시**를 보며 다시 읽어볼까요?")
                                elif acc >= 85.0:
                                    log_attempt(
                                        "국어", "긴 글 읽기 연습", summary_q,
                                        f"정확도 {acc}% ({spoken_text_3[:35]}...)", True, "없음",
                                        hint_used=st.session_state.k3_show_guide, tts_used=st.session_state.k3_tts_used
                                    )
                                    st.session_state.k3_solved = True
                                    st.session_state.k3_last_spoken = spoken_text_3
                                    st.session_state.k3_last_acc = acc
                                    st.rerun()
                                else:
                                    err_label = "긴 글 읽기 유창성·정확도 오류"
                                    log_attempt(
                                        "국어", "긴 글 읽기 연습", summary_q,
                                        f"정확도 {acc}% ({spoken_text_3[:35]}...)", False, err_label,
                                        hint_used=st.session_state.k3_show_guide, tts_used=st.session_state.k3_tts_used
                                    )
                                    st.session_state.k3_show_guide = True
                                    if missed_words:
                                        sample_missed = ", ".join([f"**'{w}'**" for w in missed_words[:4]])
                                        st.warning(f"💡 읽기 정확도가 **{acc}%**예요. {sample_missed} 부분을 빠뜨리거나 다르게 읽었어요. 위의 **의미단위(/) 끊어 읽기 표시**를 보며 다시 도전해 볼까요?")
                                    else:
                                        st.warning(f"💡 읽기 정확도가 **{acc}%**예요. 위의 **의미단위(/) 끊어 읽기 표시**를 보며 한 문장씩 또박또박 다시 읽어볼까요?")
                                        
                            except Exception as e:
                                if "audio_too_short" in str(e):
                                    st.warning("⚠️ 녹음된 소리가 너무 짧거나 마이크가 인식되지 않았어요. 마이크 상태를 확인해 주세요!")
                                else:
                                    st.error(f"❌ 시스템 오류가 발생했습니다: {e}")
                                    
                    st.write("")
                    if st.button("🔄 다른 글로 바꾸기", key="skip_para_btn"):
                        st.session_state.k3_target = generate_paragraph(st.session_state.k3_stage, exclude_text=full_paragraph)
                        st.session_state.k3_show_guide = False
                        st.session_state.k3_tts_used = False
                        st.session_state.k3_q_count += 1
                        st.rerun()

        # ==========================================
        # --- 수학 학습 탭 ---
        # ==========================================
        with tab_math:
            g_col1, g_col2 = st.columns([1.6, 2.4])
            with g_col1:
                selected_math_grade = st.radio(
                    "📚 학습할 학년을 선택하세요:",
                    ["1학년", "2학년"],
                    index=0 if st.session_state.math_grade == "1학년" else 1,
                    horizontal=True
                )
            with g_col2:
                if selected_math_grade == "1학년":
                    st.caption("📖 **1학년 수학 교육과정**: 9·50·100까지의 수 크기 비교, 덧셈과 뺄셈, 두 자릿수 이하 숫자 읽기")
                else:
                    st.caption("📖 **2학년 수학 교육과정**: 세 자리·네 자리 수 크기 비교, **곱셈구구(2~9단)**·덧셈과 뺄셈, 네 자리 수까지 숫자 읽기")
            
            if selected_math_grade != st.session_state.math_grade:
                reset_math_for_grade(selected_math_grade)
                st.rerun()
            
            math_choice = st.radio(
                "어떤 연습을 할까요?",
                ["1. 알맞은 말과 기호 찾기", "2. 차근차근 식 세우기", "3. 숫자 읽기"],
                horizontal=True
            )
            st.divider()
            
            # ------------------------------------------
            # [수학 1] 알맞은 말과 기호 찾기 (문장제 기반 수 크기 비교)
            # ------------------------------------------
            if math_choice == "1. 알맞은 말과 기호 찾기":
                st.subheader("1. 알맞은 말과 기호 찾기")
                
                m1_prob = st.session_state.m1_prob
                m1_idx = st.session_state.m1_q_count
                
                st.caption(f"📚 관련 단원: **{m1_prob['unit']}**")
                st.info(f"📖 **문제:** {m1_prob['text']}")
                st.write("문장에 나오는 두 수를 빈칸에 적고, 알맞은 크기 비교 기호(`>`, `<`, `=`)를 골라 식으로 나타내 보자!")
                
                c_n1, c_op, c_n2 = st.columns([2, 1.5, 2])
                with c_n1:
                    m1_in1 = st.text_input("첫 번째 숫자", placeholder="숫자 입력", key=f"m1_n1_{m1_idx}")
                with c_op:
                    m1_op = st.selectbox("크기 비교 기호", ["선택", ">", "<", "="], key=f"m1_op_{m1_idx}")
                with c_n2:
                    m1_in2 = st.text_input("두 번째 숫자", placeholder="숫자 입력", key=f"m1_n2_{m1_idx}")
                
                if not st.session_state.m1_show_hint:
                    if st.button("💡 힌트 보기 (자릿수 비교 방법)", key=f"m1_hint_btn_{m1_idx}"):
                        st.session_state.m1_show_hint = True
                        st.rerun()
                else:
                    st.warning(f"💡 **비교 힌트:** {get_place_compare_hint(m1_prob['n1'], m1_prob['n2'])}")
                
                st.write("")
                
                if st.session_state.m1_solved:
                    n1, n2 = m1_prob["n1"], m1_prob["n2"]
                    std_op = ">" if n1 > n2 else ("<" if n1 < n2 else "=")
                    st.success(f"🎉 정답이에요! 문장을 식으로 바르게 나타내어 **{n1} {std_op} {n2}**로 정확히 비교했네요!")
                    if st.button("➡️ 다음 문제 풀기", type="primary", use_container_width=True, key="next_m1_btn"):
                        st.session_state.m1_prob = generate_compare_word_problem(selected_math_grade, exclude_text=m1_prob["text"])
                        st.session_state.m1_show_hint = False
                        st.session_state.m1_solved = False
                        st.session_state.m1_q_count += 1
                        st.rerun()
                else:
                    if st.button("정답 확인하기", key="math_btn_1", type="primary"):
                        s1 = m1_in1.strip()
                        s2 = m1_in2.strip()
                        if s1 == "" or s2 == "" or m1_op == "선택":
                            st.warning("첫 번째 숫자, 크기 비교 기호, 두 번째 숫자를 모두 입력해 주세요!")
                        elif not (s1.isdigit() and s2.isdigit()):
                            st.warning("숫자 입력칸에는 숫자만 적어 주세요!")
                        else:
                            u1, u2 = int(s1), int(s2)
                            recorded_expr = f"{u1} {m1_op} {u2}"
                            target_pair = {m1_prob["n1"], m1_prob["n2"]}
                            
                            if {u1, u2} != target_pair:
                                log_attempt("수학", "수 크기 비교(문장제)", m1_prob["text"], recorded_expr, False, "문장제 숫자 추출 오류", hint_used=st.session_state.m1_show_hint)
                                st.error(f"💡 문제에 나온 두 숫자(**{m1_prob['n1']}**, **{m1_prob['n2']}**)를 양쪽 빈칸에 먼저 넣어 볼까요?")
                            else:
                                expected_op = ">" if u1 > u2 else ("<" if u1 < u2 else "=")
                                if m1_op == expected_op:
                                    log_attempt("수학", "수 크기 비교(문장제)", m1_prob["text"], recorded_expr, True, "없음", hint_used=st.session_state.m1_show_hint)
                                    st.session_state.m1_solved = True
                                    st.rerun()
                                else:
                                    err_label = "자릿수·부등호 비교 오류" if selected_math_grade == "2학년" else "부등호·크기 비교 오류"
                                    log_attempt("수학", "수 크기 비교(문장제)", m1_prob["text"], recorded_expr, False, err_label, hint_used=st.session_state.m1_show_hint)
                                    st.error(f"💡 숫자는 잘 찾았어요! 부등호의 벌어진 쪽(`>`)이 더 큰 수를 향해야 해요. {get_place_compare_hint(u1, u2)}")
                    
                    st.write("")
                    if st.button("🔄 다른 문제로 바꾸기", key="skip_m1_btn"):
                        st.session_state.m1_prob = generate_compare_word_problem(selected_math_grade, exclude_text=m1_prob["text"])
                        st.session_state.m1_show_hint = False
                        st.session_state.m1_q_count += 1
                        st.rerun()
                    
            # ------------------------------------------
            # [수학 2] 차근차근 식 세우기 (1학년 덧셈·뺄셈 / 2학년 곱셈구구·덧셈·뺄셈)
            # ------------------------------------------
            elif math_choice == "2. 차근차근 식 세우기":
                st.subheader("2. 차근차근 식 세우기")
                
                prob = st.session_state.m2_prob
                q_idx = st.session_state.m2_q_count
                op_choices = ["선택", "+", "-"] if selected_math_grade == "1학년" else ["선택", "+", "-", "×"]
                
                st.caption(f"📚 관련 단원: **{prob['unit']}**")
                st.info(f"📖 **문제:** {prob['text']}")
                
                st.write("문제에 알맞은 숫자와 기호를 넣어 식을 세워보자!")
                col1, col2, col3, col4, col5 = st.columns([2, 2, 2, 1, 2])
                with col1:
                    num1_in = st.text_input("첫 번째 숫자", key=f"m_num1_{q_idx}")
                with col2:
                    op_in = st.selectbox("기호", op_choices, key=f"m_op_{q_idx}")
                with col3:
                    num2_in = st.text_input("두 번째 숫자", key=f"m_num2_{q_idx}")
                with col4:
                    st.markdown("<h2 style='text-align: center; margin-top: 25px;'>=</h2>", unsafe_allow_html=True)
                with col5:
                    ans_in = st.text_input("정답", key=f"m_ans_{q_idx}")
                
                if not st.session_state.m2_show_hint:
                    if st.button("💡 힌트 보기 (그림으로 알아보기)", key=f"m2_hint_btn_{q_idx}"):
                        st.session_state.m2_show_hint = True
                        st.rerun()
                
                hint_op_in = "선택"
                hint_ans_in = ""
                if st.session_state.m2_show_hint:
                    st.divider()
                    st.markdown("#### 🎨 그림 힌트")
                    
                    if prob["op"] == "×":
                        st.write(f"**{prob['n1']}개씩 {prob['n2']}묶음** 그림을 세어 보고, 아래 **기호(`×`)**와 **정답**을 채워도 정답으로 인정돼요!")
                        group_str = "".join([prob["e1"]] * prob["n1"])
                        bundled_visual = " &nbsp;|&nbsp; ".join([group_str] * prob["n2"])
                        
                        hcol1, hcol2, hcol3, hcol4 = st.columns([4.5, 2, 1, 2])
                        with hcol1:
                            st.markdown(
                                f"<div style='background-color: #FFF8DC; padding: 15px; border-radius: 10px; text-align: center; font-size: 28px;'>{bundled_visual}</div>",
                                unsafe_allow_html=True
                            )
                        with hcol2:
                            hint_op_in = st.selectbox("기호 선택", op_choices, key=f"m_hint_op_{q_idx}")
                        with hcol3:
                            st.markdown("<h2 style='text-align: center; margin-top: 15px;'>=</h2>", unsafe_allow_html=True)
                        with hcol4:
                            hint_ans_in = st.text_input("정답 입력", key=f"m_hint_ans_{q_idx}")
                    else:
                        st.write("그림의 개수를 직접 세어 보고, **그림 사이의 기호(+, -)**와 **등호(=) 옆 정답**을 채워도 정답으로 인정돼요!")
                        emoji_group_1 = " ".join([prob["e1"]] * prob["n1"])
                        emoji_group_2 = " ".join([prob["e2"]] * prob["n2"])
                        
                        hcol1, hcol2, hcol3, hcol4, hcol5 = st.columns([3, 2, 3, 1, 2])
                        with hcol1:
                            st.markdown(
                                f"<div style='background-color: #FFF8DC; padding: 15px; border-radius: 10px; text-align: center; font-size: 32px;'>{emoji_group_1}</div>",
                                unsafe_allow_html=True
                            )
                        with hcol2:
                            hint_op_in = st.selectbox("기호 선택", op_choices, key=f"m_hint_op_{q_idx}")
                        with hcol3:
                            st.markdown(
                                f"<div style='background-color: #FFF8DC; padding: 15px; border-radius: 10px; text-align: center; font-size: 32px;'>{emoji_group_2}</div>",
                                unsafe_allow_html=True
                            )
                        with hcol4:
                            st.markdown("<h2 style='text-align: center; margin-top: 15px;'>=</h2>", unsafe_allow_html=True)
                        with hcol5:
                            hint_ans_in = st.text_input("정답 입력", key=f"m_hint_ans_{q_idx}")
                
                st.write("")
                
                if st.session_state.m2_solved:
                    st.balloons()
                    st.success(f"🎉 참 잘했어요! **{prob['n1']} {prob['op']} {prob['n2']} = {prob['ans']}**, 정확하게 풀었네요!")
                    if st.button("➡️ 다음 문제 풀기", type="primary", use_container_width=True, key="next_m2_btn"):
                        st.session_state.m2_prob = generate_word_problem(selected_math_grade, exclude_text=prob["text"])
                        st.session_state.m2_show_hint = False
                        st.session_state.m2_solved = False
                        st.session_state.m2_q_count += 1
                        st.rerun()
                
                else:
                    if st.button("정답 확인하기", key="math_btn_2", type="primary"):
                        main_filled = (num1_in.strip() != "" or num2_in.strip() != "" or ans_in.strip() != "" or op_in != "선택")
                        hint_filled = (st.session_state.m2_show_hint and (hint_op_in != "선택" or hint_ans_in.strip() != ""))
                        
                        if not main_filled and not hint_filled:
                            st.warning("빈칸에 숫자와 기호를 먼저 입력해 주세요!")
                        else:
                            is_correct = False
                            feedback_msg = ""
                            err_category = ""
                            recorded_ans = ""
                            
                            if hint_filled:
                                recorded_ans = f"[그림 힌트] {hint_op_in} {hint_ans_in.strip()}"
                                if hint_op_in == "선택" or hint_ans_in.strip() == "":
                                    feedback_msg = "💡 그림 힌트의 **기호**와 **정답** 칸을 모두 채워주세요!"
                                elif not hint_ans_in.strip().isdigit():
                                    feedback_msg = "💡 정답 칸에는 숫자만 입력해 주세요!"
                                elif hint_op_in != prob["op"]:
                                    err_category = "연산 기호(+/-/×) 오류"
                                    if prob["op"] == "+":
                                        feedback_msg = "💡 모두 합하면 몇 개인지 묻는 문제예요. 더하기(`+`) 기호를 선택해 볼까요?"
                                    elif prob["op"] == "-":
                                        feedback_msg = "💡 먹거나 주어서 줄어들거나 차이를 묻는 문제예요. 빼기(`-`) 기호를 선택해 볼까요?"
                                    else:
                                        feedback_msg = "💡 같은 수만큼 여러 묶음이 있는 문제예요. 곱하기(`×`) 기호를 선택해 볼까요?"
                                elif int(hint_ans_in.strip()) != prob["ans"]:
                                    err_category = "곱셈구구·계산 오류" if prob["op"] == "×" else "수 세기·계산 오류"
                                    feedback_msg = "💡 기호는 정확하게 골랐어요! 위의 그림 개수를 묶음별로 다시 세어볼까요?"
                                else:
                                    is_correct = True
                            
                            if not is_correct and main_filled:
                                recorded_ans = f"{num1_in.strip()} {op_in} {num2_in.strip()} = {ans_in.strip()}"
                                if num1_in.strip() == "" or op_in == "선택" or num2_in.strip() == "" or ans_in.strip() == "":
                                    if not feedback_msg:
                                        feedback_msg = "💡 첫 번째 숫자, 기호, 두 번째 숫자, 정답 빈칸을 모두 채워주세요!"
                                elif not (num1_in.strip().isdigit() and num2_in.strip().isdigit() and ans_in.strip().isdigit()):
                                    feedback_msg = "💡 숫자 칸에는 숫자만 입력해 주세요!"
                                else:
                                    u_n1 = int(num1_in.strip())
                                    u_n2 = int(num2_in.strip())
                                    u_ans = int(ans_in.strip())
                                    
                                    nums_ok = ((u_n1 == prob["n1"] and u_n2 == prob["n2"]) or
                                               (prob["op"] in ["+", "×"] and u_n1 == prob["n2"] and u_n2 == prob["n1"]))
                                    
                                    if not nums_ok:
                                        err_category = "문장제 숫자 추출 오류"
                                        feedback_msg = "💡 문제에 나온 두 숫자를 다시 한번 잘 살펴볼까요? 필요하다면 아래 **'힌트 보기'** 버튼을 눌러보세요!"
                                    elif op_in != prob["op"]:
                                        err_category = "연산 기호(+/-/×) 오류"
                                        if prob["op"] == "+":
                                            feedback_msg = "💡 숫자는 잘 찾았어요! 모두 합하는 문제이니 **더하기(+)** 기호를 선택해 볼까요?"
                                        elif prob["op"] == "-":
                                            feedback_msg = "💡 숫자는 잘 찾았어요! 줄어들거나 차이를 구하는 문제이니 **빼기(-)** 기호를 선택해 볼까요?"
                                        else:
                                            feedback_msg = "💡 숫자는 잘 찾았어요! 같은 수씩 몇 묶음인지 구하는 문제이니 **곱하기(×)** 기호를 선택해 볼까요?"
                                    elif u_ans != prob["ans"]:
                                        err_category = "곱셈구구·계산 오류" if prob["op"] == "×" else "수 세기·계산 오류"
                                        if prob["op"] == "×":
                                            feedback_msg = f"💡 곱셈식은 잘 세웠어요! **{prob['n1']}단 곱셈구구**를 차근차근 외워 보거나 아래 **'힌트 보기'**를 눌러 묶음을 세어볼까요?"
                                        else:
                                            feedback_msg = "💡 식은 아주 잘 세웠어요! 계산 결과만 다시 한번 확인해 볼까요? 아래 **'힌트 보기'**를 누르면 그림으로 세어볼 수 있어요!"
                                    else:
                                        is_correct = True
                            
                            if is_correct:
                                log_attempt("수학", "문장제 식 세우기", prob["text"], recorded_ans, True, "없음", hint_used=st.session_state.m2_show_hint)
                                st.session_state.m2_solved = True
                                st.rerun()
                            else:
                                if err_category:
                                    log_attempt("수학", "문장제 식 세우기", prob["text"], recorded_ans, False, err_category, hint_used=st.session_state.m2_show_hint)
                                st.error(feedback_msg)
                    
                    st.write("")
                    if st.button("🔄 다른 문제로 바꾸기", key="skip_m2_btn"):
                        st.session_state.m2_prob = generate_word_problem(selected_math_grade, exclude_text=prob["text"])
                        st.session_state.m2_show_hint = False
                        st.session_state.m2_q_count += 1
                        st.rerun()

            # ------------------------------------------
            # [수학 3] 숫자 읽기 (한자어·고유어 수 읽기 + 자릿수별 색상 피드백 + 힌트 + TTS)
            # ------------------------------------------
            elif math_choice == "3. 숫자 읽기":
                st.subheader("3. 숫자 읽기")
                
                target_num = st.session_state.m3_num
                m3_idx = st.session_state.m3_q_count
                m3_slot = f"m3_{m3_idx}"
                sino_ans, native_ans = format_full_readings(target_num)
                places_info = get_place_readings(target_num)
                
                if target_num < 100:
                    st.write("숫자를 한글로 읽는 **두 가지 방법**을 모두 익혀보자! (띄어쓰기를 해도 정답으로 인정돼요)")
                else:
                    st.write("세 자리·네 자리 수를 **천, 백, 십, 일** 자릿수에 맞게 한글로 읽어보자! (`0`이 있는 자리는 읽지 않아요)")
                
                st.markdown(
                    f"<div style='background-color: #F8FAFC; border: 2px solid #CBD5E1; border-radius: 16px; padding: 18px; margin: 10px 0;'>"
                    f"<h1 style='text-align: center; font-size: 88px; margin: 0; color: #0F172A; letter-spacing: 6px;'>{target_num}</h1>"
                    f"</div>",
                    unsafe_allow_html=True
                )
                
                if target_num < 100:
                    b1, b2, b3 = st.columns(3)
                    with b1:
                        if st.button("🔊 읽기 1 소리 듣기 (일, 이, 삼...)", key=f"m3_tts1_{m3_idx}", use_container_width=True):
                            st.session_state.m3_tts_used = True
                            prepare_tts_audio(m3_slot, sino_ans, speed=0.82, label="읽기 1: 일, 이, 삼...")
                    with b2:
                        if st.button("🔊 읽기 2 소리 듣기 (하나, 둘, 셋...)", key=f"m3_tts2_{m3_idx}", use_container_width=True):
                            st.session_state.m3_tts_used = True
                            prepare_tts_audio(m3_slot, native_ans, speed=0.82, label="읽기 2: 하나, 둘, 셋...")
                    with b3:
                        hint_btn_lbl = "🙈 힌트 숨기기" if st.session_state.m3_show_hint else "💡 힌트 보기 (자릿수 쪼개기)"
                        if st.button(hint_btn_lbl, key=f"m3_hint_btn_{m3_idx}", use_container_width=True):
                            st.session_state.m3_show_hint = not st.session_state.m3_show_hint
                            st.rerun()
                else:
                    b1, b2 = st.columns(2)
                    with b1:
                        if st.button("🔊 숫자 소리 들어보기", key=f"m3_tts1_{m3_idx}", use_container_width=True):
                            st.session_state.m3_tts_used = True
                            prepare_tts_audio(m3_slot, sino_ans, speed=0.82, label="숫자 읽기 소리")
                    with b2:
                        hint_btn_lbl = "🙈 힌트 숨기기" if st.session_state.m3_show_hint else "💡 힌트 보기 (자릿수 쪼개기)"
                        if st.button(hint_btn_lbl, key=f"m3_hint_btn_{m3_idx}", use_container_width=True):
                            st.session_state.m3_show_hint = not st.session_state.m3_show_hint
                            st.rerun()
                
                render_tts_player(m3_slot)
                
                if st.session_state.m3_show_hint:
                    palette = {
                        "천의 자리": ("#F3E8FF", "#7E22CE"),
                        "백의 자리": ("#DBEAFE", "#1D4ED8"),
                        "십의 자리": ("#FEF3C7", "#B45309"),
                        "일의 자리": ("#DCFCE7", "#15803D"),
                    }
                    cols_hint = st.columns(len(places_info))
                    for col_h, p in zip(cols_hint, places_info):
                        bg_c, fg_c = palette.get(p["label"], ("#F1F5F9", "#334155"))
                        sub_line = f"읽기 1: <b>{p['sino']}</b>" + (f"<br>읽기 2: <b>{p['native']}</b>" if p["native"] else "")
                        with col_h:
                            st.markdown(
                                f"<div style='background-color: {bg_c}; border-radius: 12px; padding: 12px; text-align: center; color: {fg_c};'>"
                                f"<div style='font-size: 13px; font-weight: 700;'>{p['label']}</div>"
                                f"<div style='font-size: 26px; font-weight: 800; margin: 4px 0;'>{p['val']}</div>"
                                f"<div style='font-size: 15px;'>{sub_line}</div>"
                                f"</div>",
                                unsafe_allow_html=True
                            )
                    st.write("")
                
                st.write("")
                
                if target_num < 100:
                    in_c1, in_c2 = st.columns(2)
                    with in_c1:
                        read_in_1 = st.text_input(
                            "✍️ 읽기 방법 1 (일, 이, 삼... 읽기)",
                            placeholder="예: 구십오",
                            key=f"m3_in1_{m3_idx}"
                        )
                    with in_c2:
                        read_in_2 = st.text_input(
                            "✍️ 읽기 방법 2 (하나, 둘, 셋... 읽기)",
                            placeholder="예: 아흔다섯 (또는 아흔 다섯)",
                            key=f"m3_in2_{m3_idx}"
                        )
                else:
                    read_in_1 = st.text_input(
                        "✍️ 한글로 숫자 읽기 (천, 백, 십, 일)",
                        placeholder="예: 삼백사십오 / 이천사십",
                        key=f"m3_in1_{m3_idx}"
                    )
                    read_in_2 = ""
                
                if st.session_state.m3_solved:
                    st.balloons()
                    if target_num < 100:
                        st.success(f"🎉 참 잘했어요! **{target_num}**은(는) **{sino_ans}**, **{native_ans}** 두 가지 방법으로 모두 정확히 읽었어요!")
                    else:
                        st.success(f"🎉 참 잘했어요! **{target_num}**을(를) **{sino_ans}**(으)로 정확하게 읽었어요!")
                    
                    if st.button("➡️ 다음 숫자 읽기", type="primary", use_container_width=True, key="next_m3_btn"):
                        st.session_state.m3_num = generate_read_number(selected_math_grade, exclude_num=target_num)
                        st.session_state.m3_show_hint = False
                        st.session_state.m3_tts_used = False
                        st.session_state.m3_solved = False
                        st.session_state.m3_q_count += 1
                        st.rerun()
                else:
                    if st.button("정답 확인하기", key="math_btn_3", type="primary"):
                        if target_num < 100:
                            r1 = read_in_1.strip()
                            r2 = read_in_2.strip()
                            if r1 == "" or r2 == "":
                                st.warning("읽기 방법 1과 읽기 방법 2 빈칸을 모두 채워 주세요! (예: 구십오 / 아흔다섯)")
                            else:
                                c1 = r1.replace(" ", "")
                                c2 = r2.replace(" ", "")
                                if {c1, c2} == {sino_ans, native_ans}:
                                    log_attempt("수학", "숫자 읽기", str(target_num), f"{r1} / {r2}", True, "없음", hint_used=st.session_state.m3_show_hint, tts_used=st.session_state.m3_tts_used)
                                    st.session_state.m3_solved = True
                                    st.rerun()
                                else:
                                    ok1, wrong1, html1 = diagnose_reading_attempt(target_num, r1, "sino")
                                    ok2, wrong2, html2 = diagnose_reading_attempt(target_num, r2, "native")
                                    
                                    all_wrong = list(dict.fromkeys(wrong1 + wrong2))
                                    if "십의 자리" in all_wrong and "일의 자리" in all_wrong:
                                        err_summary = "십의 자리와 일의 자리를 둘 다 잘못 읽었어요!"
                                        err_cat = "십의 자리·일의 자리 읽기 오류"
                                    elif "십의 자리" in all_wrong:
                                        err_summary = "십의 자리를 잘못 읽었어요!"
                                        err_cat = "십의 자리 읽기 오류"
                                    elif "일의 자리" in all_wrong:
                                        err_summary = "일의 자리를 잘못 읽었어요!"
                                        err_cat = "일의 자리 읽기 오류"
                                    else:
                                        err_summary = "자릿수에 맞게 다시 읽어볼까요?"
                                        err_cat = "숫자 읽기 오류"
                                    
                                    log_attempt("수학", "숫자 읽기", str(target_num), f"{r1} / {r2}", False, err_cat, hint_used=st.session_state.m3_show_hint, tts_used=st.session_state.m3_tts_used)
                                    st.error(f"💡 **{err_summary}** 아래 자릿수별 색깔 표시를 확인해 보세요!")
                                    
                                    if not ok1:
                                        st.markdown(f"<div style='background:#FEF2F2; padding:10px 14px; border-radius:10px; margin-bottom:6px;'><b>읽기 1 분석:</b> {html1}</div>", unsafe_allow_html=True)
                                    else:
                                        st.markdown(f"<div style='background:#F0FDF4; padding:10px 14px; border-radius:10px; margin-bottom:6px; color:#16A34A;'><b>✔ 읽기 1({r1})은 정확해요!</b></div>", unsafe_allow_html=True)
                                        
                                    if not ok2:
                                        st.markdown(f"<div style='background:#FEF2F2; padding:10px 14px; border-radius:10px;'><b>읽기 2 분석:</b> {html2}</div>", unsafe_allow_html=True)
                                    else:
                                        st.markdown(f"<div style='background:#F0FDF4; padding:10px 14px; border-radius:10px; color:#16A34A;'><b>✔ 읽기 2({r2})는 정확해요!</b></div>", unsafe_allow_html=True)
                        else:
                            r1 = read_in_1.strip()
                            if r1 == "":
                                st.warning("숫자를 한글로 읽어서 입력해 주세요!")
                            else:
                                ok1, wrong1, html1 = diagnose_reading_attempt(target_num, r1, "sino")
                                if ok1:
                                    log_attempt("수학", "숫자 읽기", str(target_num), r1, True, "없음", hint_used=st.session_state.m3_show_hint, tts_used=st.session_state.m3_tts_used)
                                    st.session_state.m3_solved = True
                                    st.rerun()
                                else:
                                    wrong_str = ", ".join(wrong1) if wrong1 else "자릿수"
                                    err_cat = f"{wrong1[0]} 읽기 오류" if len(wrong1) == 1 else "다중 자릿수 읽기 오류"
                                    log_attempt("수학", "숫자 읽기", str(target_num), r1, False, err_cat, hint_used=st.session_state.m3_show_hint, tts_used=st.session_state.m3_tts_used)
                                    st.error(f"💡 **{wrong_str}** 부분을 잘못 읽었어요! 아래 색깔 표시를 확인해 보세요!")
                                    st.markdown(f"<div style='background:#FEF2F2; padding:10px 14px; border-radius:10px;'><b>자릿수별 분석:</b> {html1}</div>", unsafe_allow_html=True)
                    
                    st.write("")
                    if st.button("🔄 다른 숫자로 바꾸기", key="skip_m3_btn"):
                        st.session_state.m3_num = generate_read_number(selected_math_grade, exclude_num=target_num)
                        st.session_state.m3_show_hint = False
                        st.session_state.m3_tts_used = False
                        st.session_state.m3_q_count += 1
                        st.rerun()

# ==========================================
# 2. 교사용 화면 (실제 학생 학습 데이터 분석 대시보드)
# ==========================================
elif mode == "교사용":
    top_t1, top_t2 = st.columns([4, 1.2])
    with top_t1:
        st.title("👩‍🏫 교사 대시보드")
        st.write(f"학생용 탭에서 실제로 풀이한 기록을 바탕으로 학년·반·학생별 오류 패턴을 분석합니다. *(기준 시각: 한국 표준시 KST {get_kst_now().strftime('%H:%M')})*")
    with top_t2:
        st.write("")
        if st.button("🗑️ 학습 기록 초기화", use_container_width=True):
            st.session_state.learning_logs = []
            st.session_state.registered_students = {}
            st.rerun()
            
    st.divider()
    
    if len(st.session_state.learning_logs) == 0:
        st.info("📭 아직 저장된 학습 기록이 없습니다. 왼쪽 메뉴에서 **'학생용'**으로 이동해 학생 정보를 입력하고 문제를 풀면 이곳에 실시간으로 기록됩니다.")
    else:
        raw_df = pd.DataFrame(st.session_state.learning_logs)
        
        st.subheader("🔍 대상 학생 필터링")
        f_col1, f_col2, f_col3 = st.columns(3)
        
        with f_col1:
            grade_list = ["전체 학년"] + sorted(raw_df["학년"].unique().tolist())
            selected_grade = st.selectbox("학년 선택", grade_list)
        
        df_after_grade = raw_df if selected_grade == "전체 학년" else raw_df[raw_df["학년"] == selected_grade]
        
        with f_col2:
            class_list = ["전체 반"] + sorted(df_after_grade["반"].unique().tolist())
            selected_class = st.selectbox("반 선택", class_list)
            
        df_after_class = df_after_grade if selected_class == "전체 반" else df_after_grade[df_after_grade["반"] == selected_class]
        
        with f_col3:
            student_list = ["전체 학생"] + sorted(df_after_class["학생 식별"].unique().tolist())
            selected_student = st.selectbox("개별 학생 선택", student_list)
            
        df = df_after_class if selected_student == "전체 학생" else df_after_class[df_after_class["학생 식별"] == selected_student]
        
        st.divider()
        
        target_title = selected_student if selected_student != "전체 학생" else f"{selected_grade} / {selected_class} 전체"
        st.subheader(f"📌 학습 요약 ({target_title})")
        
        total_cnt = len(df)
        correct_cnt = len(df[df["결과"] == "정답"])
        overall_acc = round((correct_cnt / total_cnt) * 100, 1) if total_cnt > 0 else 0.0
        
        kr_df = df[df["영역"] == "국어"]
        kr_acc = round((len(kr_df[kr_df["결과"] == "정답"]) / len(kr_df)) * 100, 1) if len(kr_df) > 0 else 0.0
        
        math_df = df[df["영역"] == "수학"]
        math_acc = round((len(math_df[math_df["결과"] == "정답"]) / len(math_df)) * 100, 1) if len(math_df) > 0 else 0.0
        
        kpi1, kpi2, kpi3, kpi4 = st.columns(4)
        kpi1.metric("총 풀이 문항 수", f"{total_cnt}문항")
        kpi2.metric("전체 정답률", f"{overall_acc}%", f"{correct_cnt}/{total_cnt} 정답")
        kpi3.metric("📖 국어(읽기) 정답률", f"{kr_acc}%", f"총 {len(kr_df)}회 시도")
        kpi4.metric("🧮 수학(연산) 정답률", f"{math_acc}%", f"총 {len(math_df)}회 시도")
        
        st.divider()
        
        if selected_student == "전체 학생":
            st.subheader("🧑‍🎓 학생별 학습 현황 한눈에 보기")
            summary_rows = []
            for (g, c, num, nm), grp in df.groupby(["학년", "반", "번호", "이름"], sort=True):
                tot = len(grp)
                corr = len(grp[grp["결과"] == "정답"])
                acc = f"{round((corr / tot) * 100, 1)}%"
                
                k_grp = grp[grp["영역"] == "국어"]
                k_rate = f"{round((len(k_grp[k_grp['결과'] == '정답']) / len(k_grp)) * 100, 1)}%" if len(k_grp) > 0 else "-"
                
                m_grp = grp[grp["영역"] == "수학"]
                m_rate = f"{round((len(m_grp[m_grp['결과'] == '정답']) / len(m_grp)) * 100, 1)}%" if len(m_grp) > 0 else "-"
                
                errs = grp[grp["결과"] == "오답"]["오류 유형"]
                main_err = errs.value_counts().idxmax() if len(errs) > 0 else "오류 없음"
                hints = len(grp[grp["힌트 사용"] != "미사용"])
                
                summary_rows.append({
                    "학년": g,
                    "반": c,
                    "번호": num,
                    "이름": nm,
                    "총 풀이 수": f"{tot}문항",
                    "전체 정답률": acc,
                    "국어 정답률": k_rate,
                    "수학 정답률": m_rate,
                    "주요 취약 오류": main_err,
                    "도움 기능 활용": f"{hints}회"
                })
            
            summary_df = pd.DataFrame(summary_rows)
            st.dataframe(summary_df, use_container_width=True, hide_index=True)
            st.divider()
        
        st.subheader("📈 영역별 오답 원인 분석")
        chart_col1, chart_col2 = st.columns(2)
        
        with chart_col1:
            st.markdown("#### 📖 국어 (난독증 읽기 오류 패턴)")
            kr_errors = kr_df[kr_df["결과"] == "오답"]
            if len(kr_errors) > 0:
                kr_err_counts = kr_errors["오류 유형"].value_counts().reset_index()
                kr_err_counts.columns = ["오류 유형", "오답 횟수"]
                st.bar_chart(kr_err_counts.set_index("오류 유형"), color="#FF6B6B")
            elif len(kr_df) > 0:
                st.success("🎉 국어 영역에서 발생한 오답이 없습니다!")
            else:
                st.info("국어 풀이 기록이 아직 없습니다.")
                
        with chart_col2:
            st.markdown("#### 🧮 수학 (난산증 수 개념·연산 오류 패턴)")
            math_errors = math_df[math_df["결과"] == "오답"]
            if len(math_errors) > 0:
                math_err_counts = math_errors["오류 유형"].value_counts().reset_index()
                math_err_counts.columns = ["오류 유형", "오답 횟수"]
                st.bar_chart(math_err_counts.set_index("오류 유형"), color="#4D96FF")
            elif len(math_df) > 0:
                st.success("🎉 수학 영역에서 발생한 오답이 없습니다!")
            else:
                st.info("수학 풀이 기록이 아직 없습니다.")
                
        st.divider()
        
        st.subheader("💡 누적 데이터 기반 맞춤형 지도 제안")
        guide_col1, guide_col2 = st.columns(2)
        
        with guide_col1:
            kr_errors = kr_df[kr_df["결과"] == "오답"]
            if len(kr_errors) > 0:
                top_kr_err = kr_errors["오류 유형"].value_counts().idxmax()
                if "자음" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n예사소리(`ㅂ, ㄷ, ㄱ`)와 거센소리(`ㅍ, ㅌ, ㅋ`) 변별에 어려움이 보입니다. 목에 손을 대고 바람이 터지는 느낌을 비교하며 한 글자 낱말을 반복 발음하도록 지도해 주세요.")
                elif "모음" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n입술 모양에 따른 단모음(`ㅗ/ㅜ`, `ㅏ/ㅓ`) 구별이 흔들리고 있습니다. 거울을 보며 입 모양 크기를 과장해 소리 내는 조음 훈련을 권장합니다.")
                elif "받침" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n끝소리(종성)를 탈락시키고 모음으로만 발음하는 경향이 있습니다. 글자 끝에서 혀나 입술을 닫아 소리를 멈추는 연습이 필요합니다.")
                elif "의미단위 내 끊어 읽기" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n하나의 의미단위(어절) 안의 글자들을 1초 이상 띄어서 발음하는 경향이 있습니다. 빗금(`/`) 안의 글자들을 한 덩어리로 붙여 읽는 연습을 먼저 진행한 뒤 문장 전체로 확장해 주세요.")
                elif "긴 글" in top_kr_err:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n긴 문장을 연속해 읽을 때 시선 추적이나 호흡 조절이 흔들려 낱말을 건너뛰는 경향이 있습니다. 먼저 **음성 자료 듣기**로 전체 흐름을 익힌 뒤, 의미단위(`/`) 끊어 읽기 표시를 보며 한 문장씩 따라 읽도록 지도해 주세요.")
                else:
                    st.warning(f"**[국어 집중 지도: {top_kr_err}]**\n\n의미단위 경계를 무시하고 붙여 읽거나 어절 중간에서 끊어 읽어 문장 의미 파악에 오류가 발생합니다. 의미단위(`/`) 표시를 켜고 빗금 위치에서만 숨을 고르는 호흡 훈련을 진행해 주세요.")
            elif len(kr_df) > 0:
                st.info("**[국어 지도 안내]** 현재까지 읽기 정확도가 매우 우수합니다. 긴 문단 읽기로 확장해 읽기 유창성을 길러주세요.")
            else:
                st.info("**[국어 지도 안내]** 국어 학습 기록이 쌓이면 맞춤형 지도 방안이 표시됩니다.")
                
        with guide_col2:
            math_errors = math_df[math_df["결과"] == "오답"]
            hint_used_cnt = len(math_df[math_df["힌트 사용"] != "미사용"])
            if len(math_errors) > 0:
                top_math_err = math_errors["오류 유형"].value_counts().idxmax()
                if "자릿수" in top_math_err or "읽기 오류" in top_math_err:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n자릿값(천·백·십·일의 자리) 개념과 수 읽기 연결에 어려움이 보입니다. 수 모형(천·백·십·일 모형)으로 자릿수마다 쪼개어 읽는 연습을 병행해 주세요.")
                elif "곱셈구구" in top_math_err:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n묶어 세기와 곱셈구구 연결에 오류가 나타납니다. 그림 힌트에서 같은 개수씩 묶어 뛰어 세는 활동부터 단계적으로 지도해 주세요.")
                elif "연산 기호" in top_math_err:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n문장제 속 상황을 덧셈(`+`), 뺄셈(`-`), 곱셈(`×`) 기호로 연결하는 데 혼동이 있습니다. '모두', '남은', '~씩 몇 묶음' 같은 핵심 어휘에 표시하며 식을 세우도록 지도해 주세요.")
                else:
                    st.warning(f"**[수학 집중 지도: {top_math_err}]**\n\n문장제 속 수의 크기를 비교하거나 식을 세우는 과정에서 오류가 발생했습니다. 현재 도움 기능을 **{hint_used_cnt}회** 활용했으므로, 자릿수·그림 힌트를 통해 구체적으로 확인하도록 지도해 주세요.")
            elif len(math_df) > 0:
                st.info(f"**[수학 지도 안내]** 수 크기 비교, 문장제 식 세우기 및 숫자 읽기를 안정적으로 수행하고 있습니다. (도움 기능 활용: {hint_used_cnt}회)")
            else:
                st.info("**[수학 지도 안내]** 수학 학습 기록이 쌓이면 맞춤형 지도 방안이 표시됩니다.")
                
        st.divider()
        
        st.subheader("📋 상세 풀이 이력")
        
        filter_subj = st.radio("영역별 필터:", ["전체", "국어", "수학"], horizontal=True)
        filtered_df = df if filter_subj == "전체" else df[df["영역"] == filter_subj]
        
        display_cols = ["시간(KST)", "학년", "반", "번호", "이름", "영역", "활동", "문제", "학생 응답", "결과", "오류 유형", "힌트 사용"]
        st.dataframe(filtered_df[display_cols], use_container_width=True, hide_index=True)
        
        csv_data = filtered_df[display_cols].to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 학습 분석 리포트(CSV) 다운로드",
            data=csv_data,
            file_name=f"학습분석리포트_{target_title.replace(' ', '_')}_{get_kst_now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv"
        )
