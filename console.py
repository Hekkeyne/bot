import asyncio
import datetime
import sys

import config
import storage
import schedule_source as ss

storage.STORE.read_only = True

import bot as core
from storage import DatabaseManager


def usage():
    print("Команды консоли:\n"
          "  list                         - список автоотправок\n"
          "  sendall <текст>              - отправить текст во все группы\n"
          "  sendtext <id[,id]> <текст>   - отправить текст выбранным\n"
          "  sendnow <id> [today]         - отправить расписание (по умолчанию на завтра)")


def parse_ids(value):
    compact = value.replace(",", "").strip()
    if not compact.isdigit():
        return None
    return [int(part) for part in value.split(",") if part.strip()]


def find_subs(ids=None):
    manager = DatabaseManager()
    if not ids:
        return manager.get_all_group_subscriptions()
    result = []
    for sub_id in ids:
        sub = manager.get_subscription_by_id(int(sub_id))
        if sub:
            result.append(sub)
    return result


def show_list():
    subs = find_subs()
    if not subs:
        print("Автоотправок нет.")
        return
    for sub in subs:
        status = "включена" if sub.get("auto_enabled") else "выключена"
        print("%s. %s - %s - %s" % (sub.get("id"), core.describe_place(sub),
                                    sub.get("group_name") or "без группы", status))


async def send_text(subs, text):
    from telegram import Bot
    sent = 0
    failed = 0
    async with Bot(config.BOT_TOKEN) as api:
        for sub in subs:
            kwargs = {"chat_id": sub["chat_id"], "text": text}
            if sub.get("thread_id"):
                kwargs["message_thread_id"] = sub["thread_id"]
            try:
                await api.send_message(**kwargs)
                sent += 1
            except Exception as error:
                failed += 1
                print("Ошибка (%s): %s" % (core.describe_place(sub), error))
            await asyncio.sleep(1)
    print("Доставлено: %s, ошибок: %s" % (sent, failed))


async def send_now(sub, mode):
    manager = DatabaseManager()
    if not sub.get("group_id"):
        print("У этой автоотправки не задана группа.")
        return
    days = 0 if mode in ("today", "сегодня") else 1
    target = core.kras_today() + datetime.timedelta(days=days)
    schedule = core.get_schedule_or_none(sub["group_id"])
    if not schedule:
        print("Не удалось получить расписание, попробуйте позже.")
        return
    chat_id = sub["chat_id"]
    thread_id = sub.get("thread_id") or 0
    fmt = core.current_format(manager, chat_id, thread_id) or config.DEFAULT_FORMAT
    theme_key = core.current_theme(manager, chat_id, thread_id)
    view_mode = core.current_mode(manager, chat_id, thread_id)
    custom = core.current_custom(manager, chat_id, thread_id)
    from telegram import Bot
    async with Bot(config.BOT_TOKEN) as api:
        await core.send_day_message(api, chat_id, thread_id, schedule, sub, target,
                                    fmt, theme_key, view_mode, custom)
    print("Отправлено за %s. Группа: %s" % (target.strftime("%d.%m.%Y"),
                                            sub.get("group_name") or ""))


def main(argv):
    if not argv:
        usage()
        return 1
    command = argv[0].lower()
    if command in ("list", "autosends"):
        show_list()
        return 0
    if command == "sendall":
        text = " ".join(argv[1:]).strip()
        if not text:
            print("Укажите текст: console.py sendall <текст>")
            return 1
        subs = find_subs()
        if not subs:
            print("Автоотправок нет.")
            return 1
        asyncio.run(send_text(subs, text))
        return 0
    if command == "sendtext":
        if len(argv) < 3:
            print("Формат: console.py sendtext <id[,id]> <текст>")
            return 1
        ids = parse_ids(argv[1])
        if not ids:
            print("Номера через запятую, например 1,3")
            return 1
        subs = find_subs(ids)
        if not subs:
            print("Автоотправки с такими номерами не найдены.")
            return 1
        asyncio.run(send_text(subs, " ".join(argv[2:])))
        return 0
    if command == "sendnow":
        if len(argv) < 2 or not argv[1].isdigit():
            print("Формат: console.py sendnow <id> [today|tomorrow]")
            return 1
        manager = DatabaseManager()
        sub = manager.get_subscription_by_id(int(argv[1]))
        if not sub:
            print("Автоотправка с таким номером не найдена.")
            return 1
        mode = argv[2].lower() if len(argv) > 2 else "tomorrow"
        asyncio.run(send_now(sub, mode))
        return 0
    usage()
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
