import io
import json
import logging
import mimetypes
import threading
import zipfile
from datetime import UTC, datetime

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import ValidationError
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import Session

from doctool import library
from doctool.config import Settings
from doctool.db import Document, Task, TaskFile, Version
from doctool.deps import get_blobs, get_db, get_owner, get_settings
from doctool.http import content_disposition
from doctool.pdfio import InvalidPdf
from doctool.routers.library import get_version_or_404, read_upload
from doctool.schemas import ProcessBody, TaskCreate, TaskOut, ToolOut
from doctool.storage import BlobStore
from doctool.tools.base import Tool, ToolError, ToolInput, redact, registry, secret_fields
from doctool.tools.imageutil import InputError
from doctool.tools.officebase import OfficeTool, accepted_extensions

log = logging.getLogger("doctool")
router = APIRouter(prefix="/api/v1", tags=["tasks"])

# Decoding big pictures is memory/CPU heavy. At most `image_concurrency` image-tool runs execute
# at once (the others wait their turn); PDF tools and imagepdf are not throttled. Process-wide
# (sync endpoints run in a thread pool), sized from the environment at import time.
_IMAGE_TOOL_IDS = frozenset(
    {"imageclean", "imagecompress", "imageconvert", "imagecrop", "imageresize"}
)
# PDF -> Office tools parse and render hostile PDFs in this process: same bounded lanes.
_SLOTTED_TOOL_IDS = _IMAGE_TOOL_IDS | {"imagepdf", "pdf2word", "pdf2excel", "pdf2ppt"}
_IMAGE_SLOTS = threading.BoundedSemaphore(Settings.from_env().image_concurrency)


def _too_many(settings: Settings) -> HTTPException:
    n = settings.image_max_files
    return HTTPException(
        422,
        detail={
            "state": "too_many_files",
            "message": f"Select at most {n} images at once.",
        },
    )


def get_secrets(request: Request) -> dict[str, dict]:
    """Secret params (passwords) live in memory only, keyed by task id. Never persisted."""
    return request.app.state.secrets


def get_task_or_404(db: Session, task_id: str, owner: str) -> Task:
    task = db.get(Task, task_id)
    if not task or task.owner != owner:
        raise HTTPException(404, "task not found")
    return task


def get_tool_or_404(tool_id: str) -> Tool:
    tool = registry.get(tool_id)
    if not tool:
        raise HTTPException(404, f"unknown tool '{tool_id}'")
    return tool


def validate_params(tool: Tool, params: dict):
    try:
        return tool.Params.model_validate(params)
    except ValidationError as exc:
        raise HTTPException(
            422, detail=json.loads(exc.json(include_url=False, include_context=False))
        ) from exc


@router.get("/tools", response_model=list[ToolOut])
def list_tools(settings: Settings = Depends(get_settings)):
    return [
        ToolOut(
            id=t.id,
            title=t.title,
            group=t.group,
            description=t.description,
            accepts=t.accepts,
            min_files=t.min_files,
            max_files=t.max_files,
            params_schema=t.params_schema(),
            available=t.available(),
            requires=list(t.requires),
            extensions=list(accepted_extensions(t.extensions, settings.visitor_libraries)),
        )
        for t in registry.all()
    ]


@router.post("/tasks", response_model=TaskOut, status_code=201)
def create_task(
    body: TaskCreate,
    db: Session = Depends(get_db),
    secrets: dict = Depends(get_secrets),
    owner: str = Depends(get_owner),
):
    tool = get_tool_or_404(body.tool)
    params = validate_params(tool, body.params)
    task = Task(tool=tool.id, params=redact(params), state="waiting", owner=owner)
    db.add(task)
    db.commit()
    held = {k: body.params[k] for k in secret_fields(tool.Params) if k in body.params}
    if held:
        secrets[task.id] = held
    return task


def task_out(task: Task, blobs: BlobStore) -> TaskOut:
    out = TaskOut.model_validate(task)
    for f in out.files:
        if f.sha256:
            f.size = blobs.size(f.sha256)
    return out


@router.get("/tasks/{task_id}", response_model=TaskOut)
def get_task(
    task_id: str,
    db: Session = Depends(get_db),
    blobs: BlobStore = Depends(get_blobs),
    owner: str = Depends(get_owner),
):
    return task_out(get_task_or_404(db, task_id, owner), blobs)


@router.post("/tasks/{task_id}/files", response_model=TaskOut, status_code=201)
async def add_task_file(
    task_id: str,
    file: UploadFile | None = File(None),
    version_id: str | None = Form(None),
    db: Session = Depends(get_db),
    blobs: BlobStore = Depends(get_blobs),
    settings: Settings = Depends(get_settings),
    owner: str = Depends(get_owner),
):
    task = get_task_or_404(db, task_id, owner)
    if task.state != "waiting":
        raise HTTPException(409, "task is not waiting for files")
    tool = get_tool_or_404(task.tool)
    position = len([f for f in task.files if f.role == "in"])
    if tool.id in _IMAGE_TOOL_IDS and position >= settings.image_max_files:
        raise _too_many(settings)
    if version_id:
        version = get_version_or_404(db, blobs, version_id, owner)
        tf = TaskFile(
            role="in",
            position=position,
            version_id=version.id,
            filename=version.filename,
            sha256=version.sha256,
        )
    elif file is not None:
        data = await read_upload(file, settings)
        try:
            if isinstance(tool, OfficeTool):
                tool.check_upload(file.filename or "input", data, settings.visitor_libraries)
            else:
                tool.check_upload(file.filename or "input", data)
        except InputError as exc:
            raise HTTPException(
                422, detail={"state": exc.state, "message": str(exc)}
            ) from exc
        except (InvalidPdf, ValueError) as exc:
            # Library messages can carry internals (object reprs): log them, answer plainly.
            log.info("upload rejected for %s: %s", tool.id, exc)
            if not isinstance(exc, InvalidPdf):  # a tool's own check: its message is ours
                detail = {"state": "not_image" if "image" in str(exc) else "damaged",
                          "message": str(exc)}
            elif str(exc) == "not a PDF file":
                detail = {"state": "not_pdf", "message": "This file is not a PDF."}
            else:
                detail = {"state": "damaged", "message": "The file is damaged or not supported."}
            raise HTTPException(422, detail=detail) from exc
        tf = TaskFile(
            role="in",
            position=position,
            filename=library.safe_filename(file.filename or "input", "input"),
            sha256=blobs.put(data),
        )
    else:
        raise HTTPException(422, "provide a file or a version_id")
    task.files.append(tf)
    db.commit()
    return task_out(task, blobs)


@router.post("/tasks/{task_id}/process")
def process_task(
    task_id: str,
    body: ProcessBody | None = None,
    debug: bool = Query(False),
    db: Session = Depends(get_db),
    blobs: BlobStore = Depends(get_blobs),
    secrets: dict = Depends(get_secrets),
    settings: Settings = Depends(get_settings),
    owner: str = Depends(get_owner),
):
    body = body or ProcessBody()
    task = get_task_or_404(db, task_id, owner)
    if task.state != "waiting":
        raise HTTPException(409, f"task is {task.state}")
    tool = get_tool_or_404(task.tool)
    raw = {k: v for k, v in task.params.items() if k not in secret_fields(tool.Params)}
    raw.update(secrets.get(task.id, {}))
    params = validate_params(tool, raw)
    ins = [f for f in task.files if f.role == "in"]
    if tool.id in _IMAGE_TOOL_IDS and len(ins) > settings.image_max_files:
        raise _too_many(settings)
    if len(ins) < tool.min_files or (tool.max_files is not None and len(ins) > tool.max_files):
        raise HTTPException(
            422, f"{tool.id} needs {tool.min_files}..{tool.max_files or 'n'} files, got {len(ins)}"
        )
    if debug:
        return {
            "task": task.id,
            "tool": tool.id,
            "params": redact(params),
            "files": [f.filename for f in ins],
        }

    # Take an image slot first (short wait), before touching the task or reading blobs, so a
    # busy server answers 503 instead of parking a shared worker thread.
    slotted = tool.id in _SLOTTED_TOOL_IDS
    if slotted and not _IMAGE_SLOTS.acquire(timeout=settings.image_slot_wait_seconds):
        raise HTTPException(
            503,
            detail={
                "state": "busy",
                "message": "The server is busy. Try again in a moment.",
                "retryable": True,
            },
        )
    if slotted:
        try:
            db.refresh(task)  # another request may have taken this task while we waited
        except InvalidRequestError as exc:  # the task was deleted while we waited for the slot
            _IMAGE_SLOTS.release()
            raise HTTPException(404, "task not found") from exc
        except Exception:
            _IMAGE_SLOTS.release()
            raise
        if task.state != "waiting":
            _IMAGE_SLOTS.release()
            raise HTTPException(409, "task is not waiting")
    try:
        inputs = [
            ToolInput(f.filename, blobs.read(f.sha256), body.passwords.get(f.id)) for f in ins
        ]
        task.state = "processing"
        db.commit()
        outputs = tool.run(inputs, params)
    except ToolError as exc:
        task.state = "waiting" if exc.retryable else "error"
        task.error = exc.message
        if not exc.retryable:
            task.finished_at = datetime.now(UTC)
            secrets.pop(task.id, None)
        if exc.state == "busy":  # a transient lane is taken: nothing is wrong with the files
            db.commit()
            raise HTTPException(
                503,
                detail={"state": "busy", "message": exc.message, "retryable": True},
            ) from exc
        for f in ins:
            f.state = exc.state
        db.commit()
        detail = {"type": "ProcessingError", "state": exc.state, "message": exc.message}
        if exc.file is not None:
            detail["file"] = exc.file
        raise HTTPException(400, detail=detail) from exc
    except Exception as exc:
        log.exception("tool %s crashed", tool.id)
        task.state, task.error = "error", "internal error"
        secrets.pop(task.id, None)
        db.commit()
        raise HTTPException(500, "internal error while processing") from exc
    finally:
        if slotted:
            _IMAGE_SLOTS.release()

    try:
        _store_outputs(db, blobs, task, ins, outputs, params, body.save_to_library)
    except InvalidPdf as exc:
        db.rollback()
        task = get_task_or_404(db, task_id, owner)
        task.state, task.error = "error", "tool produced an invalid PDF"
        secrets.pop(task.id, None)
        db.commit()
        raise HTTPException(500, "tool produced an invalid PDF") from exc
    secrets.pop(task.id, None)
    task.state = "success"
    task.error = None
    task.warnings = [w for out in outputs for w in out.warnings]
    task.finished_at = datetime.now(UTC)
    db.commit()
    return task_out(task, blobs)


def _store_outputs(db, blobs, task, ins, outputs, params, save_to_library):
    history = {**redact(params), "_sources": [f.version_id for f in ins if f.version_id]}
    single_source = ins[0] if len(ins) == 1 and ins[0].version_id else None
    for i, out in enumerate(outputs):
        sha = blobs.put(out.data)
        tf = TaskFile(
            role="out", position=i, filename=library.safe_filename(out.name, "output"), sha256=sha
        )
        is_pdf = out.data.lstrip()[:5] == b"%PDF-"
        if save_to_library and is_pdf:
            # The source can be deleted or expire while the tool runs: save a new document then.
            parent = db.get(Version, single_source.version_id) if single_source else None
            if parent and len(outputs) == 1:
                doc = db.get(Document, parent.document_id)
                version = library.add_version(
                    db, blobs, doc, out.data, out.name, parent, task.tool, history
                )
            else:
                doc = Document(name=tf.filename, tags=[], owner=task.owner)
                db.add(doc)
                db.flush()
                version = library.add_version(
                    db, blobs, doc, out.data, out.name, None, task.tool, history
                )
            tf.version_id = version.id
        task.files.append(tf)
    db.flush()


@router.get("/tasks/{task_id}/download")
def download_task(
    task_id: str,
    db: Session = Depends(get_db),
    blobs: BlobStore = Depends(get_blobs),
    owner: str = Depends(get_owner),
):
    task = get_task_or_404(db, task_id, owner)
    outs = [f for f in task.files if f.role == "out"]
    if task.state != "success" or not outs:
        raise HTTPException(409, "task has no output yet")
    if len(outs) == 1:
        f = outs[0]
        media = mimetypes.guess_type(f.filename)[0] or "application/octet-stream"
        return Response(
            blobs.read(f.sha256),
            media_type=media,
            headers={"Content-Disposition": content_disposition(f.filename)},
        )
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in outs:
            name, n = f.filename, 1
            while name in used:
                n += 1
                name = f"{n}_{f.filename}"
            used.add(name)
            zf.writestr(name, blobs.read(f.sha256))
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition("output.zip")},
    )


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(
    task_id: str,
    db: Session = Depends(get_db),
    blobs: BlobStore = Depends(get_blobs),
    secrets: dict = Depends(get_secrets),
    owner: str = Depends(get_owner),
):
    task = get_task_or_404(db, task_id, owner)
    shas = {f.sha256 for f in task.files}
    db.delete(task)
    db.commit()
    secrets.pop(task_id, None)
    for sha in shas:
        library.gc_blob(db, blobs, sha)
    return Response(status_code=204)
