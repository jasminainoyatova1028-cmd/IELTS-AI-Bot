import logging

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, Message,
                      ReplyKeyboardMarkup, Update)
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)

import content
import diagnostic
from lang import get_lang, set_lang, tr
import listening
import practice
import speaking
import writing
from shared import (add_activity, days_left, db, get_user, init_db, load_token,
                    make_link, minutes, now, personal_plan, plan)

NAME, TARGET, EXAM_DATE, DAILY_TIME = range(4)
BANDS = [["6.0", "6.5", "7.0"], ["7.5", "8.0", "8.5"]]
UNKNOWN = "Hali aniq emas / Not sure"

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # token logga chiqmasin

MAIN_MENU = ReplyKeyboardMarkup(
    [["📖 Reading", "🎧 Listening"], ["✍️ Writing", "🗣 Speaking"],
     ["📅 My Study Plan", "📊 My Progress"], ["⚙️ My Profile", "🌐 Sayt"], ["🧪 Diagnostika", "🌐 Til / Language"]],
    resize_keyboard=True)


def keyboard(rows):
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, one_time_keyboard=True)


_send = Message.reply_text


async def _translated(message, text, *args, **kwargs):
    return await _send(message, tr(text, get_lang(message.chat_id)), *args, **kwargs)


Message.reply_text = _translated  # barcha javoblar tanlangan tilda
LANG_BUTTON = "🌐 Til / Language"
LANGS = InlineKeyboardMarkup([[InlineKeyboardButton("🇺🇿 O‘zbek", callback_data="lang:uz"),
                               InlineKeyboardButton("🇬🇧 English", callback_data="lang:en")]])


async def choose_language(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Tilni tanlang / Choose language:", reply_markup=LANGS)


async def language_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    code = query.data.split(":")[1]
    set_lang(query.from_user.id, code)
    await query.answer()
    await query.edit_message_text("✅ English" if code == "en" else "✅ O‘zbek tili")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = get_user(update.effective_user.id)
    if not user:
        await choose_language(update, context)
    if user and not update.message.text.startswith("/edit"):
        await update.message.reply_text(f"Xush kelibsiz, {user[0]}!", reply_markup=MAIN_MENU)
        return ConversationHandler.END
    await update.message.reply_text(
        "Assalomu alaykum! 👋\nSiz uchun individual Academic IELTS rejasini tuzamiz.\n\n"
        "Ismingiz nima?")
    return NAME


async def get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    if not 2 <= len(name) <= 60:
        await update.message.reply_text("Iltimos, ismingizni qayta kiriting.")
        return NAME
    context.user_data["name"] = name
    await update.message.reply_text("Maqsadli bandni tanlang:", reply_markup=keyboard(BANDS))
    return TARGET


async def get_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = update.message.text.strip()
    if target not in BANDS[0] + BANDS[1]:
        await update.message.reply_text("Iltimos, menyudan band tanlang.")
        return TARGET
    context.user_data["target"] = target
    await update.message.reply_text(
        "Imtihon sanasi? Masalan: 2027-05-20", reply_markup=keyboard([[UNKNOWN]]))
    return EXAM_DATE


async def get_exam_date(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    left = days_left(text)
    if text.lower() != UNKNOWN.lower() and (left is None or left <= 0):
        await update.message.reply_text(
            "Kelajakdagi sanani YYYY-MM-DD shaklida yozing yoki 'Hali aniq emas' ni tanlang.")
        return EXAM_DATE
    context.user_data["exam_date"] = text
    await update.message.reply_text(
        "Kuniga qancha vaqt ajratasiz? Tanlang yoki daqiqada yozing (masalan, 45).",
        reply_markup=keyboard([["30 min", "60 min"], ["90 min", "120 min"], ["180 min"]]))
    return DAILY_TIME


async def get_daily_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daily = update.message.text.strip()
    if minutes(daily) is None:
        await update.message.reply_text("15 dan 600 daqiqagacha son yozing.")
        return DAILY_TIME
    data = context.user_data
    with db() as con:
        con.execute("""INSERT INTO users VALUES (?,?,?,?,?,?)
            ON CONFLICT(telegram_id) DO UPDATE SET name=excluded.name,
            target_band=excluded.target_band, exam_date=excluded.exam_date,
            daily_time=excluded.daily_time""",
            (update.effective_user.id, data["name"], data["target"],
             data["exam_date"], daily, now()))
    text = "Profilingiz saqlandi ✅"
    left = days_left(data["exam_date"])
    if left is not None and left < 90 and float(data["target"]) >= 7.5:
        text += (f"\n\nImtihongacha {left} kun bor. Maqsad yuqori, shuning uchun "
                 "avval hozirgi darajangizni aniqlab olish muhim.")
    await update.message.reply_text(text, reply_markup=MAIN_MENU)
    return ConversationHandler.END


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await update.message.reply_text("Avval /start bosing.")
        return
    skill = text.split(" ", 1)[-1]
    if skill in plan(user[3]):
        add_activity(user_id, skill, "Bo‘lim ochildi")
        reply = f"{skill} mashqlari tez orada qo‘shiladi."
    elif text == "📅 My Study Plan":
        stage, note, tasks = personal_plan(user_id)
        reply = f"📅 Bugungi reja ({stage} bosqichi)\n{note}\n\n" + "\n\n".join(
            f"• {s}, {m} daqiqa\n{t}" for s, m, t in tasks)
    elif text == "📊 My Progress":
        with db() as con:
            count = con.execute(
                "SELECT COUNT(*) FROM activity WHERE telegram_id=? AND note='Bajarildi'",
                (user_id,)).fetchone()[0]
        reply = f"📊 Bajarilgan vazifalar: {count}"
    elif text == "⚙️ My Profile":
        reply = (f"👤 {user[0]}\n🎯 Band {user[1]}\n🗓 {user[2]}\n⏱ {user[3]}\n\n"
                 "O‘zgartirish: /edit")
    elif text == "🌐 Sayt":
        reply = f"Shaxsiy havolangiz (24 soat amal qiladi, hech kimga bermang):\n{make_link(user_id)}"
    else:
        reply = "Menyudan bo‘lim tanlang."
    await update.message.reply_text(reply, reply_markup=MAIN_MENU)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Bekor qilindi.", reply_markup=MAIN_MENU)
    return ConversationHandler.END


def main():
    init_db()
    diagnostic.init_results()
    app = Application.builder().token(load_token()).build()
    answer = filters.TEXT & ~filters.COMMAND
    app.add_handler(content.handler())  # birinchi turishi kerak
    app.add_handler(CallbackQueryHandler(language_chosen, pattern="^lang:"))
    app.add_handler(CommandHandler("lang", choose_language))
    app.add_handler(MessageHandler(filters.Text([LANG_BUTTON]), choose_language))
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler(["start", "edit"], start)],
        states={
            NAME: [MessageHandler(answer, get_name)],
            TARGET: [MessageHandler(answer, get_target)],
            EXAM_DATE: [MessageHandler(answer, get_exam_date)],
            DAILY_TIME: [MessageHandler(answer, get_daily_time)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True))
    app.add_handler(diagnostic.handler())
    app.add_handler(practice.handler())
    app.add_handler(listening.handler())
    app.add_handler(writing.handler())
    app.add_handler(speaking.handler())
    app.add_handler(MessageHandler(answer, menu))
    app.run_polling()


if __name__ == "__main__":
    main()
