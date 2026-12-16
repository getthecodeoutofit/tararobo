"""
sync_server.py (runs on Pi2 - the robot)
-----------------------------------------
Tiny Flask endpoint that receives knowledge files pushed from Pi1's
admin panel and rebuilds Pi2's own RAG index (used by llm.py's
ask_llm() via rag_utils.retrieve()) so both Pis stay in sync.

Run this alongside assistant_main.py, e.g. in its own terminal/systemd
service:
    python3 sync_server.py
"""

import os
from flask import Flask, request, jsonify
from werkzeug.utils import secure_filename

import rag_utils as rag

app = Flask(__name__)

SYNC_TOKEN = os.environ["SYNC_TOKEN"]
ALLOWED_EXTENSIONS = {".pdf", ".txt"}


def _check_token(req):
    return req.headers.get("X-Sync-Token") == SYNC_TOKEN


@app.route("/sync/upload", methods=["POST"])
def sync_upload():
    if not _check_token(request):
        return jsonify({"error": "Unauthorized"}), 401

    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    filename = secure_filename(file.filename or "")
    if not filename:
        return jsonify({"error": "Invalid filename"}), 400

    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": "Unsupported file type"}), 400

    os.makedirs(rag.KNOWLEDGE_FOLDER, exist_ok=True)
    save_path = os.path.join(rag.KNOWLEDGE_FOLDER, filename)
    file.save(save_path)

    rag.build_index()  # rebuild Pi2's local RAG index immediately

    return jsonify({
        "success": True,
        "message": f"Pi2 received and re-indexed '{filename}'.",
        "chunk_count": len(rag._chunks),
    })


@app.route("/sync/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=6000, debug=False)