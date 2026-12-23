"""The real Split planner (backend/fx/split.py) and loop bake (backend/fx/loop.py) behind the e2e
mock's /api/fx/split, /api/fx/split/output and /api/fx/loop.

The mock renders the chain itself and sends each request as one JSON line: the route, the
rendered audio (planar float32, base64), its rate and channel count, the request body and the
query's format. The answer is one line each: the route's JSON, or for a loop its binary body in
base64. fxMock.ts runs it in an environment exported from uv.lock (so no package list to keep in
step), leaving out the ML packages it never imports.
"""

from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.fx.loop import layout_for, loop_answer  # noqa: E402
from backend.fx.loop_spec import LoopSpec  # noqa: E402
from backend.fx.split import (  # noqa: E402
    ManualCut,
    PieceName,
    level_envelope,
    outputs_audio,
    plan_json,
)
from backend.fx.split_spec import SplitSpec  # noqa: E402


def _split(audio: Any, sr: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": plan_json(
            level_envelope(audio, sr),
            audio,
            SplitSpec(**body.get("spec", {})),
            body.get("joined_at", []),
            (ManualCut(c["id"], c["at"], c.get("joined", False)) for c in body.get("manual_cuts", [])),
            body.get("left_out_at", []),
            body.get("base_name", "piece"),
            [PieceName(n["at"], n["name"]) for n in body.get("names", [])],
            body.get("moved_at", []),
        )
    }


def _split_output(audio: Any, sr: int, body: dict[str, Any]) -> dict[str, Any]:
    made = outputs_audio(
        level_envelope(audio, sr),
        audio,
        SplitSpec(**body.get("spec", {})),
        body.get("joined_at", []),
        (ManualCut(c["id"], c["at"], c.get("joined", False)) for c in body.get("manual_cuts", [])),
        body.get("left_out_at", []),
        body.get("base_name", "piece"),
        bool(body.get("one_file", False)),
        [PieceName(n["at"], n["name"]) for n in body.get("names", [])],
        body.get("moved_at", []),
    )
    return {
        "ok": [
            {
                "name": n,
                "channels": int(a.shape[0]),
                "frames": int(a.shape[1]),
                "audio": base64.b64encode(np.ascontiguousarray(a, dtype="<f4").tobytes()).decode(),
            }
            for n, a in made
        ]
    }


def _loop(audio: Any, sr: int, body: dict[str, Any], fmt: str) -> dict[str, Any]:
    spec = LoopSpec(**body.get("spec", {}))
    layout = layout_for(audio, sr, body["start"], body["end"], spec, bool(body.get("snap")), bool(body.get("align")))
    raw = loop_answer(audio, sr, layout, spec, bool(body.get("audio")), "i16" if fmt == "i16" else "f32")
    return {"bytes": base64.b64encode(raw).decode("ascii")}


def main() -> None:
    # The mock writes UTF-8; Windows would otherwise decode stdin with the ANSI code page and
    # turn a non-ASCII base name into mojibake.
    for line in io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"):
        req = json.loads(line)
        try:
            raw = np.frombuffer(base64.b64decode(req["audio"]), dtype="<f4")
            audio = raw.reshape(req["channels"], -1)
            sr = req["sample_rate"]
            if req.get("route") == "loop":
                answer = _loop(audio, sr, req["body"], req.get("format", "f32"))
            elif req.get("output"):
                answer = _split_output(audio, sr, req["body"])
            else:
                answer = _split(audio, sr, req["body"])
        except Exception as exc:  # the mock turns it into a 422
            answer = {"error": str(exc)}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
