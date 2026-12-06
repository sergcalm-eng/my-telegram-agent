import os
import json
import math
import asyncio
import datetime
import sqlite3
import re
from collections import defaultdict
from openai import OpenAI
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from duckduckgo_search import DDGS
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytz
load_dotenv()

# --- НАСТРОЙКА DEEPSEEK ---
client = OpenAI(
    base_url="https://api.deepseek.com",
    api_key=os.getenv("DEEPSEEK_API_KEY"),
)

# --- НАСТРОЙКА TELEGRAM (ЧЕРЕЗ CLOUDFLARE) ---
WORKER_URL = "https://tg-proxy.serg-calm.workers.dev"
api_server = TelegramAPIServer.from_base(WORKER_URL)
session = AiohttpSession(api=api_server)
bot = Bot(token=os.getenv("TELEGRAM_TOKEN"), session=session)
dp = Dispatcher()

# --- ПЛАНИРОВЩИК ЗАДАЧ ---
scheduler = AsyncIOScheduler()

async def send_reminder(chat_id: int, text: str):
    await bot.send_message(chat_id, f"🔔 Напоминание: {text}")

def add_reminder(chat_id: int, text: str, target_datetime_str: str) -> str:
    try:
        target_time = datetime.datetime.strptime(target_datetime_str, "%Y-%m-%d %H:%M")
                # Корректировка на московское время (UTC+3)
        target_time = target_time + datetime.timedelta(hours=3)
        if target_time < datetime.datetime.now():
            return "Ошибка: указанное время уже прошло."
        scheduler.add_job(send_reminder, 'date', run_date=target_time, args=[chat_id, text])
        return f"Ок, напомню {target_time.strftime('%d.%m.%Y в %H:%M')}: '{text}'"
    except ValueError:
        return "Ошибка: неверный формат даты. Используй 'ГГГГ-ММ-ДД ЧЧ:ММ'."

# Память для каждого пользователя
user_histories = defaultdict(list)

# --- БАЗА ДАННЫХ ДЛЯ ЗАМЕТОК ---
def init_notes_db():
    conn = sqlite3.connect('notes.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT,
            date TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_notes_db()

def add_db_note(text: str) -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    conn = sqlite3.connect('notes.db')
    cursor = conn.cursor()
    cursor.execute('INSERT INTO notes (text, date) VALUES (?, ?)', (text, now))
    conn.commit()
    conn.close()
    return f"Заметка сохранена в базе: '{text}'"

def read_db_notes() -> str:
    conn = sqlite3.connect('notes.db')
    cursor = conn.cursor()
    cursor.execute('SELECT id, text, date FROM notes ORDER BY id DESC')
    rows = cursor.fetchall()
    conn.close()
    if not rows:
        return "Заметок пока нет."
    result = "📝 Твои заметки:\n"
    for row in rows:
        result += f"{row[0]}. [{row[2]}] {row[1]}\n"
    return result

# --- ИНСТРУМЕНТЫ АГЕНТА ---
def calculator(expression: str) -> str:
    try:
        allowed = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
        return str(eval(expression, {"__builtins__": {}}, allowed))
    except Exception as e:
        return f"Ошибка вычисления: {e}"

def web_search(query: str) -> str:
    try:
        results = DDGS().text(query, max_results=3)
        if not results:
            return "Ничего не найдено."
        return "\n\n".join([f"Заголовок: {r['title']}\nТекст: {r['body']}" for r in results])
    except Exception as e:
        return f"Ошибка поиска: {e}"

def get_current_time() -> str:
    moscow_tz = pytz.timezone('Europe/Moscow')
    now = datetime.datetime.now(moscow_tz)
    return now.strftime("%Y-%m-%d %H:%M:%S")

# Описание инструментов (мы оставили их для поиска и т.д., но напоминания обрабатываем сами)
tools = [
    {"type": "function", "function": {"name": "web_search", "description": "Поиск в интернете", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}
]

# --- ОБРАБОТЧИКИ TELEGRAM ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("Привет! Я твой ИИ-агент. Напиши, и я постараюсь помочь. Я умею искать в интернете, считать, вести заметки и ставить напоминания.")

@dp.message(Command("reset"))
async def cmd_reset(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("🧹 История диалога очищена.")
@dp.message()
async def handle_message(message: types.Message):
    chat_id = message.chat.id
    user_text = message.text
    
    # --- 0. ПЕРЕХВАТ ВРЕМЕНИ (БЕЗ DEEPSEEK) ---
    if ("сколько" in user_text.lower() and "врем" in user_text.lower()) or ("по москве" in user_text.lower()):
        moscow_tz = pytz.timezone('Europe/Moscow')
        now = datetime.datetime.now(moscow_tz)
        time_str = now.strftime("%H:%M:%S, %d.%m.%Y")
        await message.answer(f"🕒 Сейчас {time_str}")
        return
    # ------------------------------------------

    # --- 1. ПЕРЕХВАТ НАПОМИНАНИЙ (БЕЗ УЧАСТИЯ DEEPSEEK) ---
    if "напомни" in user_text.lower():
        # Ищем текст
        text_match = re.search(r'напомни(?: мне)?(.*?)(?: через| в| \d|$)', user_text, re.IGNORECASE)
        reminder_text = text_match.group(1).strip() if text_match else "Напоминание"
        
        # Ищем через сколько минут
        min_match = re.search(r'через (\d+) (?:минут|мин)', user_text, re.IGNORECASE)
        if min_match:
            minutes = int(min_match.group(1))
            target_time = datetime.datetime.now() + datetime.timedelta(minutes=minutes, hours=3)
            target_str = target_time.strftime("%Y-%m-%d %H:%M")
            result = add_reminder(chat_id, reminder_text, target_str)
            await message.answer(result)
            return
            
        # Ищем конкретную дату
        date_match = re.search(r'(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})', user_text)
        if date_match:
            target_str = f"{date_match.group(1)} {date_match.group(2)}"
            result = add_reminder(chat_id, reminder_text, target_str)
            await message.answer(result)
            return

        await message.answer("Не понял время. Скажи, например: 'Напомни через 5 минут выпить воды' или 'Напомни 2026-12-06 15:30 пойти на обед'.")
        return
    # -----------------------------------------------------

    # --- 2. ОБЫЧНЫЙ ДИАЛОГ С DEEPSEEK ---
    user_histories[chat_id].append({"role": "user", "content": user_text})
    if len(user_histories[chat_id]) > 10:
        user_histories[chat_id] = user_histories[chat_id][-10:]

    await message.answer("🤔 Думаю...")

    messages = [
        {"role": "system", "content": "Ты — полезный ИИ-агент. Отвечай коротко. Если нужен поиск — используй web_search."}
    ] + user_histories[chat_id]

    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=messages,
            tools=tools,
            tool_choice="auto"
        )
        msg = response.choices[0].message

        if msg.tool_calls:
            messages.append(msg)
            for tool_call in msg.tool_calls:
                func_name = tool_call.function.name
                args = json.loads(tool_call.function.arguments)
                
                if func_name == "web_search":
                    result = web_search(**args)
                else:
                    result = "Неизвестный инструмент"
                
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": str(result)
                })

            second_response = client.chat.completions.create(
                model="deepseek-chat",
                messages=messages
            )
            final_answer = second_response.choices[0].message.content
        else:
            final_answer = msg.content

        user_histories[chat_id].append({"role": "assistant", "content": final_answer})
        await message.answer(final_answer)

    except Exception as e:
        await message.answer(f"Произошла ошибка: {e}")

# --- ЗАПУСК ---
async def main():
    scheduler.start()
    print("Бот запущен! Нажми Ctrl+C для остановки.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())