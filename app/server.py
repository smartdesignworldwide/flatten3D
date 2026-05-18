"""
server.py

Flask web server for the flatten3d service.

Workflow:
  1. User uploads a .step/.stp file via the browser.
  2. Server processes it with StepFlattener and stores the result under a UUID job dir.
  3. A download button is shown; the file is streamed to the browser.
  4. The job directory is deleted after the download completes.
"""

import os
import shutil
import tempfile
import threading
import uuid
from pathlib import Path

from flask import (
    Flask,
    after_this_request,
    render_template,
    request,
    send_file,
)

from step_flattener import StepFlattener

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB

_JOBS_DIR = Path(tempfile.gettempdir()) / "flatten3d_jobs"
_JOBS_DIR.mkdir(parents=True, exist_ok=True)

_ALLOWED_EXTENSIONS = {".step", ".stp"}


def _safe_child(parent: Path, child: Path) -> bool:
    """Return True only if child is inside parent (prevents path traversal)."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/process", methods=["POST"])
def process():
    file = request.files.get("file")
    if not file or not file.filename:
        return render_template("index.html", error="No file selected.")

    suffix = Path(file.filename).suffix.lower()
    if suffix not in _ALLOWED_EXTENSIONS:
        return render_template(
            "index.html", error="Only .step and .stp files are supported."
        )

    job_id = str(uuid.uuid4())
    job_dir = _JOBS_DIR / job_id
    job_dir.mkdir(parents=True)

    stem = Path(file.filename).stem
    input_path = job_dir / file.filename
    output_name = f"{stem}_flattened.step"
    output_path = job_dir / output_name

    file.save(str(input_path))

    try:
        flattener = StepFlattener(str(input_path), str(output_path))
        count = flattener.flatten()
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        return render_template("index.html", error=f"Processing failed: {exc}")

    return render_template(
        "index.html",
        download_ready=True,
        job_id=job_id,
        filename=output_name,
        count=count,
    )


@app.route("/download/<job_id>/<filename>")
def download(job_id: str, filename: str):
    job_dir = _JOBS_DIR / job_id
    file_path = job_dir / filename

    if not file_path.exists() or not file_path.is_file():
        return "File not found.", 404

    if not _safe_child(job_dir, file_path):
        return "Invalid path.", 400

    @after_this_request
    def _cleanup(response):
        def _delete():
            shutil.rmtree(job_dir, ignore_errors=True)

        threading.Thread(target=_delete, daemon=True).start()
        return response

    return send_file(str(file_path), as_attachment=True, download_name=filename)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
