import asyncio
import logging
import random
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

# --------------------------------------------------------
# Вставь сюда свой токен
# --------------------------------------------------------
TOKEN = "8160118143:AAG0zZ1a6WrxsZuUzND6HKtxIKowojbG_sI"

# --------------------------------------------------------
# Константы / Состояния ConversationHandler
# --------------------------------------------------------
# Состояния машины состояний (ConversationHandler)
EDIT_TIME = 1
EDIT_TEXT_CHOICE = 2
ADD_GOAL_TEXT = 3
ADD_GOAL_DIFFICULTY = 4
COMPLETE_GOAL = 5
DELETE_GOAL = 6
SORT_ACTIVE_GOALS = 7
SORT_COMPLETED_GOALS = 8

# Заглушки / Тексты
DEFAULT_SCHEDULE_TIME = "09:00"
TEMPLATE_MESSAGE = "Дима, ты станешь миллионером в 2026 году, я в тебя верю!"
MOTIVATIONAL_PHRASES = [
    "Дима, каждое твое усилие — это шаг к миллиону!",
    "Великие дела начинаются с веры в себя. Ты справишься, Дима!",
    "2026 год ждет своего героя. Это будешь ты, Дима.",
    "Сложность — это лишь ступенька. Ты уже на пути к успеху.",
    "Твои цели достойны достижения. Не останавливайся!",
    "Каждое утро — шанс изменить всё. Действуй, Дима!"
]
GOAL_ADDITION_PROMPT = "Цель — это мечта с дедлайном! Напиши свою цель на сейчас:"
GOAL_COMPLETED_REACTION = "Невероятно! Ты справился! Каждая выполненная цель приближает тебя к величию!"

# Пул задач (jobs) по пользователям: user_id -> Job
user_jobs: Dict[int, object] = {}

# Включаем логирование
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# --------------------------------------------------------
# Вспомогательные функции
# --------------------------------------------------------
def ensure_user_data(context: ContextTypes.DEFAULT_TYPE):
    """
    Проверяет и инициализирует данные пользователя.
    """
    if not context.user_data:
        return {}
        
    context.user_data.setdefault('schedule_time', DEFAULT_SCHEDULE_TIME)
    context.user_data.setdefault('message_mode', 'template')
    context.user_data.setdefault('goals', [])
    context.user_data.setdefault('completed_goals', [])
    context.user_data.setdefault('waiting_for_confirmation', False)
    context.user_data.setdefault('_active_menu_id', None)
    
    return context.user_data


async def clean_up_conversation(context: ContextTypes.DEFAULT_TYPE):
    """
    Удаляет промежуточные сообщения, сохраненные для очистки чата.
    """
    if '_clean_up_chat_id' in context.user_data and '_clean_up_messages' in context.user_data:
        chat_id = context.user_data.pop('_clean_up_chat_id')
        messages_to_delete = context.user_data.pop('_clean_up_messages')
        
        for msg_id in reversed(messages_to_delete):
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
            except Exception:
                pass
    
    context.user_data.pop('_pivot_message_id', None)


async def send_or_edit_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    """
    Гарантирует, что в чате остается только одно Главное меню.
    Удаляет старое активное меню и отправляет новое.
    """
    chat_id = update.effective_chat.id
    old_menu_id = context.user_data.pop('_active_menu_id', None)
    
    # 1. Удаляем старое активное меню (если оно не было удалено/отредактировано ранее)
    if old_menu_id:
        try:
            # Исключаем сообщения, которые были отправлены по времени, они не должны удаляться
            if '_last_daily_message_id' not in context.user_data or old_menu_id != context.user_data['_last_daily_message_id']:
                await context.bot.delete_message(chat_id=chat_id, message_id=old_menu_id)
        except Exception:
            pass

    # 2. Отправляем новое Главное меню и сохраняем его ID
    sent_message = await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=build_main_menu())
    context.user_data['_active_menu_id'] = sent_message.message_id


def build_main_menu() -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton("✏️ Редактировать", callback_data="edit")],
        [InlineKeyboardButton("👤 Профиль", callback_data="profile"),
         InlineKeyboardButton("🎯 Цели", callback_data="goals")],
    ]
    return InlineKeyboardMarkup(kb)

def build_edit_menu() -> InlineKeyboardMarkup:
    kb = [
        [InlineKeyboardButton("Назад", callback_data="back")],
        [InlineKeyboardButton("🕐 Время", callback_data="set_time")],
        [InlineKeyboardButton("📝 Текст", callback_data="set_text")],
    ]
    return InlineKeyboardMarkup(kb)

def build_goals_menu(user_data: Dict) -> InlineKeyboardMarkup:
    # --- ИЗМЕНЕНИЕ: Кнопка "Список целей" теперь всегда присутствует ---
    kb = [[InlineKeyboardButton("Назад", callback_data="back")],
          [InlineKeyboardButton("➕ Добавить цель", callback_data="add_goal")],
          [InlineKeyboardButton("📋 Список целей", callback_data="list_goals")]]
    # ----------------------------------------------------------------
    return InlineKeyboardMarkup(kb)

def build_active_goals_list_menu(has_completed_goals: bool):
    """Меню для активных целей"""
    kb = [
        [InlineKeyboardButton("Назад", callback_data="goals")],
        [InlineKeyboardButton("✅ Выполнить цель", callback_data="complete_goal"),
         InlineKeyboardButton("❌ Удалить цель", callback_data="delete_goal")],
        [InlineKeyboardButton("📈 Сортировка", callback_data="sort_active_goals")]
    ]
    if has_completed_goals:
        kb.append([InlineKeyboardButton("🏆 Выполненные цели", callback_data="completed_goals")])
    return InlineKeyboardMarkup(kb)

def build_completed_goals_list_menu():
    """Меню для выполненных целей"""
    kb = [
        [InlineKeyboardButton("Назад", callback_data="list_goals")],
        [InlineKeyboardButton("📈 Сортировка", callback_data="sort_completed_goals")]
    ]
    return InlineKeyboardMarkup(kb)


def format_goals_list(goals: List[Dict]) -> str:
    """
    Форматирует список целей: ID - ⭐Diff - "_Text_"
    """
    if not goals:
        return "Список целей пуст."
    
    lines = []
    for index, g in enumerate(goals):
        display_id = index + 1
        lines.append(f"{display_id} - ⭐{g['difficulty']} - \"_{g['text']}_\"")
    
    return "\n".join(lines)

def filter_and_sort_goals(goals: List[Dict], difficulties: List[int]) -> List[Dict]:
    """
    Фильтрует и сортирует цели. Сортировка по возрастанию сложности, затем по тексту.
    """
    if not difficulties:
        # Если не заданы сложности, сортируем все активные цели по сложности
        return sorted(goals, key=lambda x: (x['difficulty'], x['text']))

    # Фильтруем по заданным сложностям
    filtered = [g for g in goals if g['difficulty'] in difficulties]
    
    # Сортируем: сначала по сложности (чтобы 1 были до 10), затем по тексту
    return sorted(filtered, key=lambda x: (x['difficulty'], x['text']))


def schedule_job_for_user(context: ContextTypes.DEFAULT_TYPE, user_id: int):
    """
    Создает/перезапускает ежедневную задачу.
    """
    old_job = user_jobs.get(user_id)
    if old_job:
        try:
            old_job.schedule_removal()
        except Exception:
            logger.exception("Ошибка при удалении старой job")

    user_data = context.user_data
    time_str = user_data['schedule_time']
    
    try:
        hh, mm = map(int, time_str.split(":"))
    except Exception:
        hh, mm = 9, 0

    now = datetime.now()
    next_send = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if next_send <= now:
        next_send += timedelta(days=1)
    delay_seconds = (next_send - now).total_seconds()

    job = context.job_queue.run_repeating(
        send_daily_message,
        interval=24 * 3600,
        first=delay_seconds,
        data={'user_id': user_id},
    )
    user_jobs[user_id] = job
    logger.info(f"Scheduled job for user {user_id} at {time_str} (in {delay_seconds}s)")

# --------------------------------------------------------
# Обработчики — Главное меню / старт
# --------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user_data(context) 

    schedule_job_for_user(context, user.id)

    text = "Привет! Я — бот-мотиватор. Выбери действие:"
    await send_or_edit_main_menu(update, context, text)

# --------------------------------------------------------
# Обработчики — Навигация / Профиль
# --------------------------------------------------------
async def edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.message.edit_text("Меню редактирования:", reply_markup=build_edit_menu())

async def profile_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    ud = ensure_user_data(context)
    
    text = (
        f"Ваши настройки:\n"
        f"⏰ Время уведомлений: {ud['schedule_time']}\n"
        f"📝 Режим текста: {ud['message_mode']}\n"
        f"🎯 Активных целей: {len(ud['goals'])}"
    )
    await query.message.edit_text(text, reply_markup=build_main_menu())

async def back_to_main(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    await clean_up_conversation(context) 

    await query.message.edit_text("Главное меню:", reply_markup=build_main_menu())
    context.user_data['_active_menu_id'] = query.message.message_id 

# --------------------------------------------------------
# Обработчики — Редактирование времени и текста
# --------------------------------------------------------
async def trigger_set_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("Введите новое время в формате ЧЧ:ММ (например, 12:00):", reply_markup=None)
    
    context.user_data['_clean_up_chat_id'] = query.message.chat_id
    context.user_data['_pivot_message_id'] = query.message.message_id 
    context.user_data['_clean_up_messages'] = []
    
    return EDIT_TIME

async def save_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message.text.strip()
    user_id = update.effective_user.id
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.pop('_pivot_message_id', None)
    
    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)

    try:
        hh, mm = map(int, msg.split(":"))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
    except Exception:
        error_msg = await update.message.reply_text("Неверный формат времени. Попробуй ещё раз в формате ЧЧ:ММ.")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        return EDIT_TIME

    ud = ensure_user_data(context)
    ud['schedule_time'] = f"{hh:02d}:{mm:02d}"
    schedule_job_for_user(context, user_id)

    await clean_up_conversation(context) 

    text = f"✅ Время обновлено! Сообщение будет приходить в {ud['schedule_time']}"
    
    try:
        if pivot_msg_id:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text=text,
                reply_markup=build_edit_menu()
            )
            context.user_data['_active_menu_id'] = pivot_msg_id
    except Exception:
         await update.message.reply_text(text, reply_markup=build_edit_menu())

    return ConversationHandler.END

async def trigger_set_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.message.edit_text("Выберите тип текста:", reply_markup=build_text_choice_menu())
    return EDIT_TEXT_CHOICE

async def set_text_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    choice = query.data
    ud = ensure_user_data(context)
    
    if choice == 'text_template':
        ud['message_mode'] = 'template'
        await query.message.edit_text("✅ Установлен шаблонный текст.", reply_markup=build_edit_menu())
    else:
        ud['message_mode'] = 'smart'
        await query.message.edit_text("✅ Установлен 'умный' текст (случайная мотивация).", reply_markup=build_edit_menu())
    
    context.user_data['_active_menu_id'] = query.message.message_id
    
    return ConversationHandler.END

# --------------------------------------------------------
# Обработчики — Цели (Goals)
# --------------------------------------------------------
async def goals_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    ud = ensure_user_data(context)
    await query.message.edit_text("Меню целей:", reply_markup=build_goals_menu(ud))

async def add_goal_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text(GOAL_ADDITION_PROMPT)
    
    context.user_data['_clean_up_chat_id'] = query.message.chat_id
    context.user_data['_pivot_message_id'] = query.message.message_id 
    context.user_data['_clean_up_messages'] = []
    
    return ADD_GOAL_TEXT

async def add_goal_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.get('_pivot_message_id')

    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)

    if not text:
        error_msg = await update.message.reply_text("Текст цели пустой. Напиши пожалуйста цель.")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        return ADD_GOAL_TEXT
    
    context.user_data['_new_goal_text'] = text
    
    if pivot_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text="Оцени сложность цели от 1 (легко) до 10 (невероятно сложно)."
            )
        except Exception:
             pass 
    
    return ADD_GOAL_DIFFICULTY

async def add_goal_difficulty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.pop('_pivot_message_id', None)
    
    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)

    try:
        d = int(update.message.text.strip())
        if not (1 <= d <= 10):
            raise ValueError
    except Exception:
        error_msg = await update.message.reply_text("Пожалуйста, введи число от 1 до 10.")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        return ADD_GOAL_DIFFICULTY

    ud = ensure_user_data(context)
    text = context.user_data.pop('_new_goal_text', "Без названия цели")
    
    max_id = max([g.get('goal_id', 0) for g in ud['goals']] + [g.get('goal_id', 0) for g in ud['completed_goals']] + [0])
    goal = {'goal_id': max_id + 1, 'text': text, 'difficulty': d}
    ud['goals'].append(goal)
    ud['goals'].sort(key=lambda x: x['difficulty'], reverse=True)

    await clean_up_conversation(context)
    
    text = "✅ Цель добавлена!"
    if pivot_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text=text,
                reply_markup=build_goals_menu(ud)
            )
            context.user_data['_active_menu_id'] = pivot_msg_id
        except Exception:
             await update.message.reply_text(text, reply_markup=build_goals_menu(ud))
    else:
        await update.message.reply_text(text, reply_markup=build_goals_menu(ud))

    return ConversationHandler.END

async def list_goals(callback_update: Update, context: ContextTypes.DEFAULT_TYPE, goals_list: Optional[List[Dict]] = None, title: str = "Список активных целей", is_completed: bool = False):
    """
    Универсальная функция для отображения списка целей (активных или выполненных).
    """
    query = callback_update.callback_query
    await query.answer()
    ud = ensure_user_data(context)
    
    if goals_list is None:
        goals_list = ud['completed_goals'] if is_completed else ud['goals']
        
    text_content = format_goals_list(goals_list)
    
    if is_completed:
        text = f"🏆 {title}:\n\n{text_content}"
        kb = build_completed_goals_list_menu()
    else:
        text = f"📋 {title}:\n\n{text_content}"
        kb = build_active_goals_list_menu(bool(ud['completed_goals']))

    await query.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
    context.user_data['_active_menu_id'] = query.message.message_id

async def goals_list_wrapper(callback_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обертка для отображения списка АКТИВНЫХ целей."""
    await list_goals(callback_update, context, goals_list=None, title="Список активных целей", is_completed=False)

async def completed_goals_wrapper(callback_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обертка для отображения списка ВЫПОЛНЕННЫХ целей."""
    await list_goals(callback_update, context, goals_list=None, title="Выполненные цели", is_completed=True)


async def complete_goal_entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("Введи порядковые номера целей для выполнения (через пробел), как они указаны в списке:")
    
    context.user_data['_clean_up_chat_id'] = query.message.chat_id
    context.user_data['_pivot_message_id'] = query.message.message_id 
    context.user_data['_clean_up_messages'] = []
    
    return COMPLETE_GOAL

async def complete_goals_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ud = ensure_user_data(context)
    input_text = update.message.text.strip()
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.pop('_pivot_message_id', None)
    
    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)

    try:
        indices_to_move = [int(x) - 1 for x in input_text.split() if x.strip().isdigit()]
        indices_to_move = sorted([i for i in indices_to_move if 0 <= i < len(ud['goals'])], reverse=True)
        if not indices_to_move:
            raise ValueError
    except Exception:
        error_msg = await update.message.reply_text("Неверный ввод. Введи порядковые номера через пробел, например: 1 3")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        return COMPLETE_GOAL

    moved = []
    for index in indices_to_move:
        goal = ud['goals'].pop(index)
        moved.append(goal)

    ud.setdefault('completed_goals', []).extend(moved)
    ud['goals'].sort(key=lambda x: x['difficulty'], reverse=True)
    
    await clean_up_conversation(context) 

    if moved:
        msg_list = format_goals_list(moved)
        text = f"✅ Выполнено!\n\n{msg_list}\n\n{GOAL_COMPLETED_REACTION}"
        parse_mode = "Markdown"
    else:
        text = "Цели с указанными порядковыми номерами не найдены."
        parse_mode = None
    
    if pivot_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text=text,
                reply_markup=build_goals_menu(ud),
                parse_mode=parse_mode
            )
            context.user_data['_active_menu_id'] = pivot_msg_id
        except Exception:
             await update.message.reply_text(text, reply_markup=build_goals_menu(ud), parse_mode=parse_mode)
    else:
        await update.message.reply_text(text, reply_markup=build_goals_menu(ud), parse_mode=parse_mode)
        
    return ConversationHandler.END

async def delete_goal_entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("Введи порядковые номера целей для удаления (через пробел), как они указаны в списке:")
    
    context.user_data['_clean_up_chat_id'] = query.message.chat_id
    context.user_data['_pivot_message_id'] = query.message.message_id 
    context.user_data['_clean_up_messages'] = []
    
    return DELETE_GOAL

async def delete_goals_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ud = ensure_user_data(context)
    input_text = update.message.text.strip()
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.pop('_pivot_message_id', None)
    
    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)

    try:
        indices_to_delete = [int(x) - 1 for x in input_text.split() if x.strip().isdigit()]
        indices_to_delete = sorted([i for i in indices_to_delete if 0 <= i < len(ud['goals'])], reverse=True)
        if not indices_to_delete:
            raise ValueError
    except Exception:
        error_msg = await update.message.reply_text("Неверный ввод. Введи порядковые номера через пробел, например: 2 4")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        return DELETE_GOAL

    deleted_count = 0
    for index in indices_to_delete:
        ud['goals'].pop(index)
        deleted_count += 1
        
    ud['goals'].sort(key=lambda x: x['difficulty'], reverse=True)

    await clean_up_conversation(context)

    if deleted_count > 0:
        text = f"✅ Цели удалены ({deleted_count}). Не сомневайся в своих решениях!"
    else:
        text = "Цели с указанными порядковыми номерами не найдены."
        
    if pivot_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text=text,
                reply_markup=build_goals_menu(ud)
            )
            context.user_data['_active_menu_id'] = pivot_msg_id
        except Exception:
            await update.message.reply_text(text, reply_markup=build_goals_menu(ud))
    else:
        await update.message.reply_text(text, reply_markup=build_goals_menu(ud))
        
    return ConversationHandler.END


# --------------------------------------------------------
# Обработчики — Сортировка целей
# --------------------------------------------------------
async def trigger_sort_goals(update: Update, context: ContextTypes.DEFAULT_TYPE, is_completed: bool):
    query = update.callback_query
    await query.answer()
    
    text = "Введи числа сложности целей, которые нужно показать (от 1 до 10), через пробел (например: 1 5 10):"
    await query.message.edit_text(text)
    
    context.user_data['_clean_up_chat_id'] = query.message.chat_id
    context.user_data['_pivot_message_id'] = query.message.message_id
    context.user_data['_clean_up_messages'] = []
    
    return SORT_COMPLETED_GOALS if is_completed else SORT_ACTIVE_GOALS

async def trigger_sort_active_goals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await trigger_sort_goals(update, context, is_completed=False)

async def trigger_sort_completed_goals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await trigger_sort_goals(update, context, is_completed=True)


async def handle_sort_goals(update: Update, context: ContextTypes.DEFAULT_TYPE, is_completed: bool):
    ud = ensure_user_data(context)
    input_text = update.message.text.strip()
    chat_id = update.message.chat_id
    pivot_msg_id = context.user_data.pop('_pivot_message_id', None)
    
    context.user_data.setdefault('_clean_up_messages', []).append(update.message.message_id)
    
    try:
        difficulties = sorted(list(set([int(x) for x in input_text.split() if x.strip().isdigit() and 1 <= int(x) <= 10])))
    except Exception:
        difficulties = []
    
    if not input_text or not difficulties:
        error_msg = await update.message.reply_text("Неверный ввод. Введи числа от 1 до 10 через пробел.")
        context.user_data.setdefault('_clean_up_messages', []).append(error_msg.message_id)
        # Если ввод неверный, остаемся в текущем состоянии, чтобы не терять pivot message
        return SORT_COMPLETED_GOALS if is_completed else SORT_ACTIVE_GOALS

    goals_to_process = ud['completed_goals'] if is_completed else ud['goals']
    
    # Фильтруем и сортируем
    sorted_goals = filter_and_sort_goals(goals_to_process, difficulties)
    
    await clean_up_conversation(context) 

    if not sorted_goals:
        text = f"По сложности {', '.join(map(str, difficulties))} не найдено ни одной цели."
    else:
        text_content = format_goals_list(sorted_goals)
        title = "Выполненные цели (Сортировка)" if is_completed else "Активные цели (Сортировка)"
        text = f"📈 {title}:\n\n{text_content}"
        
    # Формируем меню для редактирования
    kb = build_completed_goals_list_menu() if is_completed else build_active_goals_list_menu(bool(ud['completed_goals']))

    if pivot_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=pivot_msg_id,
                text=text,
                reply_markup=kb,
                parse_mode="Markdown" if sorted_goals else None
            )
            context.user_data['_active_menu_id'] = pivot_msg_id
        except Exception:
             await update.message.reply_text(text, reply_markup=kb, parse_mode="Markdown" if sorted_goals else None)
    else:
        await update.message.reply_text(text, reply_markup=kb, parse_mode="Markdown" if sorted_goals else None)
        
    return ConversationHandler.END

async def handle_sort_active_goals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await handle_sort_goals(update, context, is_completed=False)

async def handle_sort_completed_goals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await handle_sort_goals(update, context, is_completed=True)


# --------------------------------------------------------
# Обработчик — Отправка ежедневного сообщения (Job)
# --------------------------------------------------------
async def send_daily_message(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    data = job.data or {}
    user_id = data.get('user_id')
    if not user_id:
        return

    try:
        ud = context.application.user_data[user_id]
    except KeyError:
        return

    ud['waiting_for_confirmation'] = True

    mode = ud.get('message_mode', 'template')
    if mode == 'template':
        text = TEMPLATE_MESSAGE
    else:
        text = random.choice(MOTIVATIONAL_PHRASES)

    try:
        sent_message = await context.bot.send_message(chat_id=user_id, text=text)
        # Сохраняем ID сообщения, чтобы его не удалил send_or_edit_main_menu
        ud['_last_daily_message_id'] = sent_message.message_id
    except Exception:
        logger.exception(f"Не удалось отправить мотивацию пользователю {user_id}")

# --------------------------------------------------------
# Обработчик — Подтверждение получения мотивации (Текстом)
# --------------------------------------------------------
async def handle_any_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ud = ensure_user_data(context)
    
    # --- ИЗМЕНЕНИЕ: Сообщение пользователя не удаляется (Требование 1) ---
    
    if ud.get('waiting_for_confirmation'):
        ud['waiting_for_confirmation'] = False
        text = "Отлично! Держи эту мотивацию в течение дня! (Подтверждено сообщением)"
    else:
        # Если просто написали что-то боту вне сценариев
        text = "Я здесь! Вот главное меню:"
        
    # Удаляем старое меню и отправляем новое (гарантия единственной панели)
    await send_or_edit_main_menu(update, context, text)

# --------------------------------------------------------
# Callback router
# --------------------------------------------------------
async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    
    # Обязательно обновляем ID активного меню при нажатии на любую кнопку
    context.user_data['_active_menu_id'] = query.message.message_id
    
    if data == "edit":
        return await edit_callback(update, context)
    if data == "profile":
        return await profile_callback(update, context)
    if data == "back":
        return await back_to_main(update, context)
    if data == "goals":
        return await goals_menu(update, context)
    if data == "list_goals":
        return await goals_list_wrapper(update, context)
    if data == "completed_goals":
        return await completed_goals_wrapper(update, context)
    
    # Для кнопок сортировки - они перехватываются ConversationHandler
    
    await query.answer()

# --------------------------------------------------------
# Основная функция
# --------------------------------------------------------
def main():
    bot_token = os.getenv("MOTIVATION_BOT_TOKEN", TOKEN)

    app = ApplicationBuilder().token(bot_token).build()

    conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(trigger_set_time, pattern="^set_time$"),
            CallbackQueryHandler(trigger_set_text, pattern="^set_text$"),
            CallbackQueryHandler(add_goal_start, pattern="^add_goal$"),
            CallbackQueryHandler(complete_goal_entry, pattern="^complete_goal$"),
            CallbackQueryHandler(delete_goal_entry, pattern="^delete_goal$"),
            # --- НОВЫЕ ТОЧКИ ВХОДА ДЛЯ СОРТИРОВКИ ---
            CallbackQueryHandler(trigger_sort_active_goals, pattern="^sort_active_goals$"),
            CallbackQueryHandler(trigger_sort_completed_goals, pattern="^sort_completed_goals$"),
        ],
        states={
            EDIT_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_time)],
            EDIT_TEXT_CHOICE: [CallbackQueryHandler(set_text_choice, pattern="^(text_template|text_smart)$")],
            ADD_GOAL_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_goal_text)],
            ADD_GOAL_DIFFICULTY: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_goal_difficulty)],
            COMPLETE_GOAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, complete_goals_handler)],
            DELETE_GOAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, delete_goals_handler)],
            # --- НОВЫЕ СОСТОЯНИЯ ДЛЯ СОРТИРОВКИ ---
            SORT_ACTIVE_GOALS: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_sort_active_goals)],
            SORT_COMPLETED_GOALS: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_sort_completed_goals)],
        },
        fallbacks=[
            CallbackQueryHandler(back_to_main, pattern="^back$"),
        ],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(callback_router, pattern="^(edit|profile|back|goals|list_goals|completed_goals)$"))
    app.add_handler(conv_handler)
    
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_any_text))

    async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
        logger.exception("Exception while handling an update:", exc_info=context.error)
    app.add_error_handler(error_handler)

    logger.info("Запуск бота...")
    app.run_polling()

if __name__ == "__main__":
    main()