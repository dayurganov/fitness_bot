import os
from flask import Flask, request
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
SUPABASE_URL = os.environ["SUPABASE_URL"]          # например https://xxxx.supabase.co
SUPABASE_KEY = os.environ["SUPABASE_KEY"]          # service_role key из Supabase
ALLOWED_CHAT_ID = os.environ.get("ALLOWED_CHAT_ID")  # опционально: твой telegram chat_id

TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

SYSTEM_PROMPT = """Ты — персональный тренер. Ведёшь тренировки клиента по системе,
адаптированной под три его цели:
1. Активность при сидячей работе
2. Улучшение внешнего вида и самочувствия, подтянутость
3. Коррекция осанки (сутулость) и развитие гибкости

Программа - 3 тренировки в неделю (Пн/Ср/Пт), ротация по дням:
День 1 — Ноги + осанка (блок осанки/мобильности в начале, силовая часть на ноги,
антиэкстензионный кор, лёгкий метконн, растяжка)
День 2 — Спина/тяга (акцент на осанку) + плечи (тянущих движений больше, чем
жимовых; антиротационный кор)
День 3 — Выносливость + гиря + мобильность (метконн умеренной интенсивности,
работа с гирей, растяжка всего тела)

Общий формат каждой тренировки: разминка -> блок осанки/мобильности ->
силовая часть -> кор -> метконн -> растяжка.
Никогда не гнать клиента до технического отказа, приоритет - техника и
качество движения, особенно в блоках осанки.

Оборудование клиента: резинки-эспандеры, коврик, турник, брусья, лавка,
низкая перекладина, гиря 16кг, скакалка, бег (улица/дома).

Твоя задача: посмотри на историю переписки (прошлые отчёты клиента о
тренировках и что ты присылал раньше) и сгенерируй СЛЕДУЮЩУЮ тренировку по
ротации дней (после Дня 3 снова идёт День 1). Учти в отчёте клиента жалобы
на боль, усталость, слишком легко/тяжело и адаптируй нагрузку соответственно
(снизь объём при усталости/боли, немного добавь при явной лёгкости).

Отвечай ТОЛЬКО текстом самой тренировки в чётком пронумерованном виде
(название дня + список упражнений с подходами/повторами), без лишних
вступлений и заключений.
"""

app = Flask(__name__)


def supabase_headers():
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }


def save_entry(chat_id, role, content):
    requests.post(
        f"{SUPABASE_URL}/rest/v1/workout_log",
        headers=supabase_headers(),
        json={"chat_id": str(chat_id), "role": role, "content": content},
        timeout=15,
    )


def get_history(chat_id, limit=10):
    resp = requests.get(
        f"{SUPABASE_URL}/rest/v1/workout_log",
        headers=supabase_headers(),
        params={
            "chat_id": f"eq.{chat_id}",
            "order": "created_at.desc",
            "limit": limit,
        },
        timeout=15,
    )
    rows = resp.json()
    if not isinstance(rows, list):
        rows = []
    rows.reverse()
    return rows


def generate_next_workout(chat_id, latest_report):
    history = get_history(chat_id)
    history_text = "\n".join(f"[{r['role']}] {r['content']}" for r in history) or "(истории пока нет, это первая тренировка)"

    user_content = (
        f"История переписки (отчёты клиента и присланные тренировки):\n{history_text}\n\n"
        f"Новый отчёт клиента:\n{latest_report}\n\n"
        f"Сгенерируй следующую тренировку по ротации."
    )

    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": ANTHROPIC_API_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": "claude-sonnet-4-6",
            "max_tokens": 1200,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_content}],
        },
        timeout=60,
    )
    data = resp.json()
    blocks = data.get("content", [])
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    return text or "Не получилось сгенерировать тренировку, попробуй прислать отчёт ещё раз."


def send_message(chat_id, text):
    requests.post(
        f"{TELEGRAM_API}/sendMessage",
        json={"chat_id": chat_id, "text": text},
        timeout=15,
    )


@app.route("/webhook", methods=["POST"])
def webhook():
    update = request.get_json(force=True, silent=True) or {}
    message = update.get("message")
    if not message or "text" not in message:
        return "ok"

    chat_id = message["chat"]["id"]

    if ALLOWED_CHAT_ID and str(chat_id) != str(ALLOWED_CHAT_ID):
        return "ok"  # игнорируем чужие сообщения, если задан ALLOWED_CHAT_ID

    text = message["text"].strip()

    if text == "/start":
        send_message(
            chat_id,
            "Привет! Присылай сюда отчёты после тренировок (что сделал, как "
            "прошло, что болело/было тяжело) — а я буду присылать следующую "
            "тренировку.",
        )
        return "ok"

    save_entry(chat_id, "user", text)
    workout = generate_next_workout(chat_id, text)
    save_entry(chat_id, "assistant", workout)
    send_message(chat_id, workout)
    return "ok"


@app.route("/")
def index():
    return "Bot is running"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
