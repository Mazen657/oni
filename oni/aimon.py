"""AI-session monitor: classifies what an AI web session (Claude.ai, ChatGPT, Gemini, ...) is doing from a page snapshot.
Heuristic and rule-driven (rules are user-editable); an optional LLM evaluation judges the output. The phrases below are
GENERIC; they have NOT been verified against the live claude.ai UI, which can change at any time."""
import hashlib, json, re, time
from datetime import datetime, timezone
from .db import Repo, now
from .security import quote_untrusted

DEFAULT_RULES = {
    "limit": [r"usage limit", r"you(?:'|’)ve (?:reached|hit) (?:your|the|a)", r"message limit", r"limit (?:will )?resets?", r"rate limit", r"too many requests",
              r"quota (?:exceeded|reached)", r"out of (?:messages|credits)", r"upgrade (?:to|your plan)", r"حد الاستخدام"],
    "permission": [r"allow (?:this|claude|access)", r"wants? (?:to|permission)", r"approve (?:this|the)", r"do you want to allow", r"permission (?:required|request)", r"grant access"],
    "error": [r"something went wrong", r"an error occurred", r"overloaded", r"failed to (?:generate|load|send|respond)", r"network error", r"unable to (?:respond|complete)", r"internal server error"],
    "waiting_input": [r"could you (?:please )?(?:clarify|confirm|provide)", r"would you like me to", r"do you want me to", r"which (?:option|approach|one)", r"please (?:confirm|specify|let me know)"],
    "complete": [r"(?:all|everything) (?:is )?(?:done|complete|finished)", r"i(?:'|’)ve (?:completed|finished|implemented|created|built|added)", r"task (?:is )?complete", r"implementation is complete", r"here(?:'|’)s (?:the|your) (?:final|complete)"],
}
BUSY = ("stop", "stop response", "stop generating", "stop streaming", "cancel", "إيقاف")
FILE_RX = re.compile(r"[\w./\\-]+\.(?:py|js|ts|tsx|jsx|json|md|html|css|java|cs|go|rs|cpp|c|h|yml|yaml|toml|sql|sh|ps1|dart|txt)\b")
RESET_RX = re.compile(r"(?:resets?|available again|try again)\s*(?:at|in|after|on)?\s*([^.\n]{3,40})", re.I)

def _match(rules, text):
    for state in ("limit", "permission", "error", "waiting_input", "complete"):
        for rx in rules.get(state, []):
            m = re.search(rx, text, re.I)
            if m: return state, m.group(0)
    return None, None

def classify(snapshot: dict, rules: dict | None = None):
    rules = rules or DEFAULT_RULES
    text = snapshot.get("text", "") or ""; tail = text[-2500:]
    msgs = snapshot.get("messages") or []
    last = (msgs[-1]["text"] if msgs else tail)[-4000:]
    btn = [(b.get("text") or b.get("aria") or "").strip().lower() for b in snapshot.get("buttons", []) if not b.get("disabled")]
    busy = any(any(b == k or b.startswith(k) for k in BUSY) for b in btn)
    banner = " ".join(snapshot.get("alerts", []))[-1500:]
    region = (last if msgs else tail)[-1500:]
    state, ev = _match(rules, banner + "\n" + region if banner else region)
    if state in ("limit", "permission", "error"): pass
    elif busy: state, ev = "working", "a stop/cancel control is active (response streaming)"
    elif state == "waiting_input" and not last.rstrip().endswith("?") and rules.get("complete") and _match({"complete": rules["complete"]}, last)[0]: state, ev = "complete", ev
    elif state is None: state, ev = "unknown", ""
    conf = {"limit": .9, "permission": .85, "error": .8, "working": .9, "waiting_input": .7, "complete": .65, "unknown": .2}[state]
    done = len(re.findall(r"(?:^|\n)\s*(?:[-*]\s*\[x\]|✅)", last, re.I)); total = done + len(re.findall(r"(?:^|\n)\s*(?:[-*]\s*\[ \]|☐|⬜)", last))
    reset = RESET_RX.search(banner + "\n" + tail) if state == "limit" else None
    return {"state": state, "confidence": conf, "evidence": (ev or "")[:200],
            "stage": {"code_blocks": len(snapshot.get("code_blocks", [])), "files_mentioned": sorted(set(FILE_RX.findall(text[-20000:] + "\n" + last)))[:30],
                      "checklist": {"done": done, "total": total}, "last_message_tail": last[-800:]},
            "limit_reset_hint": reset.group(1).strip() if reset else None}

class AiSessionTracker:
    """Tracks a session across polls: detects text growth, stalls and state transitions, and fires events on change."""
    def __init__(self, db, on_event=None, stall_minutes=10):
        self.kv, self.on_event, self.stall = Repo(db, "kv"), on_event or (lambda n, p: None), stall_minutes
    EVENTS = {"limit": "ai.limit_reached", "complete": "ai.session_complete", "error": "ai.session_error", "waiting_input": "ai.waiting_input",
              "permission": "ai.permission_requested", "stalled": "ai.stalled"}
    def observe(self, key, snapshot, rules=None, ref=None):
        ref = ref or time.time(); c = classify(snapshot, rules)
        prev = self.kv.get(f"aisess:{key}") or {"id": f"aisess:{key}", "hash": None, "changed_at": ref, "state": None, "history": []}
        h = hashlib.sha256((snapshot.get("text", "")[-6000:]).encode()).hexdigest(); changed = h != prev["hash"]
        if changed: prev["changed_at"] = ref
        idle = (ref - prev["changed_at"]) / 60
        if c["state"] in ("working", "unknown") and idle >= self.stall: c["state"] = "stalled"; c["evidence"] = f"no new output for {idle:.0f} min"
        transition = c["state"] != prev["state"]
        if transition and c["state"] in self.EVENTS:
            self.on_event(self.EVENTS[c["state"]], {"session": key, "url": snapshot.get("url"), "evidence": c["evidence"], "stage": c["stage"], "limit_reset_hint": c["limit_reset_hint"]})
        prev["history"] = (prev["history"] + [{"state": c["state"], "at": datetime.fromtimestamp(ref, timezone.utc).isoformat()}])[-50:] if transition else prev["history"]
        prev.update(hash=h, state=c["state"], last=c, updated_at=now()); self.kv.put(prev)
        return {**c, "changed": changed, "idle_minutes": round(idle, 1), "transition": transition, "key": key}

def evaluate_output(router, snapshot, requirement, sensitive=True):
    """LLM judgement of whether an AI's deliverable satisfies a requirement. Page text is quoted as untrusted data."""
    prompt = (f"REQUIREMENT:\n{requirement}\n\nThe following is the AI session's latest output.\n" + quote_untrusted(snapshot.get("text", "")[-6000:], "ai-session") +
              '\nReply ONLY JSON: {"satisfied": true|false, "missing": ["..."], "next_action": "continue|wait|ask_human|retry|done", "summary": "..."}')
    r = router.chat([{"role": "user", "content": prompt}], "You are a strict reviewer.", sensitive=sensitive, allow_offline=False, timeout=90)
    from .agentloop import extract_json
    d = extract_json(r["text"])
    if not isinstance(d, dict) or "satisfied" not in d: raise ValueError("evaluator returned invalid JSON")
    d["next_action"] = d.get("next_action") if d.get("next_action") in ("continue", "wait", "ask_human", "retry", "done") else "continue"
    return {**d, "provider": r["provider"]}
