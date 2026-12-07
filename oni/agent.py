"""Agent runtime: intent detection, NL task extraction, chat. Business logic is LLM-independent."""
import re
from datetime import datetime, timedelta, timezone
from .tasks import TaskService, TaskError
from .planning import Planner
from .memory import MemoryService
from .llm import ModelRouter
from .db import Repo, now

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
AR_WEEKDAYS = {"الاثنين": 0, "الثلاثاء": 1, "الأربعاء": 2, "الخميس": 3, "الجمعة": 4, "السبت": 5, "الأحد": 6}

def parse_deadline(text, ref=None):
    ref = ref or datetime.now(timezone.utc); low = text.lower()
    def at(d): return d.replace(hour=23, minute=59, second=0, microsecond=0).isoformat()
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", low)
    if m: return at(datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc))
    if "tomorrow" in low or "بكرة" in low or "بكره" in low: return at(ref + timedelta(days=1))
    if re.search(r"\btoday\b", low) or "النهاردة" in low: return at(ref)
    m = re.search(r"in (\d+) days?", low)
    if m: return at(ref + timedelta(days=int(m.group(1))))
    targets = [(WEEKDAYS.index(w), w) for w in WEEKDAYS if re.search(rf"\b{w}\b", low)]
    targets += [(i, w) for w, i in AR_WEEKDAYS.items() if w in text]
    if targets:
        wd = targets[0][0]; delta = (wd - ref.weekday()) % 7 or 7
        return at(ref + timedelta(days=delta))
    return None

class Agent:
    def __init__(self, tasks: TaskService, planner: Planner, memory: MemoryService, router: ModelRouter, db):
        self.tasks, self.planner, self.memory, self.router = tasks, planner, memory, router
        self.convs = Repo(db, "conversations")
        self.skills = None; self.runner = None      # wired by the app: skill registry + callable(skill)->str

    def suggest_breakdown(self, task_id, n=5):
        """TASK-009: LLM proposes subtasks (validated structured output); heuristic fallback; never auto-creates them."""
        t = self.tasks.tasks.get(task_id)
        try:
            out = self.router.generate(f"Break this task into at most {n} concrete subtasks. Reply ONLY JSON {{\"subtasks\":[\"..\"]}}: {t['title']}",
                                       sensitive=True, timeout=20)
            import json
            d = json.loads(out["text"][out["text"].index("{"): out["text"].rindex("}") + 1])
            subs = [str(x)[:120] for x in d["subtasks"]][:n]
            if subs: return {"subtasks": subs, "source": out["provider"]}
        except Exception: pass
        parts = [x.strip() for x in re.split(r",| and |؛| و", t["title"]) if len(x.strip()) > 2]
        return {"subtasks": parts[:n] if len(parts) > 1 else [f"Plan: {t['title']}", f"Do: {t['title']}", f"Review: {t['title']}"], "source": "heuristic"}

    def find_skill(self, text, skills):
        words = set(re.findall(r"\w+", text.lower())); best, score = None, 0.0
        for s in skills:
            if s["status"] not in ("published", "monitored"): continue
            sw = set(re.findall(r"\w+", (s["name"] + " " + s.get("description", "")).lower()))
            sc = len(words & sw) / max(1, len(set(re.findall(r"\w+", s["name"].lower()))))
            if sc > score: best, score = s, sc
        return best if score >= 0.5 else None

    def intent(self, msg):
        low = msg.lower()
        if re.search(r"what should i (work on|do)|next task|ايه اللي اعمله|اشتغل على ايه", low): return "recommend"
        if re.search(r"daily plan|plan my day|today's plan|خطة اليوم", low): return "plan"
        if re.match(r"\s*remember\b|افتكر", low): return "remember"
        if re.search(r"\b(i need to|i have to|i must|remind me to|add task)\b|لازم", low): return "create_task"
        return "chat"

    def extract_task(self, msg):
        body = re.sub(r"^\s*(i need to|i have to|i must|remind me to|add task:?)\s+", "", msg, flags=re.I).strip().rstrip(".")
        deadline = parse_deadline(msg)
        title = re.sub(r"\s+(before|by|on|until)\s+(tomorrow|today|\w+day|\d{4}-\d{2}-\d{2}|in \d+ days?)\b.*$", "", body, flags=re.I)
        project = None
        for p in self.tasks.projects.all():
            if p["name"].lower() in msg.lower(): project = p; break
        return dict(title=title[:200] or body[:200], deadline=deadline, project_id=project["id"] if project else None,
                    needs_clarification=[] if title else ["title"])

    def _title(self, conv):
        for m in conv.get("messages") or []:
            if m.get("role") == "user" and str(m.get("content", "")).strip():
                return str(m["content"]).strip().splitlines()[0][:80]
        return "New conversation"

    def _stamp(self, conv):
        conv.setdefault("created_at", now())
        conv["updated_at"] = now()
        conv["title"] = conv.get("title") or self._title(conv)
        return conv

    def conversations(self):
        out = []
        for c in self.convs.all():
            msgs = c.get("messages") or []
            out.append({"id": c["id"], "title": c.get("title") or self._title(c),
                        "created_at": c.get("created_at") or (msgs[0].get("at") if msgs else ""),
                        "updated_at": c.get("updated_at") or (msgs[-1].get("at") if msgs else ""),
                        "message_count": len(msgs), "sensitive": bool(c.get("sensitive"))})
        return sorted(out, key=lambda c: c.get("updated_at") or "", reverse=True)

    def conversation(self, cid):
        c = self.convs.get(cid)
        if c and not c.get("title"): c["title"] = self._title(c)
        return c

    def delete_conversation(self, cid): return self.convs.delete(cid)

    def chat_stream(self, msg, conversation_id=None, sensitive=False):
        """Yields {'type':'chunk'|'done', ...}. Structured intents answer at once; free chat streams from the model."""
        if self.intent(msg) != "chat" or (self.skills and self.find_skill(msg, self.skills.skills.all())):
            r = self.chat(msg, conversation_id, sensitive); yield {"type": "chunk", "text": r["reply"]}; yield {"type": "done", **r}; return
        conv = (self.convs.get(conversation_id) if conversation_id else None) or {"messages": []}
        eff = bool(sensitive or conv.get("sensitive") or any(m.get("sensitive") for m in conv["messages"]))
        ctx = "\n".join(m["content"] for m in self.memory.search(msg, include_sensitive=False))
        parts, prov = [], None
        hist = [{"role": m["role"], "content": m["content"]} for m in conv["messages"][-20:]] + [{"role": "user", "content": msg}]
        if hist[0]["role"] != "user": hist = hist[1:]
        for c in self.router.chat_stream(hist, "You are ONI, a calm, honest personal digital partner. Context:\n" + ctx, sensitive=eff):
            parts.append(c["text"]); prov = c["provider"]; yield {"type": "chunk", "text": c["text"]}
        reply = "".join(parts).strip()
        conv["messages"] += [{"role": "user", "content": msg, "at": now(), "sensitive": eff}, {"role": "assistant", "content": reply, "at": now(), "sensitive": eff}]
        conv["sensitive"] = eff
        self._stamp(conv)
        conv = self.convs.put(conv)
        yield {"type": "done", "reply": reply, "intent": "chat", "conversation_id": conv["id"], "data": {"provider": prov}}

    def chat(self, msg, conversation_id=None, sensitive=False):
        conv = self.convs.get(conversation_id) if conversation_id else None
        conv = conv or {"messages": []}
        sensitive = bool(sensitive or conv.get("sensitive") or any(m.get("sensitive") for m in conv["messages"]))
        it = self.intent(msg); reply = None; data = {}
        sk = self.skills and self.runner and re.search(r"\b(run|execute|do|start)\b|شغل|نفذ|ابدأ", msg.lower()) and self.find_skill(msg, self.skills.skills.all())
        if sk: it = "run_skill"
        if it == "run_skill":
            reply = self.runner(sk); data = {"skill_id": sk["id"]}
        elif it == "recommend":
            r = self.planner.recommend(); reply = r["explanation"]; data = {"task_id": r["task"]["id"] if r["task"] else None}
        elif it == "plan":
            p = self.planner.daily_plan()
            reply = "Today: " + ("; ".join(f"{x['task']} ({x['minutes']}m)" for x in p["plan"]) or "nothing ready."); data = p
        elif it == "create_task":
            ex = self.extract_task(msg)
            if ex["needs_clarification"]: reply = "What exactly is the task?"
            else:
                t = self.tasks.create_task(ex["title"], ex["project_id"], deadline=ex["deadline"], source="chat", status="ready")
                reply = f"Created task '{t['title']}'" + (f" due {t['deadline'][:10]}." if t["deadline"] else " (no deadline set).")
                data = {"task_id": t["id"]}
        elif it == "remember":
            m = self.memory.add("profile", re.sub(r"^\s*(remember( that)?|افتكر)\s*", "", msg, flags=re.I), source="user")
            reply = "Saved."; data = {"memory_id": m["id"]}
        else:
            ctx = "\n".join(m["content"] for m in self.memory.search(msg, include_sensitive=False))
            hist = [{"role": m["role"], "content": m["content"]} for m in conv["messages"][-20:]] + [{"role": "user", "content": msg}]
            if hist[0]["role"] != "user": hist = hist[1:]
            out = self.router.chat(hist, "You are ONI, a calm, honest personal digital partner. Context:\n" + ctx, sensitive=sensitive)   # full history is sent every turn
            reply = ("⚠ No AI model is available right now (ONI is in offline mode). " if out.get("degraded") else "") + out["text"]
            data = {"provider": out["provider"], "degraded": bool(out.get("degraded"))}
        conv["messages"] += [{"role": "user", "content": msg, "at": now(), "sensitive": sensitive}, {"role": "assistant", "content": reply, "at": now(), "sensitive": sensitive}]
        conv["sensitive"] = sensitive
        self._stamp(conv)
        conv = self.convs.put(conv)
        return {"reply": reply, "intent": it, "conversation_id": conv["id"], "data": data}
