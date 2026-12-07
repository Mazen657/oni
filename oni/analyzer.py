"""Workflow analyzer: recorded events -> structured workflow + draft skill definition.
Never invents semantics: unknown objective or unresolvable steps become explicit questions that block skill creation."""
import difflib, re
from datetime import datetime
from urllib.parse import urlparse
from .skills import validate_definition, SkillError

NOISE = {"mouse_move", "scroll"}
GAP_SECONDS = 300
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def _t(e): return float(e.get("t", 0))
def _host(u): return (urlparse(u if "://" in (u or "") else "//" + (u or "")).hostname or "").lower()

def split_segments(events):
    segs, cur = [], []
    for e in sorted(events, key=_t):
        if cur and _t(e) - _t(cur[-1]) > GAP_SECONDS: segs.append(cur); cur = []
        cur.append(e)
    if cur: segs.append(cur)
    return segs

def clean(events, ignore_apps=("oni",)):
    out = []
    for e in events:
        if e["type"] in NOISE: continue
        if e["type"] == "app_switch" and any(a in (e.get("app") or "").lower() for a in ignore_apps): continue
        if out and e["type"] == "click" and out[-1]["type"] == "click" and out[-1].get("target") == e.get("target") and _t(e) - _t(out[-1]) < 0.3:
            continue        # duplicate click
        out.append(e)
    return out

def group(events):
    out = []
    for e in events:
        dsel = (e.get("target") or {}).get("selector")
        if e["type"] == "download" and out and out[-1]["type"] == "click" and _t(e) - _t(out[-1]) <= 5 and \
                (not dsel or dsel == (out[-1].get("target") or {}).get("selector")):
            c = out.pop()                      # the click that triggered the download IS the download step
            e = {**e, "target": {**(c.get("target") or {}), **(e.get("target") or {}), "selector": (c.get("target") or {}).get("selector") or (e.get("target") or {}).get("selector")}}
        if e["type"] in ("type", "key") and out and out[-1]["type"] == "type" and out[-1].get("target") == e.get("target") and \
                bool(out[-1].get("redacted")) == bool(e.get("redacted")):
            if not e.get("redacted"): out[-1]["value"] = (out[-1].get("value") or "") + (e.get("value") or "")
            continue
        out.append({**e, "type": "type" if e["type"] in ("type", "key") else e["type"]})
    return out

def _sig(e):
    t = e.get("target") or {}
    return (e["type"], e.get("app") or "", t.get("automation_id") or t.get("selector") or t.get("name") or e.get("domain") or "")

def analyze(sessions, name="", objective=None, suggested_objective=None):
    """sessions: list of event lists (1 = single demonstration, more = used to detect optional steps)."""
    questions, assumptions, blocking = [], [], []
    cleaned = []
    for events in sessions:
        segs = split_segments(events)
        if len(segs) > 1: assumptions.append(f"session had {len(segs)} activity bursts separated by long gaps; the longest was used")
        seg = max(segs, key=len) if segs else []
        cleaned.append(group(clean(seg)))
    base = cleaned[0] if cleaned else []
    if not base: return dict(status="needs_clarification", name=name, objective=objective, steps=[], inputs=[], outputs=[],
                             questions=[{"id": "empty", "text": "The recording has no usable actions."}], blocking=["empty"],
                             assumptions=[], failure_states=[], definition=None)
    optional = set()
    for other in cleaned[1:]:
        sm = difflib.SequenceMatcher(a=[_sig(e) for e in base], b=[_sig(e) for e in other], autojunk=False)
        matched = {i for blk in sm.get_matching_blocks() for i in range(blk.a, blk.a + blk.size)}
        optional |= set(range(len(base))) - matched
    steps, inputs, outputs, n = [], [], [], 0
    def add_input(nm, sensitive=False, default=None, desc=""):
        if not any(i["name"] == nm for i in inputs): inputs.append(dict(name=nm, sensitive=sensitive, default=default, description=desc))
    for idx, e in enumerate(base):
        t, tgt = e["type"], (e.get("target") or {})
        app = e.get("app") or tgt.get("app") or ""
        domain = e.get("domain") or _host(e.get("url") or tgt.get("url") or "")
        browser = bool(tgt.get("selector") or e.get("domain") or t in ("navigate", "download"))
        n += 1; sid = f"s{n}"; st = dict(id=sid, timeout=30, retries=1, on_failure="abort"); step = None
        if t == "navigate":
            st.update(action="browser.goto", params=dict(url=e["url"], domain=_host(e["url"])),
                      verify=dict(type="device", check="url_contains", params=dict(text=_host(e["url"]))), expected=f"page {_host(e['url'])} loaded")
        elif t == "app_open" or (t == "app_switch" and idx == 0 and app):
            st.update(action="app.open", params=dict(app=app), verify=None, expected=f"{app} running")
            st.pop("verify")
        elif t == "download":
            st.update(action="browser.download", params=dict(domain=domain, selector=tgt.get("selector", ""), save_as=e.get("path", "")),
                      save_as="downloaded_path", verify=dict(type="device", check="file_exists", params=dict(path=e.get("path", ""))),
                      expected="file downloaded")
            outputs.append(dict(name="downloaded_path", path=e.get("path", "")))
        elif t in ("click", "select"):
            if browser and tgt.get("selector"):
                st.update(action="browser.click", params=dict(domain=domain, selector=tgt["selector"]),
                          verify=dict(type="device", check="element_exists", params=dict(domain=domain, selector=tgt["selector"], state="any")),
                          expected="click handled")
                if e.get("url_after"): st["verify"] = dict(type="device", check="url_contains", params=dict(text=_host(e["url_after"]) or e["url_after"]))
            elif tgt.get("automation_id") or tgt.get("name"):
                st.update(action="ui.click", params=dict(app=app, automation_id=tgt.get("automation_id"), name=tgt.get("name"), role=tgt.get("role")),
                          verify=dict(type="device", check="element_exists", params=dict(app=app, automation_id=tgt.get("automation_id"), name=tgt.get("name"))),
                          expected="click handled")
            else:
                blocking.append(sid); questions.append(dict(id=sid, text=f"Step {n} was a coordinate-only click in '{app}' with no UI element. "
                    "Please re-record using a recognizable element or provide a template image."))
                continue
        elif t == "type":
            field = tgt.get("name") or tgt.get("automation_id") or tgt.get("selector") or f"field{n}"
            if e.get("redacted"):
                nm = re.sub(r"\W+", "_", str(e.get("field") or field)).strip("_").lower() or f"secret{n}"
                add_input(nm, True, None, "sensitive value supplied at run time; never stored"); val = "{%s}" % nm; sens = True
            elif e.get("input_name"):
                nm = e["input_name"]; add_input(nm, False, e.get("value"), "user-marked input"); val = "{%s}" % nm; sens = False
            else:
                val = e.get("value", ""); sens = False
                if _DATE.match(val or ""): assumptions.append(f"step {n} types a date ({val}); it was kept as a fixed value — mark it as an input if it should change per run")
            if browser and tgt.get("selector"):
                st.update(action="browser.fill", params=dict(domain=domain, selector=tgt["selector"], value=val, sensitive=sens))
                st["verify"] = dict(type="device", check="element_exists", params=dict(domain=domain, selector=tgt["selector"], state="any")) if sens else \
                    dict(type="device", check="text_equals", params=dict(domain=domain, selector=tgt["selector"], text=val))
            else:
                st.update(action="ui.type", params=dict(app=app, automation_id=tgt.get("automation_id"), name=tgt.get("name"), text=val, sensitive=sens))
                st["verify"] = dict(type="device", check="element_exists", params=dict(app=app, automation_id=tgt.get("automation_id"), name=tgt.get("name"))) if sens else \
                    dict(type="device", check="text_equals", params=dict(app=app, automation_id=tgt.get("automation_id"), name=tgt.get("name"), text=val))
            st["expected"] = "field populated"
        elif t == "checkpoint": n -= 1; continue
        else: n -= 1; continue
        if idx in optional:
            blocking.append(sid); questions.append(dict(id=sid, text=f"Step {n} ({st['action']}) appeared in some demonstrations but not others. "
                "Describe the condition under which it should run (e.g. 'only when a dialog is visible')."))
        steps.append(st)
    # repeated blocks (suggestion only; steps stay unrolled so behaviour matches the demonstration)
    sigs = [(s["action"], str(sorted((k, v) for k, v in s["params"].items() if k in ("selector", "automation_id", "name", "app")))) for s in steps]
    for L in range(1, 5):
        for i in range(len(sigs) - 3 * L + 1):
            if sigs[i:i + L] == sigs[i + L:i + 2 * L] == sigs[i + 2 * L:i + 3 * L]:
                questions.append(dict(id=f"loop{i}", text=f"Steps {i+1}-{i+L} repeat at least 3 times. Should this become a loop over a list of items?", blocking=False)); break
    if not objective:
        txt = "What is the goal of this workflow?" + (f" (A suggested guess, not confirmed: '{suggested_objective}')" if suggested_objective else "")
        questions.append(dict(id="objective", text=txt)); blocking.append("objective")
    failure = [f"{s['id']}: target not found / timeout after {s['timeout']}s" for s in steps]
    failure += [f"{s['id']}: verification mismatch" for s in steps if s.get("verify")]
    definition = dict(steps=[{k: v for k, v in s.items() if v is not None} for s in steps], inputs=inputs, outputs=outputs)
    res = dict(name=name or "Untitled workflow", objective=objective, status="needs_clarification" if blocking else "draft", steps=steps, inputs=inputs,
               outputs=outputs, questions=questions, blocking=blocking, assumptions=assumptions, failure_states=failure, definition=definition)
    if not blocking:
        try: validate_definition(definition)
        except SkillError as e: res.update(status="needs_clarification", blocking=["validation"], questions=questions + [dict(id="validation", text=str(e))])
    return res

def resolve(analysis, answers: dict):
    """Apply user answers: objective text, or optional-step conditions {step_id: {'var':..,'equals':..}} / {'drop': True}."""
    a = dict(analysis); steps = [dict(s) for s in a["steps"]]; blocking = list(a["blocking"]); qs = [q for q in a["questions"]]
    if answers.get("objective"): a["objective"] = answers["objective"]; blocking = [b for b in blocking if b != "objective"]
    for sid, ans in answers.items():
        if sid == "objective": continue
        if ans.get("drop"): steps = [s for s in steps if s["id"] != sid]
        elif ans.get("var"):
            for s in steps:
                if s["id"] == sid: s["when"] = {"var": ans["var"], "equals": ans.get("equals", True)}
        blocking = [b for b in blocking if b != sid]
    a.update(steps=steps, blocking=blocking, questions=[q for q in qs if q["id"] in blocking or q.get("blocking") is False],
             status="needs_clarification" if blocking else "draft")
    a["definition"] = dict(steps=[{k: v for k, v in s.items() if v is not None} for s in steps], inputs=a["inputs"], outputs=a["outputs"])
    if not blocking: validate_definition(a["definition"])
    return a

def to_skill(analysis, skills):
    if analysis["blocking"]: raise SkillError("unresolved questions: " + ", ".join(analysis["blocking"]))
    perms = sorted({s["action"] for s in analysis["definition"]["steps"]})
    return skills.create(analysis["name"], analysis["definition"], description=analysis["objective"] or "", permissions=perms, source="recording")
