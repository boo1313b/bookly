
import asyncio
import logging
import os
import sqlite3

from contextlib import suppress
from datetime import date
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardButton
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

import database as db

load_dotenv(Path(__file__).with_name(".env"))

ADMIN_ID = os.getenv("ADMIN_ID", "").strip()

dp = Dispatcher(events_isolation=SimpleEventIsolation())
dp.message.filter(F.chat.type == "private")
dp.callback_query.filter(F.message.chat.type == "private")

STATUS = {
    "pending": "Ожидает подтверждения",
    "active": "Подтверждена",
    "completed": "Выполнена",
    "rejected": "Отклонена",
    "cancelled": "Отменена"
}

main_menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Записаться")],
        [
            KeyboardButton(text="Услуги и цены"),
            KeyboardButton(text="Мастера")
        ],
        [
            KeyboardButton(text="Мои записи"),
            KeyboardButton(text="Контакты")
        ]
    ],
    resize_keyboard=True
)

admin_menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Записи клиентов")],
        [
            KeyboardButton(text="Управление услугами"),
            KeyboardButton(text="Управление мастерами")
        ],
        [
            KeyboardButton(text="Расписание"),
            KeyboardButton(text="Статистика")
        ],
        [KeyboardButton(text="Главное меню")]
    ],
    resize_keyboard=True
)


class Booking(StatesGroup):
    service = State()
    master = State()
    day = State()
    time = State()
    confirm = State()


class Admin(StatesGroup):
    edit = State()


def is_admin(user_id):
    return str(user_id) == ADMIN_ID


def price_text(price):
    return f"{price:,}".replace(",", " ") + " ₸"


def date_text(day):
    return date.fromisoformat(day).strftime("%d.%m.%Y")


def keyboard(items, columns=1, cancel=True):
    builder = InlineKeyboardBuilder()

    for text, data in items:
        builder.button(text=text, callback_data=data)

    if items:
        builder.adjust(columns)

    if cancel:
        builder.row(InlineKeyboardButton(
            text="Отменить выбор",
            callback_data="book:stop"
        ))

    return builder.as_markup()


async def valid_screen(callback, state):
    data = await state.get_data()

    if (
        not isinstance(callback.message, Message)
        or data.get("message_id") != callback.message.message_id
    ):
        await callback.answer(
            "Меню устарело.",
            show_alert=True
        )
        return False

    return True


async def notify_admin(bot, text, markup=None):
    if ADMIN_ID.isdigit():
        try:
            await bot.send_message(
                int(ADMIN_ID),
                text,
                reply_markup=markup
            )
        except TelegramAPIError:
            logging.exception("Admin notification failed")


def admin_card(row):
    bid, uid, service, master, day, time, price, status, name, username = row

    client = name or str(uid)

    if username:
        client += f" (@{username})"

    return (
        f"Запись №{bid}\n\n"
        f"Клиент: {client}\n"
        f"Услуга: {service}\n"
        f"Мастер: {master}\n"
        f"Дата: {date_text(day)}\n"
        f"Время: {time}\n"
        f"Стоимость: {price_text(price)}\n\n"
        f"Статус: {STATUS.get(status, status)}"
    )


def admin_buttons(row):
    bid, uid, _, _, day, time, _, status, _, username = row

    builder = InlineKeyboardBuilder()
    future = f"{day} {time}" > db.now_text()

    if status == "pending":
        if future:
            builder.button(
                text="Принять",
                callback_data=f"adm:accept:{bid}"
            )

        builder.button(
            text="Отклонить",
            callback_data=f"adm:reject:{bid}"
        )

        builder.adjust(2)

    elif status == "active":
        if not future:
            builder.button(
                text="Отметить выполненной",
                callback_data=f"adm:complete:{bid}"
            )

        builder.button(
            text="Отменить запись",
            callback_data=f"adm:cancel:{bid}"
        )

        builder.adjust(1)

    url = (
        f"https://t.me/{username}"
        if username else f"tg://user?id={uid}"
    )

    builder.row(InlineKeyboardButton(
        text="Связаться с клиентом",
        url=url
    ))

    return builder.as_markup()


@dp.message(CommandStart())
@dp.message(Command("cancel"))
@dp.message(F.text == "Главное меню")
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "BLACKWOOD BARBERSHOP\n\n"
        "Мужские стрижки и уход за бородой.\n"
        "Выберите нужный раздел.",
        reply_markup=main_menu
    )


@dp.message(Command("id"))
async def get_id(message: Message):
    await message.answer(
        f"Ваш ID: {message.from_user.id}"
    )


@dp.message(F.text == "Услуги и цены")
async def services(message: Message, state: FSMContext):
    await state.clear()

    rows = await db.get_services()

    text = "\n".join(
        f"{name} — {price_text(price)}"
        for _, name, price in rows
    )

    await message.answer("Услуги и цены\n\n" + text)


@dp.message(F.text == "Мастера")
async def masters(message: Message, state: FSMContext):
    await state.clear()

    rows = await db.get_masters()

    text = "\n\n".join(
        f"{name}\nОпыт работы — {exp} лет."
        for _, name, exp in rows
    )

    await message.answer("Наши мастера\n\n" + text)


@dp.message(F.text == "Контакты")
async def contacts(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Blackwood Barbershop\n\n"
        "Астана\n"
        "Стандартные часы: 10:00–21:00\n\n"
        "Демонстрационный проект Bookly."
    )


@dp.message(F.text == "Записаться")
async def booking(message: Message, state: FSMContext):
    await state.clear()

    rows = await db.get_services()

    if not rows:
        await message.answer("Нет доступных услуг.")
        return

    screen = await message.answer(
        "Запись · 1 из 5\n\nВыберите услугу.",
        reply_markup=keyboard([
            (f"{name} — {price_text(price)}", f"book:s:{sid}")
            for sid, name, price in rows
        ])
    )

    await state.update_data(message_id=screen.message_id)
    await state.set_state(Booking.service)


@dp.callback_query(Booking.service, F.data.startswith("book:s:"))
async def choose_service(callback: CallbackQuery, state: FSMContext):
    if not await valid_screen(callback, state):
        return

    sid = int(callback.data.split(":")[-1])

    service = next(
        (row for row in await db.get_services()
         if row[0] == sid),
        None
    )

    rows = await db.get_masters()

    if not service or not rows:
        await callback.answer(
            "Запись недоступна.",
            show_alert=True
        )
        return

    await callback.answer()

    await state.update_data(
        service_id=service[0],
        service_name=service[1],
        price=service[2]
    )

    await callback.message.edit_text(
        "Запись · 2 из 5\n\nВыберите мастера.",
        reply_markup=keyboard([
            (name, f"book:m:{mid}")
            for mid, name, _ in rows
        ])
    )

    await state.set_state(Booking.master)


async def show_dates(callback, state):
    data = await state.get_data()
    items = []

    for day in db.booking_dates():
        times = await db.available_times(
            data["master_id"], day
        )

        if times:
            items.append(
                (date_text(day), f"book:d:{day}")
            )

    text = (
        "Запись · 3 из 5\n\nВыберите дату."
        if items else
        "На ближайшие дни свободных записей нет."
    )

    await callback.message.edit_text(
        text,
        reply_markup=keyboard(items)
    )

    await state.set_state(Booking.day)


@dp.callback_query(Booking.master, F.data.startswith("book:m:"))
async def choose_master(callback: CallbackQuery, state: FSMContext):
    if not await valid_screen(callback, state):
        return

    mid = int(callback.data.split(":")[-1])

    master = next(
        (row for row in await db.get_masters()
         if row[0] == mid),
        None
    )

    if not master:
        await callback.answer(
            "Мастер недоступен.",
            show_alert=True
        )
        return

    await callback.answer()

    await state.update_data(
        master_id=master[0],
        master_name=master[1]
    )

    await show_dates(callback, state)


@dp.callback_query(Booking.day, F.data.startswith("book:d:"))
async def choose_day(callback: CallbackQuery, state: FSMContext):
    if not await valid_screen(callback, state):
        return

    day = callback.data.split(":", 2)[2]
    data = await state.get_data()

    times = await db.available_times(
        data["master_id"], day
    )

    if not times:
        await callback.answer(
            "Свободного времени нет.",
            show_alert=True
        )
        return

    await callback.answer()
    await state.update_data(day=day)

    await callback.message.edit_text(
        f"Запись · 4 из 5\n\n"
        f"{date_text(day)}\nВыберите время.",
        reply_markup=keyboard([
            (time, f"book:t:{time}") for time in times
        ], columns=3)
    )

    await state.set_state(Booking.time)


@dp.callback_query(Booking.time, F.data.startswith("book:t:"))
async def choose_time(callback: CallbackQuery, state: FSMContext):
    if not await valid_screen(callback, state):
        return

    time = callback.data.split(":", 2)[2]
    data = await state.get_data()

    if time not in await db.available_times(
        data["master_id"], data["day"]
    ):
        await callback.answer(
            "Это время уже занято.",
            show_alert=True
        )
        await show_dates(callback, state)
        return

    await callback.answer()
    await state.update_data(time=time)

    await callback.message.edit_text(
        "Запись · 5 из 5\n\n"
        f'Услуга: {data["service_name"]}\n'
        f'Мастер: {data["master_name"]}\n'
        f'Дата: {date_text(data["day"])}\n'
        f"Время: {time}\n"
        f'Стоимость: {price_text(data["price"])}\n\n'
        "Отправить заявку на запись?",
        reply_markup=keyboard([
            ("Отправить заявку", "book:confirm"),
            ("Изменить дату", "book:dates")
        ])
    )

    await state.set_state(Booking.confirm)


@dp.callback_query(Booking.confirm, F.data == "book:dates")
async def change_date(callback: CallbackQuery, state: FSMContext):
    if await valid_screen(callback, state):
        await callback.answer()
        await show_dates(callback, state)


@dp.callback_query(Booking.confirm, F.data == "book:confirm")
async def confirm(callback: CallbackQuery, state: FSMContext):
    if not await valid_screen(callback, state):
        return

    data = await state.get_data()
    user = callback.from_user

    bid = await db.create_booking(
        user.id,
        data["service_id"],
        data["master_id"],
        data["day"],
        data["time"],
        data["price"],
        user.full_name,
        user.username
    )

    if bid is None:
        await state.clear()

        await callback.answer(
            "Условия записи изменились.",
            show_alert=True
        )

        await callback.message.edit_text(
            "Запись недоступна. Повторите выбор."
        )
        return

    await state.clear()
    await callback.answer("Заявка отправлена")

    await callback.message.edit_text(
        f"Заявка №{bid} отправлена\n\n"
        f'Услуга: {data["service_name"]}\n'
        f'Мастер: {data["master_name"]}\n'
        f'Дата: {date_text(data["day"])}\n'
        f'Время: {data["time"]}\n'
        f'Стоимость: {price_text(data["price"])}\n\n'
        "Ожидайте подтверждения администратора.\n\n"
        "Это демонстрационный проект."
    )

    row = await db.get_admin_booking(bid)

    if row:
        await notify_admin(
            callback.bot,
            "Новая заявка\n\n" + admin_card(row),
            admin_buttons(row)
        )


@dp.callback_query(F.data == "book:stop")
async def stop_booking(callback: CallbackQuery, state: FSMContext):
    if await valid_screen(callback, state):
        await state.clear()
        await callback.answer()
        await callback.message.edit_text("Выбор отменён.")


@dp.message(F.text == "Мои записи")
async def my_bookings(message: Message, state: FSMContext):
    await state.clear()

    rows = await db.get_bookings(message.from_user.id)

    if not rows:
        await message.answer("У вас нет предстоящих записей.")
        return

    for bid, service, master, day, time, price, status in rows:
        await message.answer(
            f"Запись №{bid}\n\n"
            f"{service}\n"
            f"Мастер: {master}\n"
            f"{date_text(day)} в {time}\n"
            f"Стоимость: {price_text(price)}\n\n"
            f"Статус: {STATUS.get(status, status)}",
            reply_markup=keyboard([
                ("Отменить запись", f"cancel:ask:{bid}")
            ], cancel=False)
        )


@dp.callback_query(F.data.startswith("cancel:ask:"))
async def ask_cancel(callback: CallbackQuery):
    bid = int(callback.data.split(":")[-1])
    rows = await db.get_bookings(callback.from_user.id)

    if not any(row[0] == bid for row in rows):
        await callback.answer(
            "Запись недоступна.",
            show_alert=True
        )
        return

    await callback.answer()

    await callback.message.edit_text(
        f"Отменить запись №{bid}?",
        reply_markup=keyboard([
            ("Подтвердить отмену", f"cancel:yes:{bid}"),
            ("Сохранить запись", f"cancel:no:{bid}")
        ], cancel=False)
    )


@dp.callback_query(F.data.startswith("cancel:yes:"))
async def cancel_yes(callback: CallbackQuery):
    bid = int(callback.data.split(":")[-1])

    changed = await db.cancel_booking(
        callback.from_user.id, bid
    )

    await callback.answer()

    await callback.message.edit_text(
        "Запись отменена."
        if changed else "Запись недоступна."
    )

    if changed:
        await notify_admin(
            callback.bot,
            f"Клиент отменил запись №{bid}."
        )


@dp.callback_query(F.data.startswith("cancel:no:"))
async def cancel_no(callback: CallbackQuery):
    await callback.answer()

    await callback.message.edit_text(
        "Отмена не выполнена. "
        "Проверьте статус в разделе «Мои записи»."
    )


# Панель администратора

@dp.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    await state.clear()

    await message.answer(
        "Панель администратора\n\n"
        "Выберите действие.",
        reply_markup=admin_menu
    )


@dp.message(F.text == "Записи клиентов")
async def admin_bookings(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    await state.clear()

    rows = await db.get_admin_bookings()

    if not rows:
        await message.answer("Активных заявок и записей нет.")
        return

    for row in rows:
        await message.answer(
            admin_card(row),
            reply_markup=admin_buttons(row)
        )


@dp.callback_query(F.data.startswith("adm:"))
async def admin_decision(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Доступ запрещён.",
            show_alert=True
        )
        return

    _, action, raw_id = callback.data.split(":")
    bid = int(raw_id)

    changed = await db.admin_action(bid, action)
    row = await db.get_admin_booking(bid)

    if not changed:
        await callback.answer(
            "Действие недоступно или уже выполнено.",
            show_alert=True
        )

        if row and isinstance(callback.message, Message):
            with suppress(TelegramAPIError):
                await callback.message.edit_text(
                    admin_card(row),
                    reply_markup=admin_buttons(row)
                )
        return

    await callback.answer("Статус изменён")

    if not row:
        return

    _, uid, service, master, day, time, price, status, _, _ = row

    if isinstance(callback.message, Message):
        with suppress(TelegramAPIError):
            await callback.message.edit_text(
                admin_card(row),
                reply_markup=admin_buttons(row)
            )

    titles = {
        "accept": "Ваша запись подтверждена.",
        "reject": "Администратор отклонил вашу заявку.",
        "cancel": "Ваша запись отменена администратором.",
        "complete": "Спасибо за посещение."
    }

    try:
        await callback.bot.send_message(
            uid,
            f"{titles[action]}\n\n"
            f"Запись №{bid}\n"
            f"Услуга: {service}\n"
            f"Мастер: {master}\n"
            f"Дата: {date_text(day)}\n"
            f"Время: {time}\n"
            f"Стоимость: {price_text(price)}"
        )

    except TelegramAPIError:
        logging.warning(
            "Client notification failed: %s", bid
        )

        await callback.bot.send_message(
            callback.from_user.id,
            f"Статус записи №{bid} изменён, "
            "но уведомление клиенту не доставлено."
        )


@dp.message(F.text == "Управление услугами")
async def admin_services(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    rows = await db.get_services()

    text = "\n".join(
        f"{sid}. {name} — {price_text(price)}"
        for sid, name, price in rows
    )

    await state.clear()
    await state.set_state(Admin.edit)
    await state.update_data(action="service")

    await message.answer(
        "Управление услугами\n\n"
        + text +
        "\n\nФормат:\n"
        "ID | Название | Цена\n\n"
        "Пример: 1 | Мужская стрижка | 4500\n"
        "Для новой услуги укажите ID 0."
    )


@dp.message(F.text == "Управление мастерами")
async def admin_masters(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    rows = await db.get_masters()

    text = "\n".join(
        f"{mid}. {name} — {exp} лет"
        for mid, name, exp in rows
    )

    await state.clear()
    await state.set_state(Admin.edit)
    await state.update_data(action="master")

    await message.answer(
        "Управление мастерами\n\n"
        + text +
        "\n\nФормат:\n"
        "ID | Имя | Опыт\n\n"
        "Пример: 0 | Андрей | 4\n"
        "ID 0 добавляет нового мастера."
    )


@dp.message(F.text == "Расписание")
async def admin_schedule(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    masters = await db.get_masters()
    schedules = await db.get_schedule()

    names = "\n".join(
        f"{mid}. {name}" for mid, name, _ in masters
    )

    days = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

    text = "\n".join(
        f"{name}, {days[day - 1]}: "
        + (
            "Выходной" if start == end
            else f"{start:02d}:00–{end:02d}:00"
        )
        for name, day, start, end in schedules
    )

    await state.clear()
    await state.set_state(Admin.edit)
    await state.update_data(action="schedule")

    await message.answer(
        "Расписание мастеров\n\n"
        + names +
        "\n\nИзменённые дни:\n"
        + (text or "Нет изменений.") +
        "\n\nПо умолчанию: 10:00–21:00."
        "\n\nФормат:\n"
        "ID мастера | День | Начало | Конец\n\n"
        "Дни: 1 — понедельник, 7 — воскресенье.\n"
        "Пример: 1 | 1 | 10 | 18\n"
        "Выходной: 1 | 1 | 0 | 0"
    )


@dp.message(F.text == "Статистика")
async def admin_stats(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Доступ запрещён.")
        return

    await state.clear()

    total, pending, active, completed, rejected, cancelled = (
        await db.statistics()
    )

    await message.answer(
        "Статистика\n\n"
        f"Всего заявок: {total}\n"
        f"Ожидают решения: {pending}\n"
        f"Подтверждены: {active}\n"
        f"Выполнены: {completed}\n"
        f"Отклонены: {rejected}\n"
        f"Отменены: {cancelled}"
    )


@dp.message(Admin.edit)
async def admin_input(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        await message.answer("Доступ запрещён.")
        return

    data = await state.get_data()
    action = data.get("action")

    parts = [
        part.strip()
        for part in (message.text or "").split("|")
    ]

    try:
        if action in ("service", "master"):
            if len(parts) != 3:
                raise ValueError

            item_id = int(parts[0])
            name = parts[1]
            value = int(parts[2])

            if (
                item_id < 0
                or not name
                or len(name) > 60
                or "\n" in name
            ):
                raise ValueError

            if action == "service":
                if not 0 <= value <= 10000000:
                    raise ValueError

                result = await db.save_service(
                    item_id, name, value
                )

            else:
                if not 0 <= value <= 80:
                    raise ValueError

                result = await db.save_master(
                    item_id, name, value
                )

            if not result:
                await message.answer("ID не найден.")
                return

        elif action == "schedule":
            if len(parts) != 4:
                raise ValueError

            mid, day, start_hour, end_hour = map(int, parts)

            if not 1 <= day <= 7:
                raise ValueError

            if (start_hour, end_hour) != (0, 0):
                if not 0 <= start_hour < end_hour <= 24:
                    raise ValueError

            await db.save_schedule(
                mid, day, start_hour, end_hour
            )

        else:
            await state.clear()
            return

    except (ValueError, sqlite3.IntegrityError):
        await message.answer(
            "Некорректные данные. Проверьте формат и ID."
        )
        return

    await state.clear()

    await message.answer(
        "Изменения сохранены.",
        reply_markup=admin_menu
    )


# Напоминания

async def reminder_loop(bot: Bot):
    while True:
        try:
            rows = await db.pending_reminders()

            for bid, uid, service, master, day, time in rows:
                try:
                    await bot.send_message(
                        uid,
                        f"Напоминание о записи №{bid}\n\n"
                        f"{service}\n"
                        f"Мастер: {master}\n"
                        f"Дата: {date_text(day)}\n"
                        f"Время: {time}\n\n"
                        "До записи осталось не более часа."
                    )

                    await db.mark_reminded(bid)

                except TelegramAPIError:
                    logging.warning(
                        "Reminder delivery failed: %s", bid
                    )

        except Exception:
            logging.exception("Reminder loop failed")

        await asyncio.sleep(60)


@dp.callback_query()
async def expired(callback: CallbackQuery):
    await callback.answer(
        "Меню устарело.",
        show_alert=True
    )


@dp.message()
async def unknown(message: Message):
    await message.answer(
        "Выберите действие в меню или отправьте /start."
    )


async def main():
    logging.basicConfig(level=logging.INFO)

    token = os.getenv("BOT_TOKEN")

    if not token:
        raise RuntimeError("BOT_TOKEN not found in .env")

    await db.init_db()

    async with Bot(token=token) as bot:
        reminder_task = asyncio.create_task(
            reminder_loop(bot)
        )

        try:
            await dp.start_polling(
                bot,
                close_bot_session=False
            )

        finally:
            reminder_task.cancel()

            with suppress(asyncio.CancelledError):
                await reminder_task


if __name__ == "__main__":
    asyncio.run(main())
