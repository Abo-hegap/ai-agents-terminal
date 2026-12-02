import asyncio, base64, json, os, re, subprocess
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from openai import AsyncOpenAI

load_dotenv()
BASE = Path(__file__).parent
WORKSPACE = BASE / "workspace"
WORKSPACE.mkdir(exist_ok=True)

# كل المزودين بيدعموا شكل OpenAI API، فبنغيّر base_url والمفتاح بس.
PROVIDERS = {
    "anthropic":  dict(env="ANTHROPIC_API_KEY",  url="https://api.anthropic.com/v1/",
                       model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")),
    "gemini":     dict(env="GEMINI_API_KEY",     url="https://generativelanguage.googleapis.com/v1beta/openai/",
                       model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash")),
    "groq":       dict(env="GROQ_API_KEY",       url="https://api.groq.com/openai/v1",
                       model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")),
    "openrouter": dict(env="OPENROUTER_API_KEY", url="https://openrouter.ai/api/v1",
                       model=os.getenv("OPENROUTER_MODEL", "deepseek/deepseek-chat-v3-0324:free")),
    "deepseek":   dict(env="DEEPSEEK_API_KEY",   url="https://api.deepseek.com",
                       model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat")),
}

# ترتيب الأولوية لكل دور. لو الأول خلّص حده (أو وقع) بيروح للي بعده تلقائيًا.
ROLES = {
    "boss":      ["anthropic", "gemini", "groq", "openrouter"],
    "secretary": ["gemini", "groq", "openrouter"],
    "dev":       ["deepseek", "openrouter", "groq", "gemini"],
}

SYSTEMS = {
    "boss": "You are the Boss agent. Break the user's request into work for two assistants. "
            "Reply with ONLY valid JSON: {\"secretary\": \"<writing/planning task>\", \"dev\": \"<coding task>\"}. "
            "Answer in the user's language.",
    "secretary": "You are the Secretary agent: you write project descriptions, task lists, and clear documents. "
                 "Be concise and organized. Answer in the user's language.",
    "dev": "You are the Developer agent. Write complete working code. For EVERY file use exactly this format:\n"
           "### FILE: relative/path.ext\n```lang\n<full file content>\n```\n"
           "Then add a 2-line summary. No other file format.",
}

app = FastAPI()


def available(role):
    return [p for p in ROLES[role] if os.getenv(PROVIDERS[p]["env"])]


async def ask(role, prompt, send, history=None):
    """Streams the answer to the browser; fails over to the next provider on any error."""
    chain = available(role)
    if not chain:
        await send(role, "error", "مفيش مفتاح API متاح للدور ده. راجع ملف .env")
        return ""
    messages = [{"role": "system", "content": SYSTEMS[role]}] + (history or []) + [
        {"role": "user", "content": prompt}]
    for name in chain:
        cfg = PROVIDERS[name]
        client = AsyncOpenAI(api_key=os.getenv(cfg["env"]), base_url=cfg["url"])
        await send(role, "start", f"{name} · {cfg['model']}")
        text = ""
        try:
            stream = await client.chat.completions.create(model=cfg["model"], messages=messages, stream=True)
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    piece = chunk.choices[0].delta.content
                    text += piece
                    await send(role, "chunk", piece)
            await send(role, "end", "")
            return text
        except Exception as e:  # 429 / انتهاء الحد / مشكلة شبكة
            await send(role, "error", f"{name} فشل ({type(e).__name__}). بحوّل للي بعده...")
    await send(role, "error", "كل المزودين فشلوا للدور ده.")
    return ""


def safe_write_files(text):
    written = []
    for rel, body in re.findall(r"### FILE:\s*(.+?)\s*\n```[\w+-]*\n(.*?)```", text, re.S):
        target = (WORKSPACE / rel).resolve()
        if WORKSPACE.resolve() not in target.parents:  # منع الخروج من مجلد workspace
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        written.append(str(target.relative_to(WORKSPACE)))
    return written


def git(*args, auth=False):
    cmd = ["git"]
    token = os.getenv("GITHUB_TOKEN")
    if auth and token:
        b = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd += ["-c", f"http.extraheader=AUTHORIZATION: basic {b}"]
    r = subprocess.run(cmd + list(args), cwd=BASE, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def api_push(message):
    """يرفع ملفات workspace/ على GitHub عن طريق الـ API (بيشتغل على أي استضافة)."""
    import urllib.request, urllib.error
    token, repo = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPO")  # GITHUB_REPO=owner/name
    if not (token and repo):
        return "ضيف GITHUB_TOKEN و GITHUB_REPO (مثال: Abo-hegap/ai-agents-terminal) في الإعدادات."
    def call(method, path, body=None):
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/contents/{path}",
            method=method, data=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404 and method == "GET":
                return None
            raise
    done = []
    for p in sorted(WORKSPACE.rglob("*")):
        if not p.is_file() or p.name == ".gitkeep":
            continue
        path = "workspace/" + str(p.relative_to(WORKSPACE)).replace(os.sep, "/")
        body = {"message": message, "content": base64.b64encode(p.read_bytes()).decode()}
        old = call("GET", path)
        if old:
            body["sha"] = old["sha"]
        call("PUT", path, body)
        done.append(path)
    return "اترفع: " + ", ".join(done) if done else "مفيش ملفات في workspace لسه."


async def push(send, message="update from agents"):
    try:
        if os.getenv("GITHUB_REPO"):
            out = await asyncio.to_thread(api_push, message)
        else:
            out = await asyncio.to_thread(git, "add", "-A")
            out += await asyncio.to_thread(git, "commit", "-m", message)
            out += "\n" + await asyncio.to_thread(git, "push", auth=True)
    except Exception as e:
        out = f"فشل الرفع: {e}"
    await send("system", "info", out.strip())


async def run_task(text, send):
    await send("boss", "info", "بخطط المهمة...")
    raw = await ask("boss", text, send)
    try:
        plan = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    except Exception:
        plan = {"secretary": text, "dev": text}

    sec, dev = await asyncio.gather(
        ask("secretary", plan.get("secretary", text), send),
        ask("dev", plan.get("dev", text), send),
    )
    files = safe_write_files(dev)
    if files:
        await send("dev", "info", "اتكتبت الملفات: " + ", ".join(files))
        await send("system", "info", "اكتب /push عشان ترفع التعديلات على GitHub.")
    await send("boss", "info", "خلصنا. الشغل موزع على تابات السكرتير والمبرمج.")


@app.get("/")
async def index():
    return FileResponse(BASE / "index.html")


@app.websocket("/ws")
async def ws(socket: WebSocket):
    pw = os.getenv("ACCESS_PASSWORD")
    if pw and socket.query_params.get("pw") != pw:
        await socket.close(code=4401)
        return
    await socket.accept()

    async def send(agent, kind, text):
        await socket.send_text(json.dumps({"agent": agent, "kind": kind, "text": text}))

    await send("system", "info", "جاهز. المزودين المتاحين: " + ", ".join(
        f"{r}={'/'.join(available(r)) or 'لا شيء'}" for r in ROLES))
    try:
        while True:
            text = (await socket.receive_text()).strip()
            if text == "/push":
                await push(send)
            elif text == "/files":
                files = [str(p.relative_to(WORKSPACE)) for p in WORKSPACE.rglob("*") if p.is_file()]
                await send("system", "info", "\n".join(files) or "مفيش ملفات لسه")
            elif text:
                await run_task(text, send)
    except WebSocketDisconnect:
        pass
