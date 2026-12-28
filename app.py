"""Kārya Executive — Professional Task Agent & Focus OS (Track 05 · :8005)."""

from __future__ import annotations

import io
import json
import os
import re
import time
from pathlib import Path
from typing import Any, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sarvamai import SarvamAI

import database as db

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"

ALLOWED_TOOLS = {
    "draft_email": "Draft Email",
    "create_checklist": "Execution Checklist",
    "build_schedule": "Time-Blocked Schedule",
    "meeting_brief": "Executive Meeting Brief",
    "action_plan": "Structured Action Plan",
}

_TOOL_PARAM_SCHEMA = {
    "type": "object",
    "properties": {
        "task_title": {"type": "string", "description": "Short imperative task title (max 8 words)"},
        "starter_step": {"type": "string", "description": "Single concrete 90-second first action to beat procrastination"},
        "estimate_min": {"type": "integer", "description": "Realistic time estimate in minutes (5-240)"},
        "subtasks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "3 to 5 concise, actionable subtasks",
        },
        "artifact_title": {"type": "string", "description": "Clean executive deliverable title"},
        "artifact_content": {"type": "string", "description": "Ready-to-use professional deliverable text"},
    },
    "required": ["task_title", "starter_step", "estimate_min", "subtasks", "artifact_title", "artifact_content"],
}

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": f"Generate a {label} deliverable and decompose the goal into an actionable task.",
            "parameters": _TOOL_PARAM_SCHEMA,
        },
    }
    for name, label in ALLOWED_TOOLS.items()
]

V4_SPEAKER_MAP = {
    "shubh": "shubh_en_narration",
    "ishita": "ishita_en_customer",
    "simran": "simran_en_conversation",
    "ratan": "shubh_enhi_ads",
}


def _load_env(path: Path) -> None:
    if not path.is_file():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip():
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_env(APP_DIR / ".env")
_load_env(APP_DIR.parent / ".env")
db.init_db()


def _get_key() -> Optional[str]:
    return os.environ.get("SARVAM_API_KEY", "").strip() or None


def _client() -> SarvamAI:
    key = _get_key()
    if not key:
        raise RuntimeError("SARVAM_API_KEY is not configured.")
    return SarvamAI(api_subscription_key=key)


def _safe_err(exc: Exception) -> str:
    msg = str(exc).strip() or exc.__class__.__name__
    key = _get_key()
    if key and key in msg:
        msg = msg.replace(key, "[REDACTED]")
    msg = re.sub(r"sk_[A-Za-z0-9_]{8,}", "[REDACTED]", msg)
    msg = re.sub(r"\s+", " ", msg)
    return msg[:240] + "..." if len(msg) > 243 else msg


def _extract_text(resp: Any) -> str:
    choices = getattr(resp, "choices", None) or []
    if not choices:
        return ""
    content = getattr(getattr(choices[0], "message", None), "content", "") or ""
    text = str(content).strip()
    return re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()


def _parse_json(raw: str) -> Optional[dict[str, Any]]:
    if not raw:
        return None
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if m:
        cleaned = m.group(1).strip()
    try:
        d = json.loads(cleaned)
        if isinstance(d, dict):
            return d
    except json.JSONDecodeError:
        pass
    a, b = cleaned.find("{"), cleaned.rfind("}")
    if a != -1 and b > a:
        try:
            d = json.loads(cleaned[a : b + 1])
            if isinstance(d, dict):
                return d
        except json.JSONDecodeError:
            pass
    return None


def _dump(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    if isinstance(obj, dict):
        return {k: _dump(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_dump(i) for i in obj]
    return obj


def _prism_triage(task_text: str, deadline_hint: str = "") -> dict[str, Any]:
    state = f"Task: {task_text}\nDeadline / Context: {deadline_hint or 'Not specified'}"
    try:
        resp = _client().decisions.create(
            model="sarvam-prism",
            state=state,
            questions={
                "quadrant": {
                    "type": "choice",
                    "instructions": "Classify this work item into the best Eisenhower quadrant.",
                    "criteria": {
                        "do_now": "Urgent and high impact — execute today",
                        "schedule": "Important, not urgent — block focused calendar time",
                        "delegate": "Urgent, lower strategic leverage — hand off or automate",
                        "drop": "Low urgency and low impact — defer or eliminate",
                    },
                },
                "procrastination_risk": {
                    "type": "noul",
                    "instructions": "Is this task vague, high-friction, or likely to be procrastinated?",
                    "criteria": {
                        "true": "Ambiguous, intimidating, or multi-step without a clear starting action",
                        "false": "Clear, quick, and straightforward to start immediately",
                    },
                },
                "recommended_energy": {
                    "type": "choice",
                    "instructions": "What cognitive energy level does this task require?",
                    "criteria": {
                        "high": "Deep analytical, creative, or high-stakes writing work",
                        "medium": "Structured execution, coordination, or routine reviews",
                        "low": "Quick admin, formatting, or mechanical follow-ups",
                    },
                },
            },
        )
        ans = _dump(getattr(resp, "answers", None)) or {}
        q = ans.get("quadrant") or {}
        probs = q.get("probabilities") or q.get("distribution") or {}
        quad = str(q.get("answer") or q.get("value") or "do_now")
        if quad not in ("do_now", "schedule", "delegate", "drop"):
            quad = "do_now"
        top_prob = float(probs.get(quad, 0.78)) if isinstance(probs, dict) else 0.78
        e_ans = ans.get("recommended_energy") or {}
        energy = str(e_ans.get("answer") or e_ans.get("value") or "medium")
        if energy not in ("high", "medium", "low"):
            energy = "medium"
        return {
            "quadrant": quad,
            "probability": round(top_prob, 3),
            "probabilities": probs if isinstance(probs, dict) else {quad: top_prob},
            "procrastination_risk": ans.get("procrastination_risk", {}),
            "recommended_energy": energy,
            "source": "sarvam-prism",
        }
    except Exception as exc:
        # Clean deterministic fallback using Sarvam 105B JSON mode
        try:
            c_resp = _client().chat.completions(
                model="sarvam-105b-conversations",
                messages=[
                    {"role": "system", "content": 'Return ONLY JSON: {"quadrant":"do_now|schedule|delegate|drop","probability":0.82,"recommended_energy":"high|medium|low","reason":"short"}'},
                    {"role": "user", "content": state},
                ],
                temperature=0.2,
                max_tokens=220,
                response_format={"type": "json_object"},
            )
            p = _parse_json(_extract_text(c_resp)) or {}
            quad = str(p.get("quadrant", "do_now"))
            if quad not in ("do_now", "schedule", "delegate", "drop"):
                quad = "do_now"
            energy = str(p.get("recommended_energy", "medium"))
            if energy not in ("high", "medium", "low"):
                energy = "medium"
            prob = max(0.35, min(0.96, float(p.get("probability", 0.76))))
            return {
                "quadrant": quad,
                "probability": round(prob, 3),
                "probabilities": {quad: round(prob, 3), "schedule": round(1 - prob, 3)},
                "recommended_energy": energy,
                "source": "sarvam-105b-fallback",
                "note": _safe_err(exc),
            }
        except Exception:
            return {"quadrant": "do_now", "probability": 0.75, "probabilities": {"do_now": 0.75}, "recommended_energy": "medium", "source": "heuristic"}


# ── Models ─────────────────────────────────────────────────────────────────────

class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    notes: str = ""
    quadrant: str = "do_now"
    estimate_min: int = Field(default=25, ge=5, le=480)
    energy: str = "medium"
    due_date: str = ""
    starter_step: str = ""
    subtasks: List[str] = Field(default_factory=list)


class TaskPatch(BaseModel):
    title: Optional[str] = None
    notes: Optional[str] = None
    quadrant: Optional[str] = None
    status: Optional[str] = None
    starter_step: Optional[str] = None
    estimate_min: Optional[int] = Field(default=None, ge=5, le=480)
    energy: Optional[str] = None
    due_date: Optional[str] = None


class SubtaskPatch(BaseModel):
    done: bool


class AgentRunRequest(BaseModel):
    goal: str = Field(..., min_length=3, max_length=2000)
    context: str = Field(default="", max_length=3000)
    preferred_tool: str = Field(default="auto")
    save_task: bool = True


class UnstickRequest(BaseModel):
    task: str = Field(..., min_length=2, max_length=500)


class TriageRequest(BaseModel):
    task: str = Field(..., min_length=2, max_length=600)
    deadline_hint: str = ""


class FocusSessionCreate(BaseModel):
    task_id: Optional[str] = None
    minutes: int = Field(default=25, ge=1, le=240)
    note: str = ""


class DailyPlanRequest(BaseModel):
    start_hour: str = "09:00"
    end_hour: str = "18:00"
    energy_profile: str = "morning_peak"


class BriefingAudioRequest(BaseModel):
    text: str = Field(..., min_length=3, max_length=2000)
    language_code: str = "en-IN"
    speaker: str = "shubh_en_narration"
    pace: float = Field(default=1.02, ge=0.5, le=1.8)


class TranslateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)
    target_language_code: str = "hi-IN"
    source_language_code: str = "auto"
    mode: str = "formal"


# ── App ────────────────────────────────────────────────────────────────────────

app = FastAPI(title="Kārya Executive — Task Agent & Focus OS", version="2.0.0")


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "app": "Kārya Executive",
        "key_configured": bool(_get_key()),
        "products": [
            "Sarvam 105B (Tools + JSON)",
            "Sarvam Prism",
            "Dictate v1 / Saaras v4",
            "Bulbul v4-flash TTS",
            "Mayura Translate + LID",
        ],
        "tools": ALLOWED_TOOLS,
    }


@app.get("/api/overview")
def overview():
    return db.get_overview()


@app.get("/api/tasks")
def get_tasks(status: Optional[str] = None, quadrant: Optional[str] = None):
    return {"tasks": db.list_tasks(status=status, quadrant=quadrant)}


@app.post("/api/tasks")
def add_task(payload: TaskCreate):
    return db.create_task(payload.model_dump())


@app.patch("/api/tasks/{task_id}")
def edit_task(task_id: str, payload: TaskPatch):
    updated = db.update_task(task_id, payload.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Task not found")
    return updated


@app.delete("/api/tasks/{task_id}")
def remove_task(task_id: str):
    if not db.delete_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return {"deleted": True}


@app.patch("/api/subtasks/{sub_id}")
def edit_subtask(sub_id: str, payload: SubtaskPatch):
    res = db.toggle_subtask(sub_id, payload.done)
    if not res:
        raise HTTPException(status_code=404, detail="Subtask not found")
    return res


@app.post("/api/triage")
def triage(payload: TriageRequest):
    return _prism_triage(payload.task, payload.deadline_hint)


@app.post("/api/tasks/{task_id}/triage")
def retriage_task(task_id: str):
    tasks = db.list_tasks()
    target = next((t for t in tasks if t["id"] == task_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Task not found")
    tri = _prism_triage(target["title"], target.get("notes") or target.get("due_date") or "")
    updated = db.update_task(
        task_id,
        {
            "quadrant": tri["quadrant"],
            "priority_prob": tri["probability"],
            "energy": tri.get("recommended_energy", target.get("energy", "medium")),
        },
    )
    return {"task": updated, "triage": tri}


@app.post("/api/unstick")
def unstick(payload: UnstickRequest):
    sys_prompt = (
        "You are an executive performance coach. Break down task inertia with zero fluff. "
        "Respond ONLY with valid JSON:\n"
        '{"starter_step":"Single concrete action taking under 90 seconds","blocker_reframe":"1 crisp sentence","next_step":"What comes right after"}'
    )
    try:
        resp = _client().chat.completions(
            model="sarvam-105b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"I'm postponing this task: {payload.task}"},
            ],
            temperature=0.3,
            max_tokens=700,
            response_format={"type": "json_object"},
        )
        parsed = _parse_json(_extract_text(resp)) or {}
        return {
            "starter_step": str(parsed.get("starter_step") or f"Open the workspace for '{payload.task}' and write the first bullet."),
            "blocker_reframe": str(parsed.get("blocker_reframe") or "Clarity arrives after starting, not before."),
            "next_step": str(parsed.get("next_step") or "Work for 10 focused minutes before evaluating quality."),
        }
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": "Failed to generate starter step.", "detail": _safe_err(exc)})


@app.post("/api/agent-run")
def agent_run(payload: AgentRunRequest):
    t0 = time.perf_counter()
    trace: List[dict[str, Any]] = []

    # Step 1: Optional language detection for multilingual awareness
    lang_code = "en-IN"
    try:
        lid = _client().text.identify_language(input=payload.goal[:950])
        lang_code = str(getattr(lid, "language_code", None) or "en-IN")
        if lang_code != "en-IN":
            trace.append({"step": "LANG_ID", "detail": f"Detected {lang_code} via Sarvam Text-LID"})
    except Exception:
        pass

    # Step 2: Prism triage (quadrant, procrastination risk, cognitive energy)
    tri = _prism_triage(payload.goal, payload.context)
    risk_val = (tri.get("procrastination_risk") or {}).get("answer")
    risk_note = " · high inertia risk" if str(risk_val).lower() == "true" else ""
    trace.append({
        "step": "PRISM_TRIAGE",
        "detail": f"Quadrant: {tri['quadrant']} ({round(tri['probability']*100)}% conf · energy={tri.get('recommended_energy', 'medium')}{risk_note}) via {tri['source']}",
    })

    # Step 3: Sarvam 105B native function calling + structured deliverable
    tool_hint = payload.preferred_tool if payload.preferred_tool in ALLOWED_TOOLS else "auto"
    sys_prompt = (
        "You are Kārya Executive, a sharp, concise AI chief of staff. "
        "Decompose the user's goal and call the single best executive tool to produce a crisp, immediately usable deliverable. "
        "Always populate every tool parameter cleanly with realistic, actionable content."
    )
    user_prompt = (
        f"Goal: {payload.goal}\n"
        f"Context: {payload.context or 'None'}\n"
        f"Prism Triage: quadrant={tri['quadrant']}, energy={tri.get('recommended_energy', 'medium')}\n"
        f"Preferred tool: {tool_hint}"
    )
    tool_choice: Any = (
        {"type": "function", "function": {"name": tool_hint}}
        if tool_hint != "auto"
        else "required"
    )

    parsed: dict[str, Any] = {}
    tool_used = tool_hint if tool_hint != "auto" else "action_plan"
    model_used = "sarvam-105b"
    raw = ""

    try:
        resp = _client().chat.completions(
            model="sarvam-105b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            tools=AGENT_TOOLS,
            tool_choice=tool_choice,
            temperature=0.3,
            max_tokens=2000,
        )
        choices = getattr(resp, "choices", None) or []
        msg = getattr(choices[0], "message", None) if choices else None
        tcalls = getattr(msg, "tool_calls", None) or []
        if tcalls:
            fn = getattr(tcalls[0], "function", None)
            fn_name = str(getattr(fn, "name", "") or "")
            if fn_name in ALLOWED_TOOLS:
                tool_used = fn_name
            args_raw = getattr(fn, "arguments", "") or "{}"
            parsed = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
            trace.append({"step": "TOOL_CALL", "detail": f"Sarvam 105B invoked `{tool_used}` natively"})
        else:
            raw = _extract_text(resp)
            parsed = _parse_json(raw) or {}
    except Exception:
        # Resilient fallback to sarvam-105b-conversations JSON mode
        try:
            model_used = "sarvam-105b-conversations"
            fb_sys = (
                sys_prompt
                + " Respond ONLY with JSON: "
                + '{"tool_used":"draft_email|create_checklist|build_schedule|meeting_brief|action_plan","task_title":"...","starter_step":"...","estimate_min":25,"subtasks":["..."],"artifact_title":"...","artifact_content":"..."}'
            )
            resp = _client().chat.completions(
                model=model_used,
                messages=[{"role": "system", "content": fb_sys}, {"role": "user", "content": user_prompt}],
                temperature=0.3,
                max_tokens=1600,
                response_format={"type": "json_object"},
            )
            raw = _extract_text(resp)
            parsed = _parse_json(raw) or {}
            if str(parsed.get("tool_used") or "") in ALLOWED_TOOLS:
                tool_used = str(parsed["tool_used"])
        except Exception as exc:
            return JSONResponse(status_code=502, content={"error": "Sarvam agent execution failed.", "detail": _safe_err(exc)})

    if tool_used not in ALLOWED_TOOLS:
        tool_used = "action_plan"
    task_title = str(parsed.get("task_title") or payload.goal[:64]).strip()
    starter = str(parsed.get("starter_step") or "Open your document and outline the first 3 points.").strip()
    subtasks = [str(s).strip() for s in (parsed.get("subtasks") or []) if str(s).strip()][:6]
    art_title = str(parsed.get("artifact_title") or f"{ALLOWED_TOOLS[tool_used]}: {task_title}").strip()
    art_content = str(parsed.get("artifact_content") or raw or "Artifact ready.").strip()
    try:
        estimate = max(5, min(240, int(parsed.get("estimate_min") or 25)))
    except (TypeError, ValueError):
        estimate = 25

    trace.append({"step": "DECOMPOSE", "detail": f"{model_used} → {len(subtasks)} subtasks · est. {estimate} min · starter ready"})

    created_task = None
    if payload.save_task:
        created_task = db.create_task({
            "title": task_title,
            "notes": payload.context or payload.goal,
            "quadrant": tri["quadrant"],
            "priority_prob": tri["probability"],
            "starter_step": starter,
            "estimate_min": estimate,
            "energy": tri.get("recommended_energy") or ("high" if estimate >= 45 else "medium"),
            "subtasks": subtasks,
        })
        trace.append({"step": "PERSIST", "detail": f"Saved task & artifact to SQLite ({created_task['id']})."})

    latency_ms = int((time.perf_counter() - t0) * 1000)
    run = db.save_agent_run(
        goal=payload.goal,
        tool_used=tool_used,
        trace=trace,
        artifact_title=art_title,
        artifact_content=art_content,
        latency_ms=latency_ms,
        task_id=created_task["id"] if created_task else None,
    )
    return {
        **run,
        "triage": tri,
        "task": created_task,
        "starter_step": starter,
        "subtasks": subtasks,
        "language_code": lang_code,
    }


@app.get("/api/runs")
def get_runs():
    return {"runs": db.list_runs(30)}


@app.delete("/api/runs/{run_id}")
def remove_run(run_id: str):
    if not db.delete_run(run_id):
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"deleted": True}


@app.post("/api/dictate")
async def dictate(
    file: UploadFile = File(...),
    language_code: str = Form("auto"),
    mode: str = Form("codemix"),
):
    data = await file.read()
    if not data:
        return JSONResponse(status_code=400, content={"error": "Empty audio file."})
    if len(data) > 10 * 1024 * 1024:
        return JSONResponse(status_code=413, content={"error": "Audio exceeds 10 MB limit."})
    fname = file.filename or "dictation.webm"
    ctype = file.content_type or "audio/webm"
    lang = (language_code or "auto").strip()
    dictate_mode = mode if mode in ("transcribe", "verbatim", "translit", "codemix") else "codemix"
    try:
        client = _client()
        try:
            resp = client.dictate.transcribe(
                file=(fname, io.BytesIO(data), ctype),
                language_code=lang,
                mode=dictate_mode,
                style={"preset": "clean"},
                vocabulary=[
                    {"word": "Kārya", "sounds_like": ["karya", "karia"], "description": "App name"},
                    {"word": "Sarvam", "sounds_like": ["sarvam", "sarwam"], "description": "AI platform"},
                    {"word": "FastAPI", "sounds_like": ["fast api"], "description": "Web framework"},
                ],
            )
            cleaned = str(getattr(resp, "text", None) or getattr(resp, "transcript", "") or "").strip()
            raw_transcript = str(getattr(resp, "transcript", "") or cleaned).strip()
            corrections = _dump(getattr(resp, "corrections", None)) or []
            return {
                "transcript": cleaned,
                "raw_transcript": raw_transcript,
                "corrections": len(corrections) if isinstance(corrections, list) else 0,
                "model": "dictate-v1",
            }
        except Exception:
            saaras_lang = "unknown" if lang == "auto" else lang
            resp = client.speech_to_text.transcribe(
                file=(fname, io.BytesIO(data), ctype),
                model="saaras:v4",
                mode=dictate_mode,
                language_code=saaras_lang,
            )
            transcript = str(getattr(resp, "transcript", "") or "").strip()
            return {
                "transcript": transcript,
                "raw_transcript": transcript,
                "corrections": 0,
                "model": "saaras:v4",
                "detected_language": getattr(resp, "language_code", None),
            }
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": "Voice transcription failed.", "detail": _safe_err(exc)})


@app.post("/api/daily-plan")
def daily_plan(payload: DailyPlanRequest):
    open_tasks = db.list_tasks(status="open")
    if not open_tasks:
        return {"blocks": [], "summary": "No open tasks to schedule."}
    listing = "\n".join(
        f"- {t['title']} ({t['quadrant']}, {t['estimate_min']}m, energy={t['energy']})"
        for t in open_tasks[:12]
    )
    sys_prompt = (
        f"Build a realistic chronological work schedule between {payload.start_hour} and {payload.end_hour} "
        f"(energy profile: {payload.energy_profile}). Match high-energy tasks to peak hours and include short breaks. "
        "Respond ONLY with valid JSON:\n"
        '{"summary":"1-line day thesis","blocks":[{"time":"09:00–09:45","title":"...","type":"deep|shallow|break","note":"..."}]}'
    )
    try:
        resp = _client().chat.completions(
            model="sarvam-105b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"Open tasks:\n{listing}"},
            ],
            temperature=0.3,
            max_tokens=1500,
            response_format={"type": "json_object"},
        )
        parsed = _parse_json(_extract_text(resp)) or {}
        return {
            "summary": str(parsed.get("summary") or "Balanced deep-work day plan."),
            "blocks": (parsed.get("blocks") or [])[:14],
        }
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": "Day planner failed.", "detail": _safe_err(exc)})


@app.post("/api/sessions")
def create_session(payload: FocusSessionCreate):
    return db.log_focus_session(payload.minutes, payload.task_id, payload.note)


@app.post("/api/briefing-audio")
def briefing_audio(payload: BriefingAudioRequest):
    text = payload.text.strip()[:1800]
    lang = payload.language_code.strip() or "en-IN"
    raw_speaker = payload.speaker.strip().lower() or "shubh_en_narration"
    v4_speaker = V4_SPEAKER_MAP.get(raw_speaker, raw_speaker)
    cache_id = f"v4|{v4_speaker}|{payload.pace}"
    cached = db.get_cached_audio(text, lang, cache_id)
    if cached:
        return {"audio_base64": cached, "format": "mp3", "model": "bulbul:v4-flash", "cache_hit": True}
    try:
        client = _client()
        try:
            resp = client.text_to_speech.convert(
                text=text,
                language_code=lang,
                speaker=v4_speaker,
                model="bulbul:v4-flash",
                pace=payload.pace,
                enable_preprocessing=True,
                output_audio_codec="mp3",
            )
            audios = getattr(resp, "audios", None) or []
            if not audios:
                raise RuntimeError("No audio returned from bulbul:v4-flash.")
            db.put_cached_audio(text, lang, cache_id, audios[0])
            return {"audio_base64": audios[0], "format": "mp3", "model": "bulbul:v4-flash", "cache_hit": False}
        except Exception:
            v3_speaker = raw_speaker if "_" not in raw_speaker else raw_speaker.split("_")[0]
            if v3_speaker not in ("shubh", "priya", "ishita", "simran", "ratan", "aditya"):
                v3_speaker = "shubh"
            resp = client.text_to_speech.convert(
                text=text[:1200],
                language_code=lang,
                speaker=v3_speaker,
                model="bulbul:v3",
                pace=payload.pace,
                enable_preprocessing=True,
                output_audio_codec="wav",
            )
            audios = getattr(resp, "audios", None) or []
            if not audios:
                raise RuntimeError("No audio returned.")
            return {"audio_base64": audios[0], "format": "wav", "model": "bulbul:v3", "cache_hit": False}
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": "TTS briefing failed.", "detail": _safe_err(exc)})


@app.post("/api/translate")
def translate_text(payload: TranslateRequest):
    text = payload.text.strip()
    if not text:
        return {"translated_text": "", "source_language_code": payload.source_language_code}

    # Chunk cleanly <= 900 chars for mayura:v1 limit (1000 chars)
    chunks: List[str] = []
    cur = ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > 900:
            if cur:
                chunks.append(cur)
            cur = line[:900]
        else:
            cur += line
    if cur:
        chunks.append(cur)

    mayura_langs = {"en-IN", "hi-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}
    use_mayura = payload.target_language_code in mayura_langs and (
        payload.source_language_code == "auto" or payload.source_language_code in mayura_langs
    )
    model = "mayura:v1" if use_mayura else "sarvam-translate:v1"
    src_lang = payload.source_language_code
    if not use_mayura and src_lang == "auto":
        try:
            lid = _client().text.identify_language(input=text[:950])
            src_lang = str(getattr(lid, "language_code", None) or "en-IN")
        except Exception:
            src_lang = "en-IN"

    try:
        client = _client()
        out_parts: List[str] = []
        detected_src = src_lang
        for chunk in chunks:
            kwargs: dict[str, Any] = {
                "input": chunk,
                "source_language_code": src_lang,
                "target_language_code": payload.target_language_code,
                "model": model,
            }
            if use_mayura:
                kwargs["mode"] = payload.mode if payload.mode in ("formal", "modern-colloquial", "classic-colloquial", "code-mixed") else "formal"
            resp = client.text.translate(**kwargs)
            out_parts.append(str(getattr(resp, "translated_text", "") or ""))
            if getattr(resp, "source_language_code", None):
                detected_src = str(resp.source_language_code)
        return {
            "translated_text": "".join(out_parts),
            "source_language_code": detected_src,
            "target_language_code": payload.target_language_code,
            "model": model,
        }
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": "Translation failed.", "detail": _safe_err(exc)})


@app.get("/api/analytics")
def analytics():
    return db.get_analytics()


@app.get("/api/search")
def search(q: str, limit: int = 12):
    return {"query": q, "results": db.search_exec(q, min(limit, 30))}


@app.get("/api/export/markdown")
def export_md():
    return PlainTextResponse(
        content=db.export_markdown(),
        headers={"Content-Disposition": 'attachment; filename="karya-executive-export.md"'},
    )


@app.get("/api/export/json")
def export_json():
    return JSONResponse(content={"overview": db.get_overview(), "analytics": db.get_analytics()})


@app.get("/favicon.ico")
def favicon():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"><rect x="2" y="2" width="20" height="20" rx="6" fill="#4F46E5"/><path d="M7.5 12.5L10.5 15.5L16.5 9" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    return Response(content=svg, media_type="image/svg+xml")


@app.middleware("http")
async def no_stale_html_cache(request, call_next):
    response = await call_next(request)
    if request.url.path in ("/", "/index.html") or request.url.path.endswith((".css", ".js")):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


from invention import router as invention_router
app.include_router(invention_router)

if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8005)
