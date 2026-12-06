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
        if target_time < datetime.datetime.now():
            return "Ошибка: указанное время уже прошло."
        scheduler.add_job(send_reminder, 'date', run_date=target_time, args=[chat_id, text])
        return f"Ок, напомню {target_time.strftime('%d.%m.%Y в %H:%M')}: '{text}'"
    except ValueError:
        return "Ошибка: неверный формат даты."

# Память
user_histories = defaultdict(list)

# --- БАЗА ДАННЫХ ДЛЯ ЗАМЕТОК ---
def init_notes_db():
    conn = sqlite3.connect('notes.db')
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, date TEXT)''')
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
    if not rows: return "Заметок пока нет."
    result = "📝 Твои заметки:\n"
    for row in rows:
        result += f"{row[0]}. [{row[2]}] {row[1]}\n"
    return result

# --- ИНСТРУМЕНТЫ ---
def calculator(expression: str) -> str:
    try:
        allowed = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
        return str(eval(expression, {"__builtins__": {}}, allowed))
    except Exception as e: return f"Ошибка вычисления: {e}"

def web_search(query: str) -> str:
    try:
        results = DDGS().text(query, max_results=3)
        if not results: return "Ничего не найдено."
        return "\n\n".join([f"Заголовок: {r['title']}\nТекст: {r['body']}" for r in results])
    except Exception as e: return f"Ошибка поиска: {e}"

def get_current_time() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def create_text_file(filename: str, content: str) -> str:
    safe_filename = "".join(c for c in filename if c.isalnum() or c in "._-")
    if not safe_filename.endswith(".txt"): safe_filename += ".txt"
    try:
        with open(safe_filename, "w", encoding="utf-8") as f: f.write(content)
        return safe_filename
    except Exception as e: return f"ERROR: {e}"

# Описание инструментов (оставляем для совместимости)
tools = [
    {"type": "function", "function": {"name": "calculator", "description": "Математика", "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}},
    {"type": "function", "function": {"name": "web_search", "description": "Поиск в интернете", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "add_db_note", "description": "Сохранить заметку", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}},
    {"type": "function", "function": {"name": "read_db_notes", "description": "Прочитать заметки", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_current_time", "description": "Узнать время", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "create_text_file", "description": "Создать файл", "parameters": {"type": "object", "properties": {"filename": {"type": "string"}, "content": {"type": "string"}}, "required": ["filename", "content"]}}},
    {"type": "function", "function": {"name": "set_reminder", "description": "Напоминание", "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "target_datetime_str": {"type": "string"}}, "required": ["text", "target_datetime_str"]}}}
]

# --- ОБРАБОТЧИКИ ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("Привет! Я твой ИИ-агент. Напиши мне что-нибудь!")

@dp.message(Command("reset"))
async def cmd_reset(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("🧹 История очищена.")

@dp.message()
async def handle_message(message: types.Message):
    chat_id = message.chat.id
    user_text = message.text
    user_histories[chat_id].append({"role": "user", "content": user_text})
    
    if len(user_histories[chat_id]) > 10:
        user_histories[chat_id] = user_histories[chat_id][-10:]

    await message.answer("🤔 Думаю...")

    messages = [
        {"role": "system", "content": "Ты — полезный ИИ-агент. Отвечай коротко. Если просят напомнить — пиши время в формате ГГГГ-ММ-ДД ЧЧ:ММ."}
    ] + user_histories[chat_id]

    try:
        # ОТКЛЮЧАЕМ авто-вызов инструментов, чтобы не было бага DSML
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=messages,
            tools=tools,
            tool_choice="none" # <--- ГЛАВНОЕ ИСПРАВЛЕНИЕ
        )
        msg = response.choices[0].message
        answer_text = msg.content
        file_to_send = None

        # --- РУЧНОЙ ПАРСИНГ ОТВЕТА (ЕСЛИ МОДЕЛЬ ВСЁ РАВНО СЛОМАЛАСЬ) ---
        if "set_reminder" in answer_text:
            # Ищем дату в тексте
            match = re.search(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2})', answer_text)
            if match:
                target_time = match.group(1)
                # Ищем текст напоминания (всё, что в кавычках или после "напомнить")
                text_match = re.search(r'напомнить\s+(.*?)(?:в|\d{4})', answer_text, re.IGNORECASE)
                reminder_text = text_match.group(1).strip() if text_match else "Напоминание"
                
                result = add_reminder(chat_id, reminder_text, target_time)
                await message.answer(result)
                return # Выходим
            else:
                await message.answer("⚠️ Я понял, что нужно напомнить, но не смог распознать дату. Напиши её четко: '2026-12-06 15:00'.")
                return

        if "calculator" in answer_text:
            match = re.search(r'(\d+[\+\-\*\/]\d+)', answer_text)
            if match:
                result = calculator(match.group(1))
                await message.answer(f"🧮 Результат: {result}")
                return

        # Если ничего не сломалось — просто отвечаем
        user_histories[chat_id].append({"role": "assistant", "content": answer_text})
        await message.answer(answer_text)

    except Exception as e:
        await message.answer(f"Произошла ошибка: {e}")

# --- ЗАПУСК ---
async def main():
    scheduler.start()
    print("Бот запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())