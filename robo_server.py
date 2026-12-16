"""
robot_server.py
----------------
Runs ON Pi-2 (the robot). Exposes HTTP endpoints that actually change
the speaker volume and (later) the LCD display.

Volume control note: this Pi's sound card (Google VoiceHAT, card 3)
has no ALSA hardware mixer, so plain `amixer` calls won't work on it.
If/when you confirm the actual playback path (Python audio library,
mpv, etc.), the set_volume() function below should be updated to
control volume at THAT layer instead of amixer. For now this uses
amixer as a best-effort call, guarded so it never crashes the server
even if the card has no mixer control.
"""

from flask import Flask, request, jsonify
import subprocess

app = Flask(__name__)

_state = {
    "volume": 70,
    "display": "idle",
}


@app.route("/robot/volume", methods=["GET"])
def get_volume():
    return jsonify({"volume": _state["volume"]})


@app.route("/robot/volume", methods=["POST"])
def set_volume():
    data = request.get_json(force=True) or {}
    level = data.get("level")

    if level is None:
        return jsonify({"error": "level is required"}), 400
    try:
        level = int(level)
    except (TypeError, ValueError):
        return jsonify({"error": "level must be a number"}), 400
    if not (0 <= level <= 100):
        return jsonify({"error": "level must be 0-100"}), 400

    # Best-effort hardware call. Wrapped in try/except so a card with
    # no mixer (like this Pi's VoiceHAT) doesn't crash the request -
    # it just won't actually change volume until the playback-layer
    # fix is wired in.
    try:
        result = subprocess.run(
            ["amixer", "set", "PCM", f"{level}%"],
            check=False,
            capture_output=True,
            text=True,
        )
        print("amixer stdout:", result.stdout.strip())
        print("amixer stderr:", result.stderr.strip())
    except Exception as e:
        print("amixer call failed:", e)

    _state["volume"] = level
    return jsonify({"success": True, "volume": _state["volume"]})


@app.route("/robot/display", methods=["GET"])
def get_display():
    return jsonify({"display": _state["display"]})


@app.route("/robot/display", methods=["POST"])
def set_display():
    data = request.get_json(force=True) or {}
    screen = data.get("screen")

    if not screen:
        return jsonify({"error": "screen is required"}), 400

    # TODO: replace with real LCD driver call once hardware/library
    # is confirmed, e.g.:
    #   lcd.clear(); lcd.show_image(f"/screens/{screen}.png")
    _state["display"] = screen

    return jsonify({"success": True, "display": _state["display"]})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=6000)


