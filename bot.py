import os
import json
import math
import asyncio
import datetime
from collections import defaultdict
from openai import OpenAI
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from duckduckgo_search import DDGS

load_dotenv()

# --- НАСТРОЙКА DEEPSEEK ---
client = OpenAI(
    base_url="https://api.deepseek.com",
    api_key=os.getenv("DEEPSEEK_API_KEY"),
)

# --- НАСТРОЙКА TELEGRAM (ДЛЯ ОБЛАКА) ---
bot = Bot(token=os.getenv("TELEGRAM_TOKEN"))
dp = Dispatcher()

# ... (дальше идет код с инструментами и обработчиками, его не трогаем)

user_histories = defaultdict(list)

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

def save_note(text: str) -> str:
    with open("note.txt", "a", encoding="utf-8") as f:
        f.write(text + "\n")
    return "Заметка сохранена."

def read_notes() -> str:
    try:
        with open("note.txt", "r", encoding="utf-8") as f:
            return f.read() or "Заметок пока нет."
    except FileNotFoundError:
        return "Файл с заметками не создан."

def get_current_time() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# Мы изменили функцию: теперь она не просто пишет файл, а возвращает его имя,
# чтобы бот в основном цикле понял, что этот файл нужно отправить.
def create_text_file(filename: str, content: str) -> str:
    """Создает текстовый файл и возвращает его имя для отправки."""
    safe_filename = "".join(c for c in filename if c.isalnum() or c in "._-")
    if not safe_filename.endswith(".txt"):
        safe_filename += ".txt"
        
    try:
        with open(safe_filename, "w", encoding="utf-8") as f:
            f.write(content)
        return safe_filename  # Возвращаем имя, чтобы потом отправить
    except Exception as e:
        return f"ERROR: {e}"

# Описание инструментов
tools = [
    {"type": "function", "function": {"name": "calculator", "description": "Математика", "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}},
    {"type": "function", "function": {"name": "web_search", "description": "Поиск в интернете", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "save_note", "description": "Сохранить заметку", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}},
    {"type": "function", "function": {"name": "read_notes", "description": "Прочитать заметки", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_current_time", "description": "Узнать текущую дату и время", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "create_text_file", "description": "Создать текстовый файл и отправить его пользователю в чат. Используй, если пользователь просит файл или документ.", "parameters": {"type": "object", "properties": {"filename": {"type": "string", "description": "Имя файла, например 'report'"}, "content": {"type": "string", "description": "Текст, который нужно записать в файл"}}, "required": ["filename", "content"]}}}
]

# --- ОБРАБОТЧИКИ TELEGRAM ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("Привет! Я твой ИИ-агент. Я умею искать в интернете, узнавать время, создавать файлы и присылать их тебе!")


# --- ОБРАБОТЧИКИ TELEGRAM ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("Привет! Я твой ИИ-агент. Напиши мне что-нибудь, и я постараюсь помочь. Я умею искать в интернете, считать, создавать файлы и вести учет расходов (если ты обновил код).")

@dp.message(Command("reset"))
async def cmd_reset(message: types.Message):
    user_histories[message.chat.id].clear()
    await message.answer("🧹 История диалога очищена. О чем поговорим с чистого листа?")

@dp.message()
async def handle_message(message: types.Message):
    chat_id = message.chat.id
    user_text = message.text
    
    # 1. Добавляем сообщение в память
    user_histories[chat_id].append({"role": "user", "content": user_text})
    
    # 2. Обрезаем память (оставляем 10 последних)
    if len(user_histories[chat_id]) > 10:
        user_histories[chat_id] = user_histories[chat_id][-10:]

    await message.answer("🤔 Думаю...")

    # 3. Формируем запрос к DeepSeek
    messages = [
        {"role": "system", "content": "Ты — полезный ИИ-агент. Отвечай коротко и по делу. Если нужно найти информацию — используй поиск. Если нужно посчитать — используй калькулятор."}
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

        # 4. Обработка вызова инструментов (с защитой от ошибки tool_calls)
        if msg.tool_calls:
            messages.append(msg) # Обязательно добавляем запрос ассистента
            
            for tool_call in msg.tool_calls:
                func_name = tool_call.function.name
                args = json.loads(tool_call.function.arguments)
                
                print(f"🔧 Бот использует инструмент: {func_name}({args})")
                
                # Защита: если инструмент упадет с ошибкой, бот не сломается
                try:
                    if func_name == "calculator":
                        result = calculator(**args)
                    elif func_name == "web_search":
                        result = web_search(**args)
                    elif func_name == "save_note":
                        result = save_note(**args)
                    elif func_name == "read_notes":
                        result = read_notes()
                    elif func_name == "get_current_time":
                        result = get_current_time()
                    elif func_name == "create_text_file":
                        result = create_text_file(**args)
                        if not str(result).startswith("ERROR"):
                            file_to_send = result
                    else:
                        result = "Неизвестный инструмент"
                except Exception as tool_err:
                    result = f"Ошибка выполнения инструмента: {tool_err}"
                
                # Обязательно отвечаем на каждый tool_call
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": str(result)
                })

            # Второй запрос, чтобы модель сформулировала ответ на основе данных
            second_response = client.chat.completions.create(
                model="deepseek-chat",
                messages=messages
            )
            final_answer = second_response.choices[0].message.content
        else:
            final_answer = msg.content

        # 5. Сохраняем ответ и отправляем пользователю
        user_histories[chat_id].append({"role": "assistant", "content": final_answer})
        await message.answer(final_answer)

        if file_to_send:
            from aiogram.types import FSInputFile
            document = FSInputFile(file_to_send)
            await message.answer_document(document, caption=f"📄 Вот ваш файл: {file_to_send}")

    except Exception as e:
        await message.answer(f"Произошла ошибка: {e}")
        # Важно: чтобы ошибка не ломала память навсегда
        user_histories[chat_id].append({"role": "assistant", "content": "Ошибка обработки запроса."})
# --- ОБРАБОТЧИК КАРТИНОК (VISION) ---
import base64

@dp.message(lambda message: message.photo or message.document)
async def handle_image(message: types.Message):
    # Определяем, что нам прислали (фото или документ-картинку)
    if message.photo:
        file_id = message.photo[-1].file_id # Берем картинку в макс. качестве
        file = await bot.get_file(file_id)
    elif message.document and message.document.mime_type.startswith("image/"):
        file_id = message.document.file_id
        file = await bot.get_file(file_id)
    else:
        await message.answer("Пожалуйста, отправь картинку или фото.")
        return

    await message.answer("👀 Смотрю на картинку...")

    # Скачиваем картинку во временный файл
    temp_filename = f"temp_{file_id}.jpg"
    await bot.download_file(file.file_path, destination=temp_filename)

    try:
        # Читаем картинку и кодируем в Base64
        with open(temp_filename, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode('utf-8')

        # Отправляем запрос в DeepSeek
                # Отправляем запрос в DeepSeek Vision
        response = client.chat.completions.create(
            model="deepseek-flash",  # Актуальная модель с поддержкой зрения
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Что изображено на этой картинке? Опиши подробно."},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{encoded_string}"
                            }
                        }
                    ]
                }
            ]
        )
        answer = response.choices[0].message.content
        await message.answer(f"🖼️ Вот что я вижу:\n\n{answer}")

    except Exception as e:
        await message.answer(f"Ошибка при анализе картинки: {e}")
    finally:
        # Удаляем временный файл, чтобы не засорять сервер
        if os.path.exists(temp_filename):
            os.remove(temp_filename)

# --- ЗАПУСК ---
async def main():
    print("Бот запущен! Нажми Ctrl+C для остановки.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
# --- ЗАПУСК ---
async def main():
    print("Бот запущен! Нажми Ctrl+C для остановки.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())