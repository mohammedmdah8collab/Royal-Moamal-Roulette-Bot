"""روليت مؤمل - بوت سحوبات تيليجرام.
يتطلب Python 3.11+ وملف requirements.txt.
قاعدة البيانات SQLite تُنشأ تلقائياً عند أول تشغيل.
"""

from __future__ import annotations

import asyncio
import csv
import html
import json
import logging
import os
import random
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode, ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    LabeledPrice,
    PreCheckoutQuery,
    BufferedInputFile,
)

# =========================== إعدادات التشغيل ===========================
# Configure OWNER_ID and BOT_TOKEN in FadeHost > Environment Variables.
# Never commit real credentials to a public repository or print them in logs.
OWNER_ID_RAW = os.getenv("OWNER_ID", "").strip()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

try:
    OWNER_ID = int(OWNER_ID_RAW) if OWNER_ID_RAW else 0
except ValueError:
    OWNER_ID = 0

# SQLite database is created automatically. Set DB_PATH only if the host
# provides a persistent writable directory.
DB_PATH = Path(os.getenv("DB_PATH", str(Path(__file__).with_name("roulette_moammal.sqlite3"))))

DB_PATH = Path(__file__).with_name("roulette_moammal.sqlite3")
SUPPORT_STARS_AMOUNT = 5
MAX_DRAW_TEXT = 3500
PARTICIPANT_OPTIONS = (5, 10, 15, 20, 25, 30, 50, 100, 150, 200)

# سياسة الاستخدام والخصوصية بعد إزالة الإيموجيات حسب طلب المالك.
DEFAULT_POLICY = """سياسة الاستخدام والخصوصية

ثقتكم هي أولويتنا

المسموح به:
- تنظيم سحوبات حقيقية وواضحة
- تقديم جوائز حقيقية وموثوقة
- احترام جميع المشاركين

الممنوع:
- سحوبات وهمية أو مضللة
- خداع المستخدمين
- التلاعب بالنتائج

أي مخالفة تؤدي إلى الحظر الدائم.
ثقتكم هي أولويتنا"""

DEFAULT_WELCOME = """روليت مؤمل | عالم السحوبات

وجهتك لإنشاء السحوبات وإدارتها بكل سهولة.

أنشئ سحبك، حدّد شروط المشاركة، اختر عدد الفائزين، واترك الباقي للنظام.

كل سحب يُدار بتنظيم ووضوح، وكل نتيجة تُعلن بشفافية.

ابدأ الآن من القائمة الرئيسية."""

PERMISSIONS = {
    "spin": "تدوير الروليت وإعلان الفائز",
    "draws": "إدارة السحوبات وإيقافها",
    "users": "إدارة المستخدمين والحظر",
    "channels": "إدارة القنوات والاشتراك الإجباري",
    "broadcast": "إرسال الإذاعة",
    "settings": "تعديل إعدادات البوت",
    "backup": "النسخ الاحتياطي والاستعادة",
    "moderators": "إدارة المشرفين الآخرين",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("roulette_moammal")
router = Router()


# =========================== قاعدة البيانات ===========================
class Database:
    def __init__(self, path: Path):
        self.path = path
        self.conn: sqlite3.Connection | None = None

    def open(self) -> None:
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self._schema()

    def _schema(self) -> None:
        assert self.conn
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                is_blocked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS groups (
                group_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS channels (
                channel_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                username TEXT,
                invite_link TEXT,
                publish_enabled INTEGER NOT NULL DEFAULT 1,
                required_enabled INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                added_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS draws (
                draw_id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                channel_title TEXT NOT NULL,
                channel_username TEXT,
                message_id INTEGER,
                description TEXT NOT NULL,
                target_count INTEGER NOT NULL,
                winners_count INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'open',
                winner_ids TEXT NOT NULL DEFAULT '[]',
                winner_history TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                finished_at TEXT,
                FOREIGN KEY(channel_id) REFERENCES channels(channel_id)
            );
            CREATE TABLE IF NOT EXISTS participants (
                draw_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                joined_at TEXT NOT NULL,
                is_excluded INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(draw_id, user_id),
                FOREIGN KEY(draw_id) REFERENCES draws(draw_id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE TABLE IF NOT EXISTS draw_conditions (
                draw_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                PRIMARY KEY(draw_id, channel_id),
                FOREIGN KEY(draw_id) REFERENCES draws(draw_id) ON DELETE CASCADE,
                FOREIGN KEY(channel_id) REFERENCES channels(channel_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS moderators (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                added_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS moderator_permissions (
                user_id INTEGER NOT NULL,
                permission TEXT NOT NULL,
                PRIMARY KEY(user_id, permission),
                FOREIGN KEY(user_id) REFERENCES moderators(user_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_draws_status ON draws(status);
            CREATE INDEX IF NOT EXISTS idx_draws_creator ON draws(creator_id);
            CREATE INDEX IF NOT EXISTS idx_participants_user ON participants(user_id);
            """
        )
        draw_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(draws)").fetchall()}
        if "winner_history" not in draw_columns:
            self.conn.execute("ALTER TABLE draws ADD COLUMN winner_history TEXT NOT NULL DEFAULT '[]'")
        defaults = {
            "maintenance": "0",
            "welcome": DEFAULT_WELCOME,
            "policy": DEFAULT_POLICY,
            "winner_message": "مبروك، لقد فزت في السحب رقم {draw_id} من روليت مؤمل.",
        }
        for key, value in defaults.items():
            self.conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
        # إذا توقف البرنامج أثناء التدوير، أعد السحب إلى حالة قابلة للإدارة عند التشغيل التالي.
        self.conn.execute("UPDATE draws SET status=CASE WHEN winner_history!='[]' OR winner_ids!='[]' THEN 'finished' ELSE 'ready' END WHERE status='spinning'")
        self.conn.commit()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        assert self.conn
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        assert self.conn
        return self.conn.execute(sql, params).fetchone()

    def all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        assert self.conn
        return self.conn.execute(sql, params).fetchall()

    def setting(self, key: str, default: str = "") -> str:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def audit(self, actor_id: int, action: str, details: str = "") -> None:
        self.execute(
            "INSERT INTO audit_log(actor_id,action,details,created_at) VALUES(?,?,?,?)",
            (actor_id, action, details[:1000], now()),
        )


DB = Database(DB_PATH)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_user(user_id: int) -> sqlite3.Row | None:
    return DB.one("SELECT * FROM users WHERE user_id=?", (user_id,))


def register_user(user: Any) -> None:
    DB.execute(
        """INSERT INTO users(user_id,username,first_name,created_at) VALUES(?,?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name""",
        (user.id, user.username, user.first_name or "", now()),
    )


def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID


def has_permission(user_id: int, permission: str) -> bool:
    if is_owner(user_id):
        return True
    return DB.one(
        "SELECT 1 FROM moderator_permissions WHERE user_id=? AND permission=?",
        (user_id, permission),
    ) is not None


def is_admin(user_id: int) -> bool:
    if is_owner(user_id):
        return True
    return DB.one("SELECT 1 FROM moderators WHERE user_id=?", (user_id,)) is not None


# =========================== أزرار تيليجرام الملونة ===========================
BLUE = "primary"
GREEN = "success"
RED = "danger"


def button(text: str, data: str | None = None, style: str = BLUE, url: str | None = None) -> InlineKeyboardButton:
    if url:
        return InlineKeyboardButton(text=text, url=url, style=style)
    return InlineKeyboardButton(text=text, callback_data=data or "noop", style=style)


def keyboard(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def main_menu() -> InlineKeyboardMarkup:
    return keyboard(
        [button("إنشاء سحب", "menu:create", GREEN)],
        [button("سحوباتي", "menu:mydraws"), button("الفائزون", "menu:winners")],
        [button("حسابي", "menu:account")],
        [button("سياسة الاستخدام والخصوصية", "menu:policy"), button("دعم البوت", "menu:support", GREEN)],
    )


def owner_menu(user_id: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    options = [
        ("إحصائيات البوت", "admin:stats", BLUE, "users"),
        ("إدارة المستخدمين", "admin:users", BLUE, "users"),
        ("إدارة السحوبات", "admin:draws", BLUE, "draws"),
        ("إدارة القنوات", "admin:channels", BLUE, "channels"),
        ("الإذاعة", "admin:broadcast", GREEN, "broadcast"),
        ("إعدادات البوت", "admin:settings", BLUE, "settings"),
        ("وضع الصيانة", "admin:maintenance", RED, "settings"),
        ("إدارة المشرفين", "admin:moderators", BLUE, "moderators"),
        ("النسخة الاحتياطية", "admin:backup", GREEN, "backup"),
    ]
    visible = [
        button(label, data, color)
        for label, data, color, perm in options
        if has_permission(user_id, perm) or (data == "admin:draws" and has_permission(user_id, "spin"))
    ]
    for i in range(0, len(visible), 2):
        rows.append(visible[i:i + 2])
    rows.append([button("العودة إلى القائمة", "nav:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_home() -> InlineKeyboardMarkup:
    return keyboard([button("العودة إلى القائمة", "nav:home")])


def fmt_user(row: sqlite3.Row) -> str:
    name = html.escape(row["first_name"] or "مستخدم")
    username = f" (@{html.escape(row['username'])})" if row["username"] else ""
    return f"{name}{username} — <code>{row['user_id']}</code>"


async def safe_edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None, parse_mode: str | None = "HTML") -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode, disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        if parse_mode is not None and ("parse entities" in str(exc).lower() or "can't parse" in str(exc).lower()):
            await message.edit_text(text, reply_markup=reply_markup, parse_mode=None, disable_web_page_preview=True)
            return
        raise


async def send_home(message: Message, user_id: int, state: FSMContext | None = None) -> None:
    if state:
        await state.clear()
    welcome = DB.setting("welcome", DEFAULT_WELCOME)
    await message.answer(welcome, reply_markup=main_menu(), disable_web_page_preview=True)


# =========================== الاشتراك الإجباري ===========================
async def missing_subscriptions(bot: Bot, user_id: int, extra_channel_ids: list[int] | None = None) -> list[sqlite3.Row]:
    required = DB.all("SELECT * FROM channels WHERE required_enabled=1 ORDER BY sort_order, title")
    by_id = {int(row["channel_id"]): row for row in required}
    for channel_id in extra_channel_ids or []:
        row = DB.one("SELECT * FROM channels WHERE channel_id=?", (channel_id,))
        if row:
            by_id[channel_id] = row
    missing: list[sqlite3.Row] = []
    for row in by_id.values():
        try:
            member = await bot.get_chat_member(int(row["channel_id"]), user_id)
            if member.status in {"left", "kicked"}:
                missing.append(row)
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
            # لا نسمح بتجاوز الاشتراك إذا تعذر التحقق؛ غالباً يحتاج البوت صلاحية إدارية بالقناة.
            missing.append(row)
    return missing


def subscription_keyboard(rows: list[sqlite3.Row]) -> InlineKeyboardMarkup:
    out: list[list[InlineKeyboardButton]] = []
    for row in rows:
        url = row["invite_link"] or (f"https://t.me/{row['username']}" if row["username"] else None)
        if url:
            out.append([button(str(row["title"]), style=BLUE, url=url)])
    out.append([button("تحقق من الاشتراك", "subs:check", GREEN)])
    return InlineKeyboardMarkup(inline_keyboard=out)


async def ensure_subscribed(target: Message | CallbackQuery, bot: Bot, user_id: int, extras: list[int] | None = None) -> bool:
    user_row = get_user(user_id)
    if user_row and user_row["is_blocked"] and not is_owner(user_id):
        if isinstance(target, CallbackQuery):
            await target.answer("تم تقييد استخدامك لهذا البوت.", show_alert=True)
        else:
            await target.answer("تم تقييد استخدامك لهذا البوت.")
        return False
    if DB.setting("maintenance", "0") == "1" and not is_admin(user_id):
        if isinstance(target, CallbackQuery):
            await target.answer("البوت في وضع الصيانة حالياً.", show_alert=True)
        else:
            await target.answer("البوت في وضع الصيانة حالياً.")
        return False
    missing = await missing_subscriptions(bot, user_id, extras)
    if not missing:
        return True
    text = "لاستخدام البوت، يجب الاشتراك في القنوات التالية أولاً، ثم الضغط على زر التحقق."
    if isinstance(target, CallbackQuery):
        await target.answer("يجب إكمال الاشتراك أولاً. افتح البوت في الخاص للتحقق.", show_alert=True)
        # لا نعدّل رسالة القناة التي احتوت زر المشاركة حتى لا يتغيّر المنشور العام.
        if target.message and target.message.chat.type == ChatType.PRIVATE:
            await safe_edit(target.message, text, subscription_keyboard(missing))
        elif target.message:
            try:
                await target.bot.send_message(user_id, text, reply_markup=subscription_keyboard(missing), disable_web_page_preview=True)
            except (TelegramForbiddenError, TelegramBadRequest):
                pass
    else:
        await target.answer(text, reply_markup=subscription_keyboard(missing), disable_web_page_preview=True)
    return False


# =========================== أوامر البداية والتنقل ===========================
@router.message(CommandStart())
async def start_handler(message: Message, bot: Bot, state: FSMContext) -> None:
    if not message.from_user:
        return
    if message.chat.type != ChatType.PRIVATE:
        await message.answer("افتح البوت في المحادثة الخاصة لاستخدام القائمة.")
        return
    register_user(message.from_user)
    row = get_user(message.from_user.id)
    if row and row["is_blocked"] and not is_owner(message.from_user.id):
        await message.answer("تم تقييد استخدامك لهذا البوت.")
        return
    if DB.setting("maintenance", "0") == "1" and not is_admin(message.from_user.id):
        await message.answer("البوت في وضع الصيانة حالياً. يرجى المحاولة لاحقاً.")
        return
    await state.clear()
    if not await ensure_subscribed(message, bot, message.from_user.id):
        return
    await send_home(message, message.from_user.id)


@router.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("تم إلغاء العملية.", reply_markup=main_menu())


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext) -> None:
    if message.chat.type != ChatType.PRIVATE:
        await message.answer("افتح المحادثة الخاصة مع البوت للوصول إلى لوحة الإدارة.")
        return
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("هذا القسم مخصص للمالك والمشرفين المصرح لهم.")
        return
    await state.clear()
    await message.answer("لوحة الإدارة\nاختر القسم المطلوب.", reply_markup=owner_menu(message.from_user.id))


@router.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data == "nav:home")
async def nav_home(callback: CallbackQuery, bot: Bot, state: FSMContext) -> None:
    if not callback.from_user or not callback.message:
        return
    await state.clear()
    if not await ensure_subscribed(callback, bot, callback.from_user.id):
        return
    await safe_edit(callback.message, DB.setting("welcome", DEFAULT_WELCOME), main_menu())
    await callback.answer()


@router.callback_query(F.data == "subs:check")
async def check_subscriptions(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return
    missing = await missing_subscriptions(bot, callback.from_user.id)
    if missing:
        await callback.answer("لم يكتمل الاشتراك في جميع القنوات بعد.", show_alert=True)
        await safe_edit(callback.message, "ما زال الاشتراك مطلوباً في القنوات التالية:", subscription_keyboard(missing))
    else:
        await callback.answer("تم التحقق من الاشتراك بنجاح.", show_alert=True)
        await safe_edit(callback.message, DB.setting("welcome", DEFAULT_WELCOME), main_menu())


@router.callback_query(F.data.startswith("menu:"))
async def user_menu_callbacks(callback: CallbackQuery, bot: Bot, state: FSMContext) -> None:
    if not callback.from_user or not callback.message:
        return
    if not await ensure_subscribed(callback, bot, callback.from_user.id):
        return
    action = callback.data.split(":", 1)[1]
    if action == "create":
        await state.clear()
        await state.set_state(CreateDraw.description)
        await safe_edit(
            callback.message,
            "إنشاء سحب جديد\n\nأرسل نص منشور السحب. يمكنك استخدام تنسيق HTML للروابط والتنسيق، أو إرسال نص عادي.\nالحد الأقصى 3500 حرف.",
            keyboard([button("إلغاء", "draw:cancel", RED)]),
        )
    elif action == "mydraws":
        rows = DB.all(
            "SELECT DISTINCT d.* FROM draws d LEFT JOIN participants p ON p.draw_id=d.draw_id WHERE d.creator_id=? OR p.user_id=? ORDER BY d.draw_id DESC LIMIT 20",
            (callback.from_user.id, callback.from_user.id),
        )
        buttons = []
        for row in rows:
            buttons.append([button(f"السحب #{row['draw_id']} — {status_ar(row['status'])}", f"draw:details:{row['draw_id']}")])
        buttons.append([button("العودة", "nav:home")])
        await safe_edit(callback.message, "سحوباتي\nاختر السحب لعرض تفاصيله.", InlineKeyboardMarkup(inline_keyboard=buttons))
    elif action == "winners":
        rows = DB.all("SELECT * FROM draws WHERE status='finished' ORDER BY finished_at DESC LIMIT 20")
        lines = ["قائمة الفائزين"]
        for row in rows:
            ids = json.loads(row["winner_ids"] or "[]")
            lines.append(f"السحب #{row['draw_id']}: " + (", ".join(f"<code>{x}</code>" for x in ids) if ids else "لا يوجد"))
        await safe_edit(callback.message, "\n".join(lines), back_home())
    elif action == "account":
        joined = DB.one("SELECT COUNT(*) AS n FROM participants WHERE user_id=?", (callback.from_user.id,))["n"]
        finished = DB.all("SELECT winner_ids FROM draws WHERE status='finished'")
        wins = 0
        for result_row in finished:
            historical_ids = json.loads(result_row["winner_history"] or "[]")
            if not historical_ids:
                historical_ids = json.loads(result_row["winner_ids"] or "[]")
            if callback.from_user.id in historical_ids:
                wins += 1
        u = get_user(callback.from_user.id)
        username = f"@{u['username']}" if u and u["username"] else "غير محدد"
        text = f"حسابي\n\nالاسم: {html.escape(callback.from_user.full_name)}\nالمعرف: <code>{callback.from_user.id}</code>\nاسم المستخدم: {html.escape(username)}\nعدد المشاركات: {joined}\nمرات الفوز: {wins}"
        await safe_edit(callback.message, text, back_home())
    elif action == "policy":
        await safe_edit(callback.message, DB.setting("policy", DEFAULT_POLICY), back_home(), parse_mode=None)
    elif action == "support":
        await safe_edit(callback.message, "دعم روليت مؤمل\n\nيمكنك تقديم دعم اختياري بقيمة 5 نجوم تيليجرام. الدعم تطوعي ولا يمنح ميزات مدفوعة ولا يشترط لاستخدام البوت.", keyboard([button("دعم البوت — 5 نجوم", "support:pay", GREEN)], [button("العودة", "nav:home")]))
    await callback.answer()


@router.callback_query(F.data == "support:pay")
async def support_invoice(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return
    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title="دعم روليت مؤمل",
        description="دعم اختياري لتطوير واستمرار البوت. لا توجد مزايا مدفوعة.",
        payload=f"support:{callback.from_user.id}:{int(time.time())}",
        currency="XTR",
        prices=[LabeledPrice(label="دعم روليت مؤمل", amount=SUPPORT_STARS_AMOUNT)],
        provider_token="",
    )
    await callback.answer("تم إرسال فاتورة الدعم إلى الخاص.")


@router.pre_checkout_query()
async def pre_checkout(pre_checkout: PreCheckoutQuery) -> None:
    await pre_checkout.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(message: Message) -> None:
    if not message.successful_payment:
        return
    DB.audit(message.from_user.id if message.from_user else 0, "support_payment", f"{message.successful_payment.total_amount} XTR")
    await message.answer("شكراً لك على دعم روليت مؤمل.")


# =========================== إنشاء السحب ===========================
class CreateDraw(StatesGroup):
    description = State()
    target = State()
    winners = State()
    custom_winners = State()


@router.message(CreateDraw.description)
async def receive_draw_description(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("أرسل نصاً فقط، ويمكنك تضمين تنسيق HTML.")
        return
    text = message.text.strip()
    if not text or len(text) > MAX_DRAW_TEXT:
        await message.answer(f"النص يجب أن يكون بين 1 و{MAX_DRAW_TEXT} حرفاً.")
        return
    await state.update_data(description=text, conditions=[])
    channels = DB.all("SELECT * FROM channels WHERE publish_enabled=1 ORDER BY sort_order,title")
    if not channels:
        await state.clear()
        await message.answer("لا توجد قنوات نشر مضافة حالياً. اطلب من مالك البوت إضافة قناة من لوحة الإدارة.", reply_markup=main_menu())
        return
    rows = [[button(str(ch["title"]), f"draw:channel:{ch['channel_id']}")] for ch in channels]
    rows.append([button("إلغاء", "draw:cancel", RED)])
    await state.set_state(CreateDraw.target)
    await message.answer("اختر القناة التي تريد نشر السحب فيها:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("draw:channel:"), CreateDraw.target)
async def choose_draw_channel(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    channel_id = int(callback.data.rsplit(":", 1)[1])
    channel = DB.one("SELECT * FROM channels WHERE channel_id=? AND publish_enabled=1", (channel_id,))
    if not channel:
        await callback.answer("القناة غير متاحة.", show_alert=True)
        return
    await state.update_data(channel_id=channel_id)
    rows: list[list[InlineKeyboardButton]] = []
    opts = list(PARTICIPANT_OPTIONS)
    for i in range(0, len(opts), 3):
        rows.append([button(str(n), f"draw:target:{n}", GREEN) for n in opts[i:i + 3]])
    rows.append([button("إلغاء", "draw:cancel", RED)])
    await safe_edit(callback.message, f"القناة المختارة: {html.escape(channel['title'])}\n\nاختر العدد المطلوب للمشاركين:", InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("draw:target:"), CreateDraw.target)
async def choose_draw_target(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    target = int(callback.data.rsplit(":", 1)[1])
    if target not in PARTICIPANT_OPTIONS:
        await callback.answer("عدد غير صالح.", show_alert=True)
        return
    await state.update_data(target_count=target)
    rows = [[button(str(n), f"draw:winners:{n}", GREEN if n == 1 else BLUE) for n in range(1, min(5, int((await state.get_data()).get("target_count", 5))) + 1)]]
    rows.append([button("إدخال عدد آخر", "draw:winners:custom")])
    rows.append([button("إلغاء", "draw:cancel", RED)])
    await safe_edit(callback.message, "اختر عدد الفائزين أو أدخل عدداً آخر لا يتجاوز عدد المشاركين المطلوب:", InlineKeyboardMarkup(inline_keyboard=rows))
    await state.set_state(CreateDraw.winners)
    await callback.answer()


@router.callback_query(F.data.regexp(r"^draw:winners:\d+$"), CreateDraw.winners)
async def choose_draw_winners(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    winners = int(callback.data.rsplit(":", 1)[1])
    data = await state.get_data()
    if winners < 1 or winners > int(data.get("target_count", 1)):
        await callback.answer("عدد الفائزين غير صالح.", show_alert=True)
        return
    await state.update_data(winners_count=winners)
    channels = DB.all("SELECT * FROM channels WHERE required_enabled=0 AND publish_enabled=1 ORDER BY title")
    rows: list[list[InlineKeyboardButton]] = []
    if channels:
        for ch in channels:
            rows.append([button(f"إضافة شرط اشتراك: {ch['title']}", f"draw:condition:{ch['channel_id']}")])
    rows.append([button("متابعة إلى المعاينة", "draw:preview", GREEN)])
    rows.append([button("إلغاء", "draw:cancel", RED)])
    await safe_edit(
        callback.message,
        "الشروط الإضافية اختيارية. يمكنك اختيار قناة أو أكثر ليكون الاشتراك بها شرطاً لهذا السحب، أو المتابعة دون شروط إضافية.\n\nالقنوات المحددة تظهر بعلامة [محدد].",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


@router.callback_query(F.data == "draw:winners:custom", CreateDraw.winners)
async def custom_winners_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    data = await state.get_data()
    await state.set_state(CreateDraw.custom_winners)
    await safe_edit(callback.message, f"أرسل عدد الفائزين كرقم من 1 إلى {data.get('target_count', 1)}.", keyboard([button("إلغاء", "draw:cancel", RED)]))
    await callback.answer()


@router.message(CreateDraw.custom_winners)
async def custom_winners_receive(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    try:
        winners = int((message.text or "").strip())
    except ValueError:
        await message.answer("أرسل رقماً صحيحاً.")
        return
    target = int(data.get("target_count", 0))
    if not 1 <= winners <= target:
        await message.answer(f"عدد الفائزين يجب أن يكون بين 1 و{target}.")
        return
    await state.update_data(winners_count=winners)
    await state.set_state(CreateDraw.winners)
    channels = DB.all("SELECT * FROM channels WHERE required_enabled=0 AND publish_enabled=1 ORDER BY title")
    rows = [[button(f"إضافة شرط اشتراك: {ch['title']}", f"draw:condition:{ch['channel_id']}")] for ch in channels]
    rows.extend([[button("متابعة إلى المعاينة", "draw:preview", GREEN)], [button("إلغاء", "draw:cancel", RED)]])
    await message.answer("الشروط الإضافية اختيارية. يمكنك اختيار قناة أو أكثر ليكون الاشتراك بها شرطاً لهذا السحب، أو المتابعة دون شروط إضافية.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("draw:condition:"), CreateDraw.winners)
async def toggle_draw_condition(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    channel_id = int(callback.data.rsplit(":", 1)[1])
    data = await state.get_data()
    selected = set(data.get("conditions", []))
    if channel_id in selected:
        selected.remove(channel_id)
    else:
        selected.add(channel_id)
    await state.update_data(conditions=list(selected))
    channels = DB.all("SELECT * FROM channels WHERE required_enabled=0 AND publish_enabled=1 ORDER BY title")
    rows = []
    for ch in channels:
        prefix = "[محدد] " if int(ch["channel_id"]) in selected else ""
        rows.append([button(prefix + str(ch["title"]), f"draw:condition:{ch['channel_id']}", GREEN if prefix else BLUE)])
    rows.extend([[button("متابعة إلى المعاينة", "draw:preview", GREEN)], [button("إلغاء", "draw:cancel", RED)]])
    await safe_edit(callback.message, "الشروط الإضافية اختيارية. اختر قناة أو أكثر، ثم تابع.\n\nالقنوات المحددة عليها [محدد].", InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer("تم تحديث الشروط.")


@router.callback_query(F.data == "draw:preview", CreateDraw.winners)
async def preview_draw(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    data = await state.get_data()
    channel = DB.one("SELECT * FROM channels WHERE channel_id=?", (data.get("channel_id"),))
    if not channel:
        await callback.answer("القناة لم تعد متاحة.", show_alert=True)
        return
    conditions = DB.all(
        f"SELECT title FROM channels WHERE channel_id IN ({','.join('?' for _ in data.get('conditions', []))}) ORDER BY title" if data.get("conditions") else "SELECT title FROM channels WHERE 1=0",
        tuple(data.get("conditions", [])),
    )
    condition_text = "، ".join(html.escape(x["title"]) for x in conditions) or "لا توجد شروط إضافية"
    description = data["description"]
    preview = (
        "معاينة السحب\n\n" + description +
        f"\n\nالقناة: <b>{html.escape(channel['title'])}</b>" +
        f"\nالعدد المطلوب: <b>{data['target_count']}</b>" +
        f"\nعدد الفائزين: <b>{data['winners_count']}</b>" +
        f"\nشروط الاشتراك الإضافية: {condition_text}" +
        "\n\nلن يتم اختيار الفائز تلقائياً؛ يبدأ المالك أو المشرف المخول تدوير الروليت يدوياً."
    )
    await safe_edit(callback.message, preview, keyboard([button("نشر السحب", "draw:publish", GREEN)], [button("إلغاء", "draw:cancel", RED)]))
    await callback.answer()


@router.callback_query(F.data == "draw:publish", CreateDraw.winners)
async def publish_draw(callback: CallbackQuery, bot: Bot, state: FSMContext) -> None:
    if not callback.from_user or not callback.message:
        return
    data = await state.get_data()
    ch = DB.one("SELECT * FROM channels WHERE channel_id=? AND publish_enabled=1", (data.get("channel_id"),))
    if not ch:
        await callback.answer("القناة غير متاحة.", show_alert=True)
        return
    draw_id: int | None = None
    sent = None
    try:
        cur = DB.execute(
            """INSERT INTO draws(creator_id,channel_id,channel_title,channel_username,description,target_count,winners_count,status,created_at)
               VALUES(?,?,?,?,?,?,?,'open',?)""",
            (callback.from_user.id, ch["channel_id"], ch["title"], ch["username"], data["description"], data["target_count"], data["winners_count"], now()),
        )
        draw_id = int(cur.lastrowid)
        for channel_id in data.get("conditions", []):
            DB.execute("INSERT OR IGNORE INTO draw_conditions(draw_id,channel_id) VALUES(?,?)", (draw_id, channel_id))
        post_text = draw_post_text(draw_id)
        markup = draw_post_keyboard(draw_id)
        try:
            sent = await bot.send_message(int(ch["channel_id"]), post_text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        except TelegramBadRequest:
            original_description = data["description"]
            DB.execute("UPDATE draws SET description=? WHERE draw_id=?", (html.escape(original_description), draw_id))
            plain_text = (
                f"سحب جديد — روليت مؤمل\n\n{original_description}\n\n"
                f"عدد المشاركين: 0/{data['target_count']}\nعدد الفائزين: {data['winners_count']}\nرقم السحب: #{draw_id}"
            )
            sent = await bot.send_message(int(ch["channel_id"]), plain_text, reply_markup=markup, parse_mode=None, disable_web_page_preview=True)
        DB.execute("UPDATE draws SET message_id=? WHERE draw_id=?", (sent.message_id, draw_id))
        if ch["username"]:
            link = f"https://t.me/{ch['username']}/{sent.message_id}"
        else:
            raw = str(ch["channel_id"])
            internal = raw[4:] if raw.startswith("-100") else raw.lstrip("-")
            link = f"https://t.me/c/{internal}/{sent.message_id}"
        try:
            await bot.edit_message_reply_markup(
                chat_id=int(ch["channel_id"]), message_id=sent.message_id,
                reply_markup=draw_post_keyboard(draw_id, link),
            )
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
            # نشر السحب اكتمل؛ تعذّر إضافة زر المشاركة لا يلغي المنشور.
            log.exception("Could not append share button")
        DB.audit(callback.from_user.id, "draw_published", f"draw={draw_id}; channel={ch['channel_id']}")
        await state.clear()
        await safe_edit(callback.message, f"تم نشر السحب بنجاح.\nرقم السحب: <b>#{draw_id}</b>\nالقناة: {html.escape(ch['title'])}", back_home())
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError) as exc:
        log.exception("Failed to publish draw")
        if draw_id is not None and sent is None:
            DB.execute("UPDATE draws SET status='stopped',finished_at=? WHERE draw_id=?", (now(), draw_id))
        if sent is not None:
            await callback.answer("تم نشر السحب، لكن تعذر إكمال بعض تفاصيل الواجهة.", show_alert=True)
        else:
            await callback.answer("تعذر النشر. تأكد أن البوت مشرف في القناة ويملك صلاحية نشر الرسائل.", show_alert=True)
        DB.audit(callback.from_user.id, "draw_publish_failed", str(exc))
    except Exception:
        log.exception("Unexpected publish error")
        if draw_id is not None and sent is None:
            DB.execute("UPDATE draws SET status='stopped',finished_at=? WHERE draw_id=?", (now(), draw_id))
        await callback.answer("حدث خطأ أثناء النشر. لم تكتمل العملية.", show_alert=True)


def draw_post_text(draw_id: int) -> str:
    row = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not row:
        return "السحب غير متاح."
    count = DB.one("SELECT COUNT(*) AS n FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))["n"]
    status_text = "مفتوح للمشاركة" if row["status"] == "open" else status_ar(row["status"])
    return (
        f"<b>سحب جديد — روليت مؤمل</b>\n\n{row['description']}\n\n"
        f"عدد المشاركين: <b>{count}/{row['target_count']}</b>\n"
        f"عدد الفائزين: <b>{row['winners_count']}</b>\n"
        f"الحالة: <b>{html.escape(status_text)}</b>\n"
        f"رقم السحب: <code>#{draw_id}</code>"
    )


def draw_post_keyboard(draw_id: int, share_url: str | None = None) -> InlineKeyboardMarkup:
    rows = [
        [button("المشاركة", f"join:{draw_id}", GREEN), button("تفاصيل السحب", f"draw:public:{draw_id}", BLUE)],
    ]
    if share_url:
        rows.append([button("مشاركة رابط السحب", style=BLUE, url=f"https://t.me/share/url?url={quote(share_url, safe='')}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def status_ar(status: str) -> str:
    return {"open": "مفتوح", "ready": "اكتمل العدد بانتظار التدوير", "spinning": "جاري التدوير", "finished": "منتهٍ", "stopped": "متوقف"}.get(status, status)


@router.callback_query(F.data == "draw:cancel")
async def cancel_draw(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await safe_edit(callback.message, "تم إلغاء إنشاء السحب.", main_menu())
    await callback.answer()


# =========================== المشاركة وتفاصيل السحب ===========================
@router.callback_query(F.data.startswith("join:"))
async def join_draw(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return
    register_user(callback.from_user)
    draw_id = int(callback.data.split(":", 1)[1])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw or draw["status"] not in {"open", "ready"}:
        await callback.answer("هذا السحب غير متاح للمشاركة.", show_alert=True)
        return
    extra = [int(x["channel_id"]) for x in DB.all("SELECT channel_id FROM draw_conditions WHERE draw_id=?", (draw_id,))]
    if not await ensure_subscribed(callback, bot, callback.from_user.id, extra):
        return
    # أعد قراءة الحالة بعد التحقق الشبكي حتى لا تُسجّل مشاركة بالتزامن مع بدء التدوير.
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw or draw["status"] not in {"open", "ready"}:
        await callback.answer("تم إغلاق المشاركة في هذا السحب.", show_alert=True)
        return
    count = int(DB.one("SELECT COUNT(*) AS n FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))["n"])
    if count >= int(draw["target_count"]):
        await callback.answer("اكتمل عدد المشاركين. انتظر بدء المالك للروليت.", show_alert=True)
        return
    try:
        DB.execute(
            "INSERT INTO participants(draw_id,user_id,username,first_name,joined_at) VALUES(?,?,?,?,?)",
            (draw_id, callback.from_user.id, callback.from_user.username, callback.from_user.first_name or "", now()),
        )
    except sqlite3.IntegrityError:
        await callback.answer("أنت مسجل بالفعل في هذا السحب.", show_alert=True)
        return
    count += 1
    if count >= int(draw["target_count"]):
        DB.execute("UPDATE draws SET status='ready' WHERE draw_id=? AND status='open'", (draw_id,))
    try:
        await bot.edit_message_text(
            chat_id=int(draw["channel_id"]), message_id=int(draw["message_id"]),
            text=draw_post_text(draw_id), reply_markup=draw_post_keyboard(draw_id, get_draw_link(draw)),
            parse_mode=ParseMode.HTML, disable_web_page_preview=True,
        )
    except TelegramBadRequest:
        pass
    await callback.answer(f"تم تسجيل مشاركتك. عدد المشاركين: {count}/{draw['target_count']}.", show_alert=True)
    DB.audit(callback.from_user.id, "joined_draw", f"draw={draw_id}")


def get_draw_link(draw: sqlite3.Row) -> str:
    if draw["channel_username"]:
        return f"https://t.me/{draw['channel_username']}/{draw['message_id']}"
    raw = str(draw["channel_id"])
    internal = raw[4:] if raw.startswith("-100") else raw.lstrip("-")
    return f"https://t.me/c/{internal}/{draw['message_id']}"


@router.callback_query(F.data.startswith("draw:public:"))
async def public_draw_details(callback: CallbackQuery) -> None:
    if not callback.message:
        return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw:
        await callback.answer("السحب غير موجود.", show_alert=True)
        return
    count = DB.one("SELECT COUNT(*) AS n FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))["n"]
    await callback.answer(
        f"السحب #{draw_id}\nالقناة: {draw['channel_title']}\nالمشاركون: {count}/{draw['target_count']}\nالفائزون المطلوبون: {draw['winners_count']}\nالحالة: {status_ar(draw['status'])}",
        show_alert=True,
    )


@router.callback_query(F.data.startswith("draw:details:"))
async def user_draw_details(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message:
        return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw:
        await callback.answer("السحب غير موجود.", show_alert=True)
        return
    is_creator = int(draw["creator_id"]) == callback.from_user.id
    is_participant = DB.one("SELECT 1 FROM participants WHERE draw_id=? AND user_id=?", (draw_id, callback.from_user.id)) is not None
    if not (is_creator or is_participant or is_admin(callback.from_user.id)):
        await callback.answer("لا تملك صلاحية عرض هذا السحب.", show_alert=True)
        return
    count = DB.one("SELECT COUNT(*) AS n FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))["n"]
    text = f"تفاصيل السحب #{draw_id}\n\nالقناة: {html.escape(draw['channel_title'])}\nعدد المشاركين: {count}/{draw['target_count']}\nعدد الفائزين: {draw['winners_count']}\nالحالة: {status_ar(draw['status'])}\n\n{html.escape(draw['description'])}"
    await safe_edit(callback.message, text, back_home())
    await callback.answer()


# =========================== لوحة الإدارة ===========================
@router.callback_query(F.data.in_({
    "admin:stats", "admin:users", "admin:draws", "admin:channels",
    "admin:broadcast", "admin:settings", "admin:maintenance",
    "admin:moderators", "admin:backup",
}))
async def admin_callbacks(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return
    action = callback.data.split(":", 1)[1]
    await state.clear()
    if action in {"stats", "users"} and not has_permission(callback.from_user.id, "users"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action == "draws" and not has_permission(callback.from_user.id, "draws") and not has_permission(callback.from_user.id, "spin"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action == "channels" and not has_permission(callback.from_user.id, "channels"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action == "broadcast" and not has_permission(callback.from_user.id, "broadcast"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action in {"settings", "maintenance"} and not has_permission(callback.from_user.id, "settings"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action == "moderators" and not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return
    if action == "backup" and not has_permission(callback.from_user.id, "backup"):
        await callback.answer("ليست لديك صلاحية هذا القسم.", show_alert=True); return

    if action == "stats":
        users = DB.one("SELECT COUNT(*) AS n FROM users")["n"]
        groups = DB.one("SELECT COUNT(*) AS n FROM groups")["n"]
        channels = DB.one("SELECT COUNT(*) AS n FROM channels")["n"]
        draws = DB.one("SELECT COUNT(*) AS n FROM draws")["n"]
        active = DB.one("SELECT COUNT(*) AS n FROM draws WHERE status IN ('open','ready','spinning')")["n"]
        finished = DB.one("SELECT COUNT(*) AS n FROM draws WHERE status='finished'")["n"]
        text = f"إحصائيات البوت\n\nعدد المستخدمين: {users}\nعدد المجموعات المسجلة: {groups}\nعدد القنوات: {channels}\nإجمالي السحوبات: {draws}\nالسحوبات النشطة: {active}\nالسحوبات المنتهية: {finished}"
        await safe_edit(callback.message, text, admin_back(callback.from_user.id))
    elif action == "users":
        rows = DB.all("SELECT * FROM users ORDER BY created_at DESC LIMIT 15")
        kb = [[button(f"{r['first_name'] or 'مستخدم'} — {r['user_id']}", f"admin:user:{r['user_id']}")] for r in rows]
        kb.append([button("البحث بواسطة المعرف", "admin:usersearch", GREEN)])
        kb.append([button("العودة", "admin:home")])
        await safe_edit(callback.message, "إدارة المستخدمين\nآخر المستخدمين المسجلين:", InlineKeyboardMarkup(inline_keyboard=kb))
    elif action == "draws":
        rows = DB.all("SELECT * FROM draws ORDER BY draw_id DESC LIMIT 20")
        kb = [[button(f"السحب #{r['draw_id']} — {status_ar(r['status'])}", f"admin:draw:{r['draw_id']}")] for r in rows]
        kb.append([button("العودة", "admin:home")])
        await safe_edit(callback.message, "إدارة السحوبات\nاختر السحب المطلوب:", InlineKeyboardMarkup(inline_keyboard=kb))
    elif action == "channels":
        rows = DB.all("SELECT * FROM channels ORDER BY sort_order,title")
        kb = [[button(f"{r['title']} | نشر: {'نعم' if r['publish_enabled'] else 'لا'} | إجباري: {'نعم' if r['required_enabled'] else 'لا'}", f"admin:channel:{r['channel_id']}")] for r in rows]
        kb.extend([[button("إضافة قناة", "admin:channeladd", GREEN)], [button("العودة", "admin:home")]])
        await safe_edit(callback.message, "إدارة القنوات\nأضف القناة بعد إضافة البوت إليها مشرفاً ومنحه صلاحية النشر أو دعوة الأعضاء حسب الاستخدام.", InlineKeyboardMarkup(inline_keyboard=kb))
    elif action == "broadcast":
        await state.set_state(AdminFlow.broadcast)
        await safe_edit(callback.message, "أرسل نص الإذاعة. سيتم إرساله إلى المستخدمين الذين بدأوا البوت ولم يتم حظرهم.", keyboard([button("إلغاء", "admin:home", RED)]))
    elif action == "settings":
        await safe_edit(callback.message, "إعدادات البوت", keyboard(
            [button("تعديل رسالة الترحيب", "admin:set:welcome")],
            [button("تعديل سياسة الاستخدام", "admin:set:policy")],
            [button("تعديل رسالة الفوز", "admin:set:winner")],
            [button("العودة", "admin:home")],
        ))
    elif action == "maintenance":
        current = DB.setting("maintenance", "0") == "1"
        await safe_edit(callback.message, f"وضع الصيانة حالياً: {'مفعل' if current else 'متوقف'}\n\nعند التفعيل يتوقف استخدام البوت للمستخدمين غير المصرح لهم.", keyboard(
            [button("إيقاف الصيانة" if current else "تفعيل الصيانة", "admin:maintenance:toggle", GREEN if current else RED)],
            [button("العودة", "admin:home")],
        ))
    elif action == "moderators":
        rows = DB.all("SELECT * FROM moderators ORDER BY added_at DESC")
        kb = [[button(f"{r['first_name'] or 'مشرف'} — {r['user_id']}", f"admin:moderator:{r['user_id']}")] for r in rows]
        kb.extend([[button("إضافة مشرف", "admin:moderatoradd", GREEN)], [button("العودة", "admin:home")]])
        await safe_edit(callback.message, "إدارة المشرفين\nأنت تحدد صلاحيات كل مشرف بشكل منفصل.", InlineKeyboardMarkup(inline_keyboard=kb))
    elif action == "backup":
        await safe_edit(callback.message, "النسخ الاحتياطي والاستعادة\nيمكنك تنزيل نسخة من قاعدة بيانات البوت أو إرسال ملف نسخة احتياطية لاستعادته.", keyboard(
            [button("إنشاء نسخة احتياطية", "admin:backup:create", GREEN)],
            [button("استعادة نسخة احتياطية", "admin:backup:restore", RED)],
            [button("العودة", "admin:home")],
        ))
    await callback.answer()


def admin_back(user_id: int) -> InlineKeyboardMarkup:
    return keyboard([button("العودة إلى لوحة الإدارة", "admin:home")], [button("القائمة الرئيسية", "nav:home")])


class AdminFlow(StatesGroup):
    broadcast = State()
    add_channel = State()
    add_moderator = State()
    search_user = State()
    edit_setting = State()
    restore_backup = State()
    edit_draw = State()


@router.callback_query(F.data == "admin:home")
async def admin_home(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not is_admin(callback.from_user.id):
        await callback.answer("غير مصرح.", show_alert=True); return
    await state.clear()
    await safe_edit(callback.message, "لوحة الإدارة\nاختر القسم المطلوب.", owner_menu(callback.from_user.id))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:user:"))
async def admin_user_detail(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "users"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    user = get_user(uid)
    if not user:
        await callback.answer("المستخدم غير موجود.", show_alert=True); return
    state = "محظور" if user["is_blocked"] else "نشط"
    toggle = "فك الحظر" if user["is_blocked"] else "حظر المستخدم"
    color = GREEN if user["is_blocked"] else RED
    await safe_edit(callback.message, f"بيانات المستخدم\n\n{fmt_user(user)}\nالحالة: {state}\nتاريخ التسجيل: {user['created_at']}", keyboard(
        [button(toggle, f"admin:userblock:{uid}", color)],
        [button("العودة", "admin:users")],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:userblock:"))
async def admin_toggle_user_block(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "users"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    user = get_user(uid)
    if not user:
        await callback.answer("المستخدم غير موجود.", show_alert=True); return
    if uid == OWNER_ID:
        await callback.answer("لا يمكن حظر المالك الأساسي.", show_alert=True); return
    value = 0 if user["is_blocked"] else 1
    DB.execute("UPDATE users SET is_blocked=? WHERE user_id=?", (value, uid))
    DB.audit(callback.from_user.id, "user_block" if value else "user_unblock", str(uid))
    await callback.answer("تم تحديث حالة المستخدم.", show_alert=True)
    if callback.message:
        await admin_user_detail_proxy(callback, uid)


async def admin_user_detail_proxy(callback: CallbackQuery, uid: int) -> None:
    user = get_user(uid)
    if not user or not callback.message:
        return
    state = "محظور" if user["is_blocked"] else "نشط"
    toggle = "فك الحظر" if user["is_blocked"] else "حظر المستخدم"
    await safe_edit(callback.message, f"بيانات المستخدم\n\n{fmt_user(user)}\nالحالة: {state}", keyboard(
        [button(toggle, f"admin:userblock:{uid}", GREEN if user["is_blocked"] else RED)],
        [button("العودة", "admin:users")],
    ))


@router.callback_query(F.data == "admin:usersearch")
async def admin_user_search_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "users") or not callback.message:
        await callback.answer("غير مصرح.", show_alert=True); return
    await state.set_state(AdminFlow.search_user)
    await safe_edit(callback.message, "أرسل رقم معرف المستخدم للبحث عنه.", keyboard([button("إلغاء", "admin:users", RED)]))
    await callback.answer()


@router.message(AdminFlow.search_user)
async def admin_user_search_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "users"):
        await state.clear(); return
    try:
        uid = int((message.text or "").strip())
    except ValueError:
        await message.answer("أرسل رقماً صحيحاً."); return
    user = get_user(uid)
    await state.clear()
    if not user:
        await message.answer("لم يتم العثور على مستخدم مسجل بهذا المعرف.", reply_markup=admin_back(message.from_user.id)); return
    await message.answer(f"بيانات المستخدم\n\n{fmt_user(user)}\nالحالة: {'محظور' if user['is_blocked'] else 'نشط'}", reply_markup=keyboard([button("فتح ملف المستخدم", f"admin:user:{uid}")], [button("العودة", "admin:home")]))


# =========================== إدارة السحوبات والروليت ===========================
@router.callback_query(F.data.startswith("admin:draw:"))
async def admin_draw_detail(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not (has_permission(callback.from_user.id, "draws") or has_permission(callback.from_user.id, "spin")):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw:
        await callback.answer("السحب غير موجود.", show_alert=True); return
    count = DB.one("SELECT COUNT(*) AS n FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))["n"]
    rows = []
    if draw["status"] in {"open", "ready"} and has_permission(callback.from_user.id, "spin"):
        rows.append([button("بدء تدوير الروليت", f"admin:spinconfirm:{draw_id}", GREEN)])
    if draw["status"] in {"open", "ready"} and has_permission(callback.from_user.id, "draws"):
        rows.append([button("إيقاف السحب", f"admin:stopconfirm:{draw_id}", RED)])
    if draw["status"] == "finished" and has_permission(callback.from_user.id, "spin"):
        rows.append([button("إعادة السحب", f"admin:rerollconfirm:{draw_id}", GREEN)])
    if has_permission(callback.from_user.id, "draws"):
        rows.append([button("عرض المشاركين واستبعاد مشارك", f"admin:participants:{draw_id}")])
        rows.append([button("تعديل نص السحب", f"admin:drawedit:{draw_id}")])
        rows.append([button("تصدير المشاركين", f"admin:export:{draw_id}")])
    rows.append([button("العودة", "admin:draws")])
    text = f"إدارة السحب #{draw_id}\n\nالقناة: {html.escape(draw['channel_title'])}\nالمنشئ: <code>{draw['creator_id']}</code>\nالمشاركون: {count}/{draw['target_count']}\nعدد الفائزين: {draw['winners_count']}\nالحالة: {status_ar(draw['status'])}"
    await safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:spinconfirm:"))
async def spin_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "spin"):
        await callback.answer("ليست لديك صلاحية تدوير الروليت.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    await safe_edit(callback.message, f"هل تريد بدء تدوير الروليت للسحب #{draw_id} الآن؟ سيتم اختيار الفائزين عشوائياً من المشاركين غير المستبعدين.", keyboard(
        [button("تأكيد التدوير", f"admin:spin:{draw_id}", GREEN)],
        [button("إلغاء", f"admin:draw:{draw_id}", RED)],
    ))
    await callback.answer()


async def perform_spin(callback: CallbackQuery, bot: Bot, draw_id: int, reroll: bool = False) -> None:
    if not callback.from_user or not callback.message:
        return
    if not has_permission(callback.from_user.id, "spin"):
        await callback.answer("ليست لديك صلاحية تدوير الروليت.", show_alert=True); return
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    allowed_status = {"finished"} if reroll else {"open", "ready"}
    if not draw or draw["status"] not in allowed_status:
        await callback.answer("حالة السحب لا تسمح بهذه العملية.", show_alert=True); return
    candidates = DB.all("SELECT * FROM participants WHERE draw_id=? AND is_excluded=0 ORDER BY joined_at", (draw_id,))
    previous = set(json.loads(draw["winner_history"] or "[]")) | set(json.loads(draw["winner_ids"] or "[]"))
    if reroll:
        candidates = [p for p in candidates if int(p["user_id"]) not in previous]
    if not candidates:
        await callback.answer("لا يوجد مشاركون مؤهلون للتدوير.", show_alert=True); return
    count = min(int(draw["winners_count"]), len(candidates))
    previous_status = draw["status"]
    changed = DB.execute(
        "UPDATE draws SET status='spinning' WHERE draw_id=? AND status=?",
        (draw_id, previous_status),
    ).rowcount
    if changed != 1:
        await callback.answer("هناك عملية تدوير أخرى جارية لهذا السحب.", show_alert=True); return
    await callback.answer("بدأ تدوير الروليت.")
    try:
        await safe_edit(callback.message, f"جاري تدوير الروليت للسحب #{draw_id}...", None)
        await asyncio.sleep(1.0)
    except Exception:
        DB.execute("UPDATE draws SET status=? WHERE draw_id=? AND status='spinning'", (previous_status, draw_id))
        raise
    winners = random.SystemRandom().sample(candidates, count)
    winner_ids = [int(x["user_id"]) for x in winners]
    history = sorted(previous | set(winner_ids))
    DB.execute("UPDATE draws SET status='finished',winner_ids=?,winner_history=?,finished_at=? WHERE draw_id=?", (json.dumps(winner_ids), json.dumps(history), now(), draw_id))
    DB.audit(callback.from_user.id, "draw_spun" if not reroll else "draw_rerolled", f"draw={draw_id}; winners={winner_ids}")
    lines = [f"تم إعلان نتيجة السحب #{draw_id}", ""]
    for i, winner in enumerate(winners, 1):
        label = html.escape(winner["first_name"] or "الفائز")
        if winner["username"]:
            label += f" (@{html.escape(winner['username'])})"
        lines.append(f"{i}. {label} — <code>{winner['user_id']}</code>")
    result_text = "\n".join(lines)
    try:
        await bot.edit_message_text(
            draw_post_text(draw_id),
            chat_id=int(draw["channel_id"]),
            message_id=int(draw["message_id"]),
            reply_markup=None,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
        log.exception("Could not update the original draw post")
    try:
        await bot.send_message(int(draw["channel_id"]), result_text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
        log.exception("Could not post winners to channel")
    custom = DB.setting("winner_message", "مبروك، لقد فزت في السحب رقم {draw_id} من روليت مؤمل.")
    for winner in winners:
        try:
            await bot.send_message(int(winner["user_id"]), custom.format(draw_id=draw_id))
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
            pass
        await asyncio.sleep(0.04)
    participant_ids = DB.all("SELECT user_id FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,))
    for p in participant_ids:
        uid = int(p["user_id"])
        if uid in winner_ids:
            continue
        try:
            await bot.send_message(uid, f"انتهى السحب رقم {draw_id}. شكراً لمشاركتك.")
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
            pass
        await asyncio.sleep(0.04)
    await safe_edit(callback.message, result_text, keyboard(
        [button("إدارة السحب", f"admin:draw:{draw_id}")],
        [button("العودة إلى لوحة الإدارة", "admin:home")],
    ))


@router.callback_query(F.data.startswith("admin:spin:"))
async def spin_draw_callback(callback: CallbackQuery, bot: Bot) -> None:
    await perform_spin(callback, bot, int(callback.data.rsplit(":", 1)[1]), False)


@router.callback_query(F.data.startswith("admin:rerollconfirm:"))
async def reroll_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "spin"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    await safe_edit(callback.message, f"إعادة السحب #{draw_id}\nسيتم استبعاد الفائزين السابقين من الاختيار.", keyboard(
        [button("تأكيد إعادة السحب", f"admin:reroll:{draw_id}", GREEN)],
        [button("إلغاء", f"admin:draw:{draw_id}", RED)],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:reroll:"))
async def reroll_draw_callback(callback: CallbackQuery, bot: Bot) -> None:
    await perform_spin(callback, bot, int(callback.data.rsplit(":", 1)[1]), True)


@router.callback_query(F.data.startswith("admin:stopconfirm:"))
async def stop_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    await safe_edit(callback.message, f"هل أنت متأكد من إيقاف السحب #{draw_id}؟ لن يتم قبول مشاركات جديدة.", keyboard(
        [button("تأكيد الإيقاف", f"admin:stop:{draw_id}", RED)],
        [button("تراجع", f"admin:draw:{draw_id}")],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:stop:"))
async def stop_draw(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw or draw["status"] not in {"open", "ready"}:
        await callback.answer("السحب غير نشط.", show_alert=True); return
    DB.execute("UPDATE draws SET status='stopped',finished_at=? WHERE draw_id=?", (now(), draw_id))
    DB.audit(callback.from_user.id, "draw_stopped", str(draw_id))
    try:
        await bot.edit_message_text(draw_post_text(draw_id), int(draw["channel_id"]), int(draw["message_id"]), reply_markup=None, parse_mode=ParseMode.HTML)
    except TelegramBadRequest:
        pass
    for participant in DB.all("SELECT user_id FROM participants WHERE draw_id=? AND is_excluded=0", (draw_id,)):
        try:
            await bot.send_message(int(participant["user_id"]), f"تم إيقاف السحب رقم {draw_id}.")
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
            pass
        await asyncio.sleep(0.04)
    await safe_edit(callback.message, f"تم إيقاف السحب #{draw_id}.", admin_back(callback.from_user.id))
    await callback.answer("تم الإيقاف.")


@router.callback_query(F.data.startswith("admin:participants:"))
async def list_draw_participants(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    rows = DB.all("SELECT * FROM participants WHERE draw_id=? ORDER BY joined_at DESC LIMIT 30", (draw_id,))
    kb = []
    for row in rows:
        label = row["first_name"] or str(row["user_id"])
        state = "مستبعد" if row["is_excluded"] else "مشارك"
        kb.append([button(f"{label} — {state}", f"admin:exclude:{draw_id}:{row['user_id']}", RED if not row["is_excluded"] else GREEN)])
    kb.append([button("العودة", f"admin:draw:{draw_id}")])
    await safe_edit(callback.message, f"المشاركون في السحب #{draw_id}\nاضغط على المشارك لتبديل حالة الاستبعاد.", InlineKeyboardMarkup(inline_keyboard=kb))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:exclude:"))
async def toggle_exclude(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    _, _, _, draw_id, user_id = callback.data.split(":")
    row = DB.one("SELECT is_excluded FROM participants WHERE draw_id=? AND user_id=?", (int(draw_id), int(user_id)))
    if not row:
        await callback.answer("المشارك غير موجود.", show_alert=True); return
    value = 0 if row["is_excluded"] else 1
    DB.execute("UPDATE participants SET is_excluded=? WHERE draw_id=? AND user_id=?", (value, int(draw_id), int(user_id)))
    DB.audit(callback.from_user.id, "participant_excluded" if value else "participant_restored", f"draw={draw_id}; user={user_id}")
    await callback.answer("تم تحديث حالة المشارك.")
    if callback.message:
        await list_draw_participants_proxy(callback, int(draw_id))


async def list_draw_participants_proxy(callback: CallbackQuery, draw_id: int) -> None:
    rows = DB.all("SELECT * FROM participants WHERE draw_id=? ORDER BY joined_at DESC LIMIT 30", (draw_id,))
    kb = []
    for row in rows:
        label = row["first_name"] or str(row["user_id"])
        state = "مستبعد" if row["is_excluded"] else "مشارك"
        kb.append([button(f"{label} — {state}", f"admin:exclude:{draw_id}:{row['user_id']}", GREEN if row["is_excluded"] else RED)])
    kb.append([button("العودة", f"admin:draw:{draw_id}")])
    if callback.message:
        await safe_edit(callback.message, f"المشاركون في السحب #{draw_id}\nاضغط على المشارك لتبديل حالة الاستبعاد.", InlineKeyboardMarkup(inline_keyboard=kb))


@router.callback_query(F.data.startswith("admin:export:"))
async def export_draw_participants(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    rows = DB.all("SELECT user_id,username,first_name,joined_at,is_excluded FROM participants WHERE draw_id=? ORDER BY joined_at", (draw_id,))
    import io
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["user_id", "username", "first_name", "joined_at", "excluded"])
    for row in rows:
        writer.writerow([row["user_id"], row["username"], row["first_name"], row["joined_at"], row["is_excluded"]])
    file = BufferedInputFile(buffer.getvalue().encode("utf-8-sig"), filename=f"draw_{draw_id}_participants.csv")
    await bot.send_document(callback.from_user.id, file, caption=f"قائمة المشاركين في السحب #{draw_id}")
    await callback.answer("تم إرسال الملف إلى الخاص.")


@router.callback_query(F.data.startswith("admin:drawedit:"))
async def edit_draw_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "draws"):
        await callback.answer("غير مصرح.", show_alert=True); return
    draw_id = int(callback.data.rsplit(":", 1)[1])
    await state.set_state(AdminFlow.edit_draw)
    await state.update_data(edit_draw_id=draw_id)
    await safe_edit(callback.message, f"أرسل النص الجديد للسحب #{draw_id}.", keyboard([button("إلغاء", f"admin:draw:{draw_id}", RED)]))
    await callback.answer()


@router.message(AdminFlow.edit_draw)
async def edit_draw_receive(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "draws") or not message.text:
        await message.answer("أرسل نصاً صالحاً."); return
    data = await state.get_data()
    draw_id = int(data["edit_draw_id"])
    draw = DB.one("SELECT * FROM draws WHERE draw_id=?", (draw_id,))
    if not draw or draw["status"] not in {"open", "ready"}:
        await state.clear(); await message.answer("لا يمكن تعديل هذا السحب حالياً."); return
    if len(message.text) > MAX_DRAW_TEXT:
        await message.answer(f"الحد الأقصى {MAX_DRAW_TEXT} حرفاً."); return
    DB.execute("UPDATE draws SET description=? WHERE draw_id=?", (message.text.strip(), draw_id))
    try:
        await bot.edit_message_text(draw_post_text(draw_id), int(draw["channel_id"]), int(draw["message_id"]), reply_markup=draw_post_keyboard(draw_id, get_draw_link(draw)), parse_mode=ParseMode.HTML)
    except TelegramBadRequest:
        pass
    DB.audit(message.from_user.id, "draw_edited", str(draw_id))
    await state.clear()
    await message.answer(f"تم تعديل نص السحب #{draw_id}.", reply_markup=admin_back(message.from_user.id))


# =========================== إدارة القنوات ===========================
@router.callback_query(F.data == "admin:channeladd")
async def channel_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    await state.set_state(AdminFlow.add_channel)
    await safe_edit(callback.message, "أرسل معرف القناة مثل @channel أو رقمها مثل -1001234567890. يجب أن يكون البوت مشرفاً فيها.", keyboard([button("إلغاء", "admin:channels", RED)]))
    await callback.answer()


@router.message(AdminFlow.add_channel)
async def channel_add_receive(message: Message, bot: Bot, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "channels"):
        await state.clear(); return
    identifier = (message.text or "").strip()
    if not identifier:
        await message.answer("أرسل معرف القناة."); return
    try:
        chat = await bot.get_chat(identifier)
        if chat.type != ChatType.CHANNEL:
            await message.answer("المعرف الذي أرسلته ليس قناة تيليجرام."); return
        me = await bot.get_me()
        member = await bot.get_chat_member(chat.id, me.id)
        if member.status not in {"administrator", "creator"}:
            await message.answer("يجب إضافة البوت مشرفاً في القناة أولاً."); return
        invite = chat.invite_link
        if not invite and not chat.username:
            try:
                link_obj = await bot.create_chat_invite_link(chat.id, name="روليت مؤمل"); invite = link_obj.invite_link
            except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError):
                invite = None
        DB.execute(
            """INSERT INTO channels(channel_id,title,username,invite_link,publish_enabled,required_enabled,added_at)
               VALUES(?,?,?,?,1,0,?) ON CONFLICT(channel_id) DO UPDATE SET title=excluded.title,username=excluded.username,invite_link=COALESCE(excluded.invite_link,channels.invite_link)""",
            (chat.id, chat.title or "قناة", chat.username, invite, now()),
        )
        DB.audit(message.from_user.id, "channel_added", str(chat.id))
        await state.clear()
        await message.answer(f"تمت إضافة القناة: {html.escape(chat.title or '')}\nالمعرف: <code>{chat.id}</code>\nيمكنك الآن تفعيل النشر أو الاشتراك الإجباري من إدارة القنوات.", reply_markup=admin_back(message.from_user.id))
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError) as exc:
        await message.answer(f"تعذر الوصول إلى القناة. تحقق من المعرف ومن إضافة البوت مشرفاً.\nالتفاصيل: {html.escape(str(exc)[:300])}")


@router.callback_query(F.data.startswith("admin:channel:"))
async def channel_detail(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    cid = int(callback.data.rsplit(":", 1)[1])
    ch = DB.one("SELECT * FROM channels WHERE channel_id=?", (cid,))
    if not ch:
        await callback.answer("القناة غير موجودة.", show_alert=True); return
    await safe_edit(callback.message, f"إدارة القناة\n\n{html.escape(ch['title'])}\nالمعرف: <code>{cid}</code>\nالنشر: {'مفعل' if ch['publish_enabled'] else 'متوقف'}\nالاشتراك الإجباري: {'مفعل' if ch['required_enabled'] else 'متوقف'}", keyboard(
        [button("إيقاف النشر" if ch["publish_enabled"] else "تفعيل النشر", f"admin:chpublish:{cid}", RED if ch["publish_enabled"] else GREEN)],
        [button("إلغاء الاشتراك الإجباري" if ch["required_enabled"] else "تفعيل الاشتراك الإجباري", f"admin:chrequired:{cid}", RED if ch["required_enabled"] else GREEN)],
        [button("حذف القناة", f"admin:chdeleteconfirm:{cid}", RED)],
        [button("العودة", "admin:channels")],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:chpublish:"))
async def channel_toggle_publish(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    cid = int(callback.data.rsplit(":", 1)[1])
    DB.execute("UPDATE channels SET publish_enabled=1-publish_enabled WHERE channel_id=?", (cid,))
    await callback.answer("تم تحديث إعداد النشر.")
    if callback.message:
        await channel_detail_proxy(callback, cid)


@router.callback_query(F.data.startswith("admin:chrequired:"))
async def channel_toggle_required(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    cid = int(callback.data.rsplit(":", 1)[1])
    channel = DB.one("SELECT * FROM channels WHERE channel_id=?", (cid,))
    if channel and not channel["required_enabled"] and not channel["username"] and not channel["invite_link"]:
        await callback.answer("لا يمكن تفعيل الاشتراك الإجباري قبل توفير رابط دعوة للقناة الخاصة.", show_alert=True)
        return
    DB.execute("UPDATE channels SET required_enabled=1-required_enabled WHERE channel_id=?", (cid,))
    await callback.answer("تم تحديث الاشتراك الإجباري.")
    if callback.message:
        await channel_detail_proxy(callback, cid)


async def channel_detail_proxy(callback: CallbackQuery, cid: int) -> None:
    ch = DB.one("SELECT * FROM channels WHERE channel_id=?", (cid,))
    if not ch or not callback.message:
        return
    await safe_edit(callback.message, f"إدارة القناة\n\n{html.escape(ch['title'])}\nالمعرف: <code>{cid}</code>\nالنشر: {'مفعل' if ch['publish_enabled'] else 'متوقف'}\nالاشتراك الإجباري: {'مفعل' if ch['required_enabled'] else 'متوقف'}", keyboard(
        [button("إيقاف النشر" if ch["publish_enabled"] else "تفعيل النشر", f"admin:chpublish:{cid}", RED if ch["publish_enabled"] else GREEN)],
        [button("إلغاء الاشتراك الإجباري" if ch["required_enabled"] else "تفعيل الاشتراك الإجباري", f"admin:chrequired:{cid}", RED if ch["required_enabled"] else GREEN)],
        [button("حذف القناة", f"admin:chdeleteconfirm:{cid}", RED)],
        [button("العودة", "admin:channels")],
    ))


@router.callback_query(F.data.startswith("admin:chdeleteconfirm:"))
async def channel_delete_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    cid = int(callback.data.rsplit(":", 1)[1])
    await safe_edit(callback.message, f"هل تريد حذف القناة {cid} من قائمة البوت؟ لن تُحذف القناة من تيليجرام.", keyboard(
        [button("تأكيد الحذف", f"admin:chdelete:{cid}", RED)],
        [button("تراجع", f"admin:channel:{cid}")],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:chdelete:"))
async def channel_delete(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "channels"):
        await callback.answer("غير مصرح.", show_alert=True); return
    cid = int(callback.data.rsplit(":", 1)[1])
    referenced = DB.one(
        "SELECT 1 FROM draws WHERE channel_id=? UNION SELECT 1 FROM draw_conditions WHERE channel_id=? LIMIT 1",
        (cid, cid),
    )
    if referenced:
        # نحافظ على مراجع السحوبات السابقة، ونمنع استخدام القناة في السحوبات الجديدة.
        DB.execute("UPDATE channels SET publish_enabled=0,required_enabled=0 WHERE channel_id=?", (cid,))
        outcome = "القناة مرتبطة بسحوبات محفوظة؛ أوقفنا استخدامها للسحوبات الجديدة مع الاحتفاظ بسجلها السابق."
        DB.audit(callback.from_user.id, "channel_deactivated", str(cid))
    else:
        DB.execute("DELETE FROM channels WHERE channel_id=?", (cid,))
        outcome = "تم حذف القناة من إعدادات البوت."
        DB.audit(callback.from_user.id, "channel_deleted", str(cid))
    await callback.answer(outcome, show_alert=True)
    if callback.message:
        await safe_edit(callback.message, "إدارة القنوات", keyboard([button("إضافة قناة", "admin:channeladd", GREEN)], [button("العودة", "admin:home")]))


# =========================== إدارة المشرفين والصلاحيات ===========================
@router.callback_query(F.data == "admin:moderatoradd")
async def moderator_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    await state.set_state(AdminFlow.add_moderator)
    await safe_edit(callback.message, "أرسل رقم معرف حساب تيليجرام للمشرف الجديد. يجب أن يكون قد بدأ البوت مرة واحدة حتى يتمكن البوت من مراسلته.", keyboard([button("إلغاء", "admin:moderators", RED)]))
    await callback.answer()


@router.message(AdminFlow.add_moderator)
async def moderator_add_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "moderators"):
        await state.clear(); return
    try:
        uid = int((message.text or "").strip())
    except ValueError:
        await message.answer("أرسل رقماً صحيحاً."); return
    user = get_user(uid)
    if not user:
        await message.answer("هذا المستخدم غير مسجل في البوت بعد. اطلب منه بدء البوت ثم أعد المحاولة."); return
    if uid == OWNER_ID:
        await message.answer("هذا الحساب هو المالك الأساسي ولا يمكن إضافته كمشرف."); return
    DB.execute("INSERT OR IGNORE INTO moderators(user_id,username,first_name,added_at) VALUES(?,?,?,?)", (uid, user["username"], user["first_name"], now()))
    await state.clear()
    DB.audit(message.from_user.id, "moderator_added", str(uid))
    await message.answer(f"تمت إضافة المشرف {uid}. يمكنك الآن تحديد صلاحياته.", reply_markup=keyboard([button("تحديد الصلاحيات", f"admin:moderator:{uid}", GREEN)], [button("العودة", "admin:moderators")]))


@router.callback_query(F.data.startswith("admin:moderator:"))
async def moderator_permissions(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    mod = DB.one("SELECT * FROM moderators WHERE user_id=?", (uid,))
    if not mod:
        await callback.answer("المشرف غير موجود.", show_alert=True); return
    selected = {r["permission"] for r in DB.all("SELECT permission FROM moderator_permissions WHERE user_id=?", (uid,))}
    rows = []
    for key, label in PERMISSIONS.items():
        prefix = "مفعل: " if key in selected else "معطل: "
        rows.append([button(prefix + label, f"admin:perm:{uid}:{key}", GREEN if key in selected else BLUE)])
    rows.append([button("حفظ الصلاحيات", f"admin:permsave:{uid}", GREEN)])
    rows.append([button("حذف المشرف", f"admin:moddeleteconfirm:{uid}", RED)])
    rows.append([button("العودة", "admin:moderators")])
    await safe_edit(callback.message, f"صلاحيات المشرف <code>{uid}</code>\nاضغط على كل صلاحية لتفعيلها أو تعطيلها. لا تُمنح أي صلاحية تلقائياً.", InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:perm:"))
async def moderator_toggle_permission(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    _, _, uid_s, key = callback.data.split(":")
    uid = int(uid_s)
    if key not in PERMISSIONS:
        await callback.answer("صلاحية غير صحيحة.", show_alert=True); return
    exists = DB.one("SELECT 1 FROM moderator_permissions WHERE user_id=? AND permission=?", (uid, key))
    if exists:
        DB.execute("DELETE FROM moderator_permissions WHERE user_id=? AND permission=?", (uid, key))
    else:
        DB.execute("INSERT OR IGNORE INTO moderator_permissions(user_id,permission) VALUES(?,?)", (uid, key))
    await callback.answer("تم تحديث الصلاحية.")
    if callback.message:
        await moderator_permissions_proxy(callback, uid)


async def moderator_permissions_proxy(callback: CallbackQuery, uid: int) -> None:
    selected = {r["permission"] for r in DB.all("SELECT permission FROM moderator_permissions WHERE user_id=?", (uid,))}
    rows = []
    for key, label in PERMISSIONS.items():
        prefix = "مفعل: " if key in selected else "معطل: "
        rows.append([button(prefix + label, f"admin:perm:{uid}:{key}", GREEN if key in selected else BLUE)])
    rows.extend([[button("حفظ الصلاحيات", f"admin:permsave:{uid}", GREEN)], [button("حذف المشرف", f"admin:moddeleteconfirm:{uid}", RED)], [button("العودة", "admin:moderators")]])
    if callback.message:
        await safe_edit(callback.message, f"صلاحيات المشرف <code>{uid}</code>\nاضغط على كل صلاحية لتفعيلها أو تعطيلها.", InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("admin:permsave:"))
async def moderator_save_permissions(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    DB.audit(callback.from_user.id, "moderator_permissions_updated", str(uid))
    await callback.answer("تم حفظ الصلاحيات.", show_alert=True)


@router.callback_query(F.data.startswith("admin:moddeleteconfirm:"))
async def moderator_delete_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    await safe_edit(callback.message, f"هل تريد حذف المشرف {uid} وإلغاء جميع صلاحياته؟", keyboard(
        [button("تأكيد الحذف", f"admin:moddelete:{uid}", RED)],
        [button("تراجع", f"admin:moderator:{uid}")],
    ))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:moddelete:"))
async def moderator_delete(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "moderators"):
        await callback.answer("غير مصرح.", show_alert=True); return
    uid = int(callback.data.rsplit(":", 1)[1])
    DB.execute("DELETE FROM moderators WHERE user_id=?", (uid,))
    DB.audit(callback.from_user.id, "moderator_deleted", str(uid))
    await callback.answer("تم حذف المشرف وصلاحياته.", show_alert=True)
    if callback.message:
        await safe_edit(callback.message, "إدارة المشرفين", keyboard([button("إضافة مشرف", "admin:moderatoradd", GREEN)], [button("العودة", "admin:home")]))


# =========================== الإذاعة والإعدادات والصيانة ===========================
@router.message(AdminFlow.broadcast)
async def broadcast_receive(message: Message, bot: Bot, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "broadcast"):
        await state.clear(); return
    if not message.text:
        await message.answer("أرسل نصاً فقط للإذاعة."); return
    users = DB.all("SELECT user_id FROM users WHERE is_blocked=0")
    sent = failed = 0
    status = await message.answer(f"بدأ إرسال الإذاعة إلى {len(users)} مستخدم.")
    for row in users:
        try:
            await bot.send_message(int(row["user_id"]), message.text, parse_mode=None, disable_web_page_preview=True)
            sent += 1
        except (TelegramForbiddenError, TelegramBadRequest):
            failed += 1
        await asyncio.sleep(0.035)
    DB.audit(message.from_user.id, "broadcast", f"sent={sent}; failed={failed}")
    await state.clear()
    await status.edit_text(f"انتهت الإذاعة.\nتم الإرسال: {sent}\nتعذر الإرسال: {failed}", reply_markup=admin_back(message.from_user.id))


@router.callback_query(F.data.startswith("admin:set:"))
async def setting_edit_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "settings"):
        await callback.answer("غير مصرح.", show_alert=True); return
    key = callback.data.rsplit(":", 1)[1]
    mapping = {"welcome": "رسالة الترحيب", "policy": "سياسة الاستخدام", "winner": "رسالة الفوز"}
    if key not in mapping:
        await callback.answer("إعداد غير معروف.", show_alert=True); return
    await state.set_state(AdminFlow.edit_setting)
    await state.update_data(setting_key=key)
    await safe_edit(callback.message, f"أرسل النص الجديد لـ {mapping[key]}.", keyboard([button("إلغاء", "admin:settings", RED)]))
    await callback.answer()


@router.message(AdminFlow.edit_setting)
async def setting_edit_receive(message: Message, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "settings") or not message.text:
        await message.answer("أرسل نصاً صالحاً."); return
    data = await state.get_data()
    key = data["setting_key"]
    DB.set_setting({"welcome": "welcome", "policy": "policy", "winner": "winner_message"}[key], message.text[:4000])
    DB.audit(message.from_user.id, "setting_updated", key)
    await state.clear()
    await message.answer("تم حفظ النص الجديد.", reply_markup=keyboard([button("العودة إلى الإعدادات", "admin:settings")], [button("لوحة الإدارة", "admin:home")]))


@router.callback_query(F.data == "admin:maintenance:toggle")
async def toggle_maintenance(callback: CallbackQuery) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "settings"):
        await callback.answer("غير مصرح.", show_alert=True); return
    value = "0" if DB.setting("maintenance", "0") == "1" else "1"
    DB.set_setting("maintenance", value)
    DB.audit(callback.from_user.id, "maintenance_changed", value)
    await callback.answer("تم تحديث وضع الصيانة.", show_alert=True)
    if callback.message:
        await safe_edit(callback.message, f"وضع الصيانة حالياً: {'مفعل' if value == '1' else 'متوقف'}", keyboard([button("العودة", "admin:home")]))


# =========================== النسخ الاحتياطي والاستعادة ===========================
@router.callback_query(F.data == "admin:backup:create")
async def backup_create(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not has_permission(callback.from_user.id, "backup"):
        await callback.answer("غير مصرح.", show_alert=True); return
    assert DB.conn
    with tempfile.NamedTemporaryFile(prefix="roulette_backup_", suffix=".sqlite3", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    dest = sqlite3.connect(tmp_path)
    DB.conn.backup(dest)
    dest.close()
    content = tmp_path.read_bytes()
    tmp_path.unlink(missing_ok=True)
    await bot.send_document(callback.from_user.id, BufferedInputFile(content, filename="roulette_moammal_backup.sqlite3"), caption="نسخة احتياطية من قاعدة بيانات روليت مؤمل.")
    DB.audit(callback.from_user.id, "backup_created")
    await callback.answer("تم إرسال النسخة الاحتياطية إلى الخاص.")


@router.callback_query(F.data == "admin:backup:restore")
async def backup_restore_start(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message or not has_permission(callback.from_user.id, "backup"):
        await callback.answer("غير مصرح.", show_alert=True); return
    await state.set_state(AdminFlow.restore_backup)
    await safe_edit(callback.message, "أرسل ملف SQLite الاحتياطي. سيتم التحقق من سلامة الملف قبل استبدال قاعدة البيانات الحالية. يفضّل إنشاء نسخة احتياطية أولاً.", keyboard([button("إلغاء", "admin:backup", RED)]))
    await callback.answer()


@router.message(AdminFlow.restore_backup, F.document)
async def backup_restore_receive(message: Message, bot: Bot, state: FSMContext) -> None:
    if not message.from_user or not has_permission(message.from_user.id, "backup") or not message.document:
        await state.clear(); return
    file = await bot.get_file(message.document.file_id)
    with tempfile.NamedTemporaryFile(prefix="roulette_restore_", suffix=".sqlite3", delete=False) as tmp:
        path = Path(tmp.name)
    await bot.download_file(file.file_path, destination=path)
    valid = False
    try:
        test = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        result = test.execute("PRAGMA quick_check").fetchone()[0]
        tables = {r[0] for r in test.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        test.close()
        valid = result == "ok" and {"users", "draws", "participants", "channels"}.issubset(tables)
    except sqlite3.DatabaseError:
        valid = False
    if not valid:
        path.unlink(missing_ok=True)
        await message.answer("الملف غير صالح أو ليس نسخة متوافقة من قاعدة بيانات روليت مؤمل.")
        await state.clear()
        return
    assert DB.conn
    DB.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    DB.conn.close()
    Path(str(DB_PATH) + "-wal").unlink(missing_ok=True)
    Path(str(DB_PATH) + "-shm").unlink(missing_ok=True)
    os.replace(path, DB_PATH)
    DB.open()
    DB.audit(message.from_user.id, "backup_restored")
    await state.clear()
    await message.answer("تمت استعادة قاعدة البيانات بنجاح.", reply_markup=admin_back(message.from_user.id))


@router.message(AdminFlow.restore_backup)
async def backup_restore_wrong_file(message: Message) -> None:
    await message.answer("أرسل ملف قاعدة بيانات بصيغة SQLite.")


# =========================== تسجيل المجموعات وسجلات العمليات ===========================
@router.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def group_seen(message: Message) -> None:
    if message.from_user and message.from_user.is_bot:
        return
    DB.execute(
        "INSERT INTO groups(group_id,title,created_at) VALUES(?,?,?) ON CONFLICT(group_id) DO UPDATE SET title=excluded.title",
        (message.chat.id, message.chat.title or "مجموعة", now()),
    )


# =========================== حماية بسيطة للأخطاء غير المتوقعة ===========================
@router.errors()
async def global_error_handler(event: Any) -> bool:
    exc = event.exception
    log.error("Unhandled update error: %s", exc, exc_info=(type(exc), exc, exc.__traceback__))
    return True


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. Add BOT_TOKEN in FadeHost Environment Variables."
        )
    if OWNER_ID <= 0:
        raise RuntimeError(
            "OWNER_ID is missing or invalid. Add your numeric Telegram user ID in FadeHost Environment Variables."
        )

    log.info("Starting Royal Moammal bot...")
    log.info("Python version: %s", __import__("sys").version.split()[0])
    log.info("Database path: %s", DB_PATH)

    DB.open()
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    try:
        # Validate token and Telegram API connectivity before announcing readiness.
        me = await bot.get_me()
        log.info("Telegram connection successful. Bot username: @%s", me.username)

        # Long polling requires no external web server or webhook configuration.
        await bot.delete_webhook(drop_pending_updates=False)
        log.info("Polling started. Process is now waiting for Telegram updates.")

        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            close_bot_session=False,
        )
    finally:
        log.info("Shutting down bot...")
        if DB.conn:
            DB.conn.close()
            DB.conn = None
        await bot.session.close()
        log.info("Bot shutdown completed.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Bot stopped by hosting platform/operator.")
    except Exception:
        log.exception("FATAL STARTUP/RUNTIME ERROR")
        raise
