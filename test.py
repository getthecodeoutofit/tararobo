"""Record a 10-second Logitech webcam and microphone check locally."""
import argparse
import math
import subprocess
from array import array
from datetime import datetime
from pathlib import Path

SECONDS = 10


def devices():
    # Match both interfaces to the same physical USB device.
    for video in sorted(Path("/sys/class/video4linux").glob("video*")):
        if (video / "index").read_text().strip() != "0":
            continue
        for usb in video.resolve().parents:
            vendor = usb / "idVendor"
            if not vendor.exists() or vendor.read_text().strip() != "046d":
                continue
            for card in Path("/sys/class/sound").glob("card*"):
                if usb in card.resolve().parents:
                    return Path("/dev") / video.name, card.name[4:]
    raise RuntimeError("No Logitech webcam with a matching USB microphone found.")


def record(inputs, output):
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-n",
        *inputs, "-map", "0:v:0", "-map", "1:a:0", "-t", str(SECONDS),
        "-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k", output
    ], check=True, timeout=SECONDS + 25)


def check(output):
    frames = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", output
    ], text=True).strip()
    if not frames.isdigit() or int(frames) < 2:
        raise RuntimeError("No usable video frames found.")
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", output, "-map", "0:a:0",
        "-ar", "16000", "-ac", "1", "-f", "s16le", "-"
    ])
    samples = array("h", raw)
    print(f"Decoded {frames} video frames and {len(samples)/16000:.1f} seconds of audio.")
    if len(samples) < (SECONDS - 1) * 16000:
        raise RuntimeError("Audio recording is missing or too short.")
    levels = []
    for start in range(0, len(samples) - 15999, 16000):
        block = samples[start:start+16000]
        rms = math.sqrt(sum(x*x for x in block) / len(block))
        db = 20 * math.log10(rms / 32768) if rms else -100
        levels.append(db)
        print(f"{len(levels):2}s {db:6.1f} dBFS  " + "#" * max(0, int((db+60)/2)))
    if not any(samples):
        raise RuntimeError("Silent audio. Check the Logitech microphone mute and capture level.")
    if max(levels) < -50:
        print("Very quiet signal. Check microphone gain and try speaking closer.")
    else:
        print("Sound detected. Play the video to confirm your words are clear.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--play", action="store_true", help="Play the saved video with sound")
    args = parser.parse_args()
    video, card = devices()
    print(f"Logitech camera {video}, microphone hw:{card},0")
    missing = [str(p) for p in (video, Path(f"/dev/snd/pcmC{card}D0c")) if not p.exists()]
    if missing:
        raise RuntimeError("Cannot access " + ", ".join(missing) + ". Run on the Pi desktop.")
    output = Path(__file__).resolve().with_name(datetime.now().strftime("logitech_%Y%m%d_%H%M%S.mp4"))
    print("Recording for 10 seconds. Stay quiet for 2 seconds, then speak clearly.", flush=True)
    record(["-thread_queue_size", "128", "-f", "v4l2", "-video_size", "640x480",
            "-framerate", "15", "-i", str(video),
            "-thread_queue_size", "256", "-f", "alsa", "-ar", "16000",
            "-ac", "1", "-i", f"hw:{card},0"], output)
    print(f"Saved {output}")
    check(output)
    if args.play:
        subprocess.run(["ffplay", "-loglevel", "error", "-autoexit", output], check=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Test failed: {error}")
