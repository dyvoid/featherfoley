"""The real Split planner (backend/fx/split.py) behind the e2e mock's /api/fx/split.

The mock renders the chain itself and sends each request as one JSON line: the rendered audio
(planar float32, base64), its rate and channel count, and the request body. The answer is the
route's JSON, one line each. It needs only numpy, scipy and pydantic, so fxMock.ts runs it with
`uv run --no-project --with ...` and no project install.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.fx.split import (  # noqa: E402
    ManualCut,
    PieceName,
    level_envelope,
    outputs_audio,
    plan_json,
)  # noqa: E402
from backend.fx.split_spec import SplitSpec  # noqa: E402


def main() -> None:
    for line in sys.stdin:
        req = json.loads(line)
        try:
            raw = np.frombuffer(base64.b64decode(req["audio"]), dtype="<f4")
            audio = raw.reshape(req["channels"], -1)
            body = req["body"]
            env = level_envelope(audio, req["sample_rate"])
            if req.get("output"):
                made = outputs_audio(
                    env,
                    audio,
                    SplitSpec(**body.get("spec", {})),
                    body.get("joined_at", []),
                    (ManualCut(c["id"], c["at"]) for c in body.get("manual_cuts", [])),
                    body.get("left_out_at", []),
                    body.get("base_name", "piece"),
                    bool(body.get("one_file", False)),
                    [PieceName(n["at"], n["name"]) for n in body.get("names", [])],
                )
                answer = {
                    "ok": [
                        {
                            "name": n,
                            "channels": int(a.shape[0]),
                            "frames": int(a.shape[1]),
                            "audio": base64.b64encode(
                                np.ascontiguousarray(a, dtype="<f4").tobytes()
                            ).decode(),
                        }
                        for n, a in made
                    ]
                }
                sys.stdout.write(json.dumps(answer) + "\n")
                sys.stdout.flush()
                continue
            out = plan_json(
                env,
                audio,
                SplitSpec(**body.get("spec", {})),
                body.get("joined_at", []),
                (ManualCut(c["id"], c["at"]) for c in body.get("manual_cuts", [])),
                body.get("left_out_at", []),
                body.get("base_name", "piece"),
                [PieceName(n["at"], n["name"]) for n in body.get("names", [])],
            )
            answer = {"ok": out}
        except Exception as exc:  # the mock turns it into a 422
            answer = {"error": str(exc)}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
