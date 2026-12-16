#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
离线 TTS 服务（sherpa-onnx），暴露与 OpenAI 兼容的 /v1/audio/speech 接口。
供 xiaozhi-esp32-server 的 custom TTS provider 调用，完全离线运行。

支持 VITS 系列模型目录（自动探测文件）：
  model.onnx / model.int8.onnx, tokens.txt, lexicon.txt, dict/ 目录, *.fst 规则文件
"""
import io
import re
import os
import glob
import json
import wave
import logging
import numpy as np
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sherpa_onnx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [TTS] %(levelname)s %(message)s")
log = logging.getLogger("sherpa-tts")

MODEL_DIR = os.environ.get("SHERPA_TTS_MODEL_DIR", "/opt/tts/models/vits-melo-tts-zh_en")
NUM_THREADS = int(os.environ.get("SHERPA_TTS_NUM_THREADS", "4"))
DEFAULT_SPEED = float(os.environ.get("SHERPA_TTS_SPEED", "1.0"))
DEFAULT_SID = int(os.environ.get("SHERPA_TTS_SID", "0"))


def _first(*paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return ""


def build_tts():
    model = _first(
        os.path.join(MODEL_DIR, "model.onnx"),
        os.path.join(MODEL_DIR, "model.int8.onnx"),
    )
    if not model:
        raise FileNotFoundError(f"未在 {MODEL_DIR} 找到 model.onnx")
    tokens = _first(os.path.join(MODEL_DIR, "tokens.txt"))
    lexicon = _first(os.path.join(MODEL_DIR, "lexicon.txt"))
    dict_dir = os.path.join(MODEL_DIR, "dict")
    dict_dir = dict_dir if os.path.isdir(dict_dir) else ""
    rule_fsts = ",".join(sorted(glob.glob(os.path.join(MODEL_DIR, "*.fst"))))

    log.info("加载模型: model=%s tokens=%s lexicon=%s dict=%s rule_fsts=%s",
             model, tokens, lexicon, dict_dir, rule_fsts)

    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=model,
        tokens=tokens,
        lexicon=lexicon,
        dict_dir=dict_dir,
    )
    model_config = sherpa_onnx.OfflineTtsModelConfig(
        vits=vits,
        num_threads=NUM_THREADS,
        debug=False,
        provider="cpu",
    )
    cfg = sherpa_onnx.OfflineTtsConfig(
        model=model_config,
        rule_fsts=rule_fsts,
        max_num_sentences=1,
    )
    if not cfg.validate():
        raise RuntimeError("sherpa-onnx TTS 配置校验失败，请检查模型文件")
    tts = sherpa_onnx.OfflineTts(cfg)
    log.info("TTS 就绪，sample_rate=%s, num_speakers=%s", tts.sample_rate, tts.num_speakers)
    return tts


def normalize_text(text: str) -> str:
    """将常见符号转成中文读法，避免 sherpa-onnx 把 % ℃ 等当作 OOV 丢弃。"""
    text = text or ""
    text = text.replace("%", "百分之")
    text = text.replace("℃", "摄氏度")
    text = text.replace("°C", "摄氏度").replace("°c", "摄氏度")
    text = text.replace("&", "和").replace("/", "、")
    # 合并多余空白
    text = re.sub(r"\s+", " ", text).strip()
    return text


def samples_to_wav(samples, sample_rate):
    pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


TTS = build_tts()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, code, body=b"", ctype="application/json"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/health", "/healthz"):
            return self._send(200, json.dumps({"status": "ok", "sample_rate": TTS.sample_rate}))
        if self.path.startswith("/v1/models"):
            return self._send(200, json.dumps({"object": "list", "data": [{"id": "sherpa-onnx-tts", "object": "model"}]}))
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if not self.path.startswith("/v1/audio/speech"):
            return self._send(404, json.dumps({"error": "not found"}))
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception as e:
            return self._send(400, json.dumps({"error": f"bad request: {e}"}))
        text = normalize_text((payload.get("input") or "").strip())
        if not text:
            return self._send(400, json.dumps({"error": "empty input"}))
        try:
            speed = float(payload.get("speed") or DEFAULT_SPEED)
            sid = int(payload.get("voice") or DEFAULT_SID) if str(payload.get("voice", "")).isdigit() else DEFAULT_SID
            audio = TTS.generate(text, sid=sid, speed=speed)
            wav = samples_to_wav(audio.samples, audio.sample_rate)
            log.info("合成成功: chars=%d, samples=%d", len(text), len(audio.samples))
            return self._send(200, wav, "audio/wav")
        except Exception as e:
            log.exception("合成失败")
            return self._send(500, json.dumps({"error": str(e)}))


def main():
    host, port = "0.0.0.0", int(os.environ.get("SHERPA_TTS_PORT", "8880"))
    log.info("启动离线TTS服务 http://%s:%d (model=%s)", host, port, MODEL_DIR)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
