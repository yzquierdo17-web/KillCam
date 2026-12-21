"""Drives the real Claude agent loop with a scripted fake model: every tool call runs for real."""
import os, sys, json, types
from . import ai, engine


def block(**kw):
    return types.SimpleNamespace(model_dump=lambda exclude_none=True: kw, **kw)


class FakeClient:
    def __init__(self, video):
        self.v = os.path.basename(video)
        self.step = 0
        self.seen = []
        self.messages = self

    def create(self, model, max_tokens, system, tools, messages):
        assert any(t["name"] == "find_moments" for t in tools)
        last = messages[-1]["content"]
        if isinstance(last, list):
            for r in last:
                assert not r.get("is_error"), f"tool error: {r['content']}"
                self.seen.append(r["content"])
        self.step += 1
        S = lambda *calls: types.SimpleNamespace(stop_reason="tool_use", content=[
            block(type="tool_use", id=f"t{self.step}_{i}", name=n, input=a) for i, (n, a) in enumerate(calls)])
        if self.step == 1:
            return S(("list_media", {}), ("find_moments", {"path": self.v}))
        if self.step == 2:
            return S(("auto_edit", {"target_seconds": 30, "format": "vert_blur", "style": "Hype"}),
                     ("view_frames", {"path": self.v, "times": [10.0]}))
        if self.step == 3:
            return S(("punch_in", {"index": 0, "at": 1.0, "zoom": 1.3}),
                     ("update_clip", {"index": 0, "color": "Vibrant"}))
        return types.SimpleNamespace(stop_reason="end_turn",
                                     content=[block(type="text", text="Built a 3-clip hype montage ending on the Victory.")])


def main(video, log=print):
    print = log
    fc = FakeClient(video)
    a = ai.Assistant("mock", client=fc)
    events = []
    p, reply, changed = a.ask("Make a hype montage of my multi-kills and the win", engine.Project(), [video],
                              on_event=lambda k, t: events.append((k, t)))
    moments = json.loads(fc.seen[1])
    labels = [m["label"] for m in moments] if isinstance(moments, list) else []
    print("moments:", labels)
    print("clips:", [(c.label, c.text.text, round(c.start, 1), round(c.end, 1)) for c in p.clips])
    print("reply:", reply, "| changed:", changed, "| tools:", [t for k, t in events if k == "tool"])
    ok = changed and len(p.clips) >= 2 and any("ictory" in l for l in labels) and any("kill" in l.lower() for l in labels)
    ok = ok and p.clips[0].color == "Vibrant" and p.clips[0].keyframes
    out = os.path.join(os.path.dirname(video), "ai_mock_export.mp4")
    p.preset, p.fps = "vert_720", 30
    engine.run_export(p, out)
    d = engine.probe(out).duration
    print(f"export {d:.1f}s")
    ok = ok and abs(d - p.total_length()) < 1.0
    print("AI MOCK", "PASS" if ok else "FAIL")
    return 0 if ok else 1

