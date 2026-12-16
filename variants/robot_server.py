"""
robot_server.py
----------------
Runs ON Pi-2 (the robot). Exposes an HTTP endpoint that actually
changes the speaker volume using amixer.
"""

from flask import Flask, request, jsonify
import subprocess

app = Flask(__name__)

_state = {"volume": 70}


@app.route("/robot/volume", methods=["GET"])
def get_volume():
    return jsonify({"volume": _state["volume"]})


@app.route("/robot/volume", methods=["POST"])
def set_volume():
    data = request.get_json(force=True) or {}
    level = data.get("level")
    if level is None or not (0 <= int(level) <= 100):
        return jsonify({"error": "level must be 0-100"}), 400

    level = int(level)
    subprocess.run(["amixer", "set", "PCM", f"{level}%"], check=False)
    _state["volume"] = level
    return jsonify({"success": True, "volume": level})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=6000)
