# Running Tara on the Pi

The installed `tara.service` starts `asst_mtr_btn.py`, which hands off to `display.py` inside the service. This runs one LCD owner, the camera loop and a persistent Piper process. Keep the service as the single owner of the camera and display.

After a code change, run these on the Pi to reload Tara and follow its timing logs.

```bash
sudo systemctl restart tara.service
journalctl -u tara.service -f -g 'hi.gif|face|mic|voice|tts|Failed|unavailable'
```

## Preparing a fresh checkout

The repository includes `hi.gif` and the YuNet model. Keep the Pi's existing `.env` with `GROQ_API_KEY`, the private `knowledge/` directory, the Piper voice files, `greeting.wav` and the YOLO weights local. Reuse these files when updating an existing installation.

For a fresh checkout with the Pi's Python environment, run the following from the project directory to obtain the additional models and generate the greeting. The SHA-256 check verifies the YOLO weights against the version tested on the Pi.

```bash
(
  set -e
  curl -fL https://raw.githubusercontent.com/hpc203/yolov8-face-landmarks-opencv-dnn/main/weights/yolov8n-face.onnx -o models/yolov8n-face.onnx
  echo 'd22820ff253677420e56562f8351955f741bfed7ab4960cf74aed543f52afeb5  models/yolov8n-face.onnx' | sha256sum -c -
  venv/bin/python -m piper.download_voices --download-dir voices en_US-amy-low
  venv/bin/python generate_greeting.py
)
```

The camera requires OpenCV with the contrib face module. Audio uses ALSA's `arecord` and `aplay`, plus `libwebrtc-audio-processing-1.so.3`. See [the face model notes](models/README.md) for sources and checksums.

## Live checks

1. Check that the full-screen `hi.gif` loop continues while Piper loads. The camera logs should report YuNet and YOLOv8n-Face.
2. Stand near the edge of the camera view. Wait for one greeting over AUX. Start a question during the greeting and check that the screen shows the words heard.
3. Watch for the Logitech card number, a final transcript timing, and the first PCM timing. The latter measures time from the end of recording to the first write to `aplay`. It includes recognition, answer generation up to the first phrase and synthesis. The speaker's own buffering is additional.
4. Ask a follow-up, then say “repeat that” to replay the current visitor’s most recent answer. A brief detection gap should preserve the conversation. A conflicting face pauses interaction with the original visitor.
5. Leave the camera view for five seconds. The next confirmed visitor should get a fresh greeting. A disconnected camera should reconnect automatically when the Logitech returns.

Google speech recognition and Groq answers need network access. Face matching, WebRTC speech detection, document retrieval and Piper synthesis run locally. Only document data is stored in the retrieval cache at `__pycache__/rag-index.json`. The first start after knowledge files change rebuilds that index. No visitor recording is written by the conversation loop.

## Offline checks

Run these from the project folder in the Pi's virtual environment. They use sample images, simulated audio and provider responses, and an in-memory screen.

```bash
cd ~/Desktop/robo
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 venv/bin/python -m unittest \
  test_answers test_pipeline test_display_loop test_distance_audio \
  test_face_track test_distant_face test_camera_faces
```
