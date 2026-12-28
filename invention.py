"""Track 05 Signature Invention: Friction-Entropy & Zeigarnik Momentum Sequencer."""

from __future__ import annotations

import math
import os
import re
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sarvamai import SarvamAI

import database as db

router = APIRouter(prefix="/api/invention", tags=["invention"])


class SequencerRequest(BaseModel):
    current_energy: str = "medium"


@router.get("/momentum-seq")
def momentum_sequencer(energy: str = "medium") -> dict[str, Any]:
    """Order open tasks to maximize Zeigarnik momentum using Friction × Leverage scoring."""
    tasks = db.list_tasks(status="open")
    energy_cap = {"low": 1.0, "medium": 2.0, "high": 3.0}.get(energy, 2.0)
    energy_map = {"low": 1.0, "medium": 2.0, "high": 3.0}
    quad_w = {"do_now": 1.35, "schedule": 1.05, "delegate": 0.85, "drop": 0.45}

    scored = []
    for t in tasks:
        est = max(5, int(t.get("estimate_min") or 25))
        e_req = energy_map.get(str(t.get("energy") or "medium"), 2.0)
        # Friction entropy grows with estimate & mismatch vs current energy
        friction = round((est / 30.0) * (1.0 + max(0.0, e_req - energy_cap) * 0.55), 2)
        leverage = round(float(t.get("priority_prob") or 0.7) * quad_w.get(t.get("quadrant", "schedule"), 1.0), 2)
        momentum_score = round((leverage / max(0.25, math.sqrt(friction))) * 100.0, 1)
        scored.append({
            "id": t["id"],
            "title": t["title"],
            "quadrant": t["quadrant"],
            "estimate_min": est,
            "energy": t.get("energy", "medium"),
            "friction": friction,
            "leverage": leverage,
            "momentum_score": momentum_score,
            "starter_step": t.get("starter_step", ""),
        })

    scored.sort(key=lambda x: -x["momentum_score"])
    # Build cumulative completion probability curve across the sequence
    curve = []
    cum_p = 0.94
    cum_min = 0
    for idx, item in enumerate(scored[:6], start=1):
        cum_min += item["estimate_min"]
        cum_p = max(0.28, round(cum_p * (0.97 - min(0.18, item["friction"] * 0.04)), 3))
        curve.append({"step": idx, "title": item["title"][:24], "minutes": cum_min, "completion_prob_pct": round(cum_p * 100, 1)})

    return {
        "invention": "Friction-Entropy Momentum Sequencer",
        "current_energy": energy,
        "sequence": scored[:8],
        "curve": curve,
    }


@router.post("/start-script")
def start_script(payload: SequencerRequest) -> dict[str, Any]:
    seq = momentum_sequencer(payload.current_energy)
    top3 = seq["sequence"][:3]
    key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not key or not top3:
        return {**seq, "script": "Start with step 1 for 90 seconds before checking email or chat."}
    try:
        client = SarvamAI(api_subscription_key=key)
        resp = client.chat.completions(
            model="sarvam-105b-conversations",
            messages=[
                {"role": "system", "content": "You are a calm executive coach. Write a crisp 3-sentence launch cue guiding the user straight into task #1, then riding momentum into #2 and #3. Zero fluff."},
                {"role": "user", "content": f"Energy: {payload.current_energy}\nOptimal chain:\n" + "\n".join(f"{i+1}. {t['title']} ({t['estimate_min']}m)" for i, t in enumerate(top3))},
            ],
            temperature=0.35,
            max_tokens=220,
        )
        txt = re.sub(r"<think>[\s\S]*?</think>", "", str(resp.choices[0].message.content or ""), flags=re.I).strip()
        return {**seq, "script": txt}
    except Exception as exc:
        return {**seq, "script": f"Begin with '{top3[0]['title']}' right now.", "error": str(exc)[:140]}
