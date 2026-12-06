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
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def create_text_file(filename: str, content: str) -> str:
    safe_filename = "".join(c for c in filename if c.isalnum() or c in "._-")
    if not safe_filename.endswith(".txt"):
        safe_filename += ".txt"
    try:
        with open(safe_filename, "w", encoding="utf-8") as f:
            f.write(content)
        return safe_filename
    except Exception as e:
        return f"ERROR: {e}"

# Описание инструментов
tools = [
    {"type": "function", "function": {"name": "calculator", "description": "Математика", "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}},
    {"type": "function", "function": {"name": "web_search", "description": "Поиск в интернете", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "add_db_note", "description": "Сохранить заметку в базу данных", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}},
    {"type": "function", "function": {"name": "read_db_notes", "description": "Прочитать все заметки из базы данных", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_current_time", "description": "Узнать текущую дату и время", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "create_text_file", "description": "Создать текстовый файл и отправить его пользователю в чат.", "parameters": {"type": "object", "properties": {"filename": {"type": "string"}, "content": {"type": "string"}}, "required": ["filename", "content"]}}},
    {"type": "function", "function": {"name": "set_reminder", "description": "Поставить напоминание на конкретную дату и время.", "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "target_datetime_str": {"type": "string"}}, "required": ["text", "target_datetime_str"]}}}
]

# --- ОБРАБОТЧИКИ TELEGRAM ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("Привет! Я твой ИИ-агент. Напиши, и я постараюсь помочь.")

@dp.message(Command("reset"))
async def cmd_reset(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("🧹 История диалога очищена.")

@dp.message()
async def handle_message(message: types.Message):
    chat_id = message.chat.id
    user_text = message.text
    
    user_histories[chat_id].append({"role": "user", "content": user_text})
    if len(user_histories[chat_id]) > 10:
        user_histories[chat_id] = user_histories[chat_id][-10:]

    await message.answer("🤔 Думаю...")

    messages = [
        {"role": "system", "content": "Ты — полезный ИИ-агент. Отвечай коротко и по делу. Если нужно напомнить — используй set_reminder. ВАЖНО: всегда передавай дату в формате 'ГГГГ-ММ-ДД ЧЧ:ММ'."}
    ] + user_histories[chat_id]

    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=messages,
            tools=tools,
            tool_choice="auto"
        )
        msg = response.choices[0].message
        file_to_send = None

        # --- ЗАЩИТА И ПАРСИНГ БАГА DEEPSEEK ---
        if msg.content and "DSML" in msg.content:
            if "set_reminder" in msg.content:
                text_match = re.search(r'name="(reminder_text|text)" string="true">([^<]+)<', msg.content)
                reminder_text = text_match.group(2).strip() if text_match else "Напоминание"
                
                date_match = re.search(r'name="(reminder_datetime|target_datetime_str|datetime)" string="true">([^<]+)<', msg.content)
                
                if date_match:
                    target_time = date_match.group(2).strip()
                    result = add_reminder(chat_id, reminder_text, target_time)
                    await message.answer(result)
                    return
                else:
                    await message.answer("⚠️ Не смог распознать время. Напиши, например: 'Напомни 2026-12-06 15:30 выпить воды'.")
                    return
            
            await message.answer("⚠️ Произошел сбой в модели. Попробуй переформулировать запрос.")
            return

        if msg.tool_calls:
            messages.append(msg)
            for tool_call in msg.tool_calls:
                func_name = tool_call.function.name
                args = json.loads(tool_call.function.arguments)
                
                print(f"🔧 Бот использует инструмент: {func_name}({args})")
                
                try:
                    if func_name == "calculator":
                        result = calculator(**args)
                    elif func_name == "web_search":
                        result = web_search(**args)
                    elif func_name == "add_db_note":
                        result = add_db_note(**args)
                    elif func_name == "read_db_notes":
                        result = read_db_notes()
                    elif func_name == "get_current_time":
                        result = get_current_time()
                    elif func_name == "create_text_file":
                        result = create_text_file(**args)
                        if not str(result).startswith("ERROR"):
                            file_to_send = result
                    elif func_name == "set_reminder":
                        result = add_reminder(chat_id, **args)
                    else:
                        result = "Неизвестный инструмент"
                except Exception as tool_err:
                    result = f"Ошибка выполнения инструмента: {tool_err}"
                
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

        if file_to_send:
            from aiogram.types import FSInputFile
            document = FSInputFile(file_to_send)
            await message.answer_document(document, caption=f"📄 Вот ваш файл: {file_to_send}")

    except Exception as e:
        await message.answer(f"Произошла ошибка: {e}")
        user_histories[chat_id].append({"role": "assistant", "content": "Ошибка обработки запроса."})

# --- ЗАПУСК ---
async def main():
    scheduler.start()
    print("Бот запущен! Нажми Ctrl+C для остановки.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())