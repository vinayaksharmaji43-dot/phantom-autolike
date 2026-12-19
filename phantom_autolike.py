"""PHANTOM AUTOLIKE Telegram bot.
Admin-managed FF UID routing, premium emoji message templates, channel publishing,
support tickets, subscriptions, broadcasts, history and database backup.
"""
import os, re, sqlite3, logging, datetime, uuid, asyncio, unicodedata, html, io, zipfile, json
from functools import wraps
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, quote_plus
from dotenv import load_dotenv
from telegram import Update, User, InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, InputFile, BotCommand
try:
    from telegram import CopyTextButton
except ImportError:
    CopyTextButton = None
try:
    import qrcode
except ImportError:
    qrcode = None
from telegram.constants import ParseMode, KeyboardButtonStyle
from telegram.error import BadRequest, NetworkError, TelegramError
from telegram.ext import (Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters)

load_dotenv()
BOT_TOKEN = os.getenv('BOT_TOKEN', '').strip()
raw_admin_id = os.getenv('ADMIN_ID', '0').strip().strip('"').strip("'")
try:
    ADMIN_ID = int(raw_admin_id) if raw_admin_id else 0
except ValueError:
    ADMIN_ID = 0

raw_admin_ids = os.getenv('ADMIN_IDS', '').split(',')
CONFIG_ADMIN_IDS = set()
for value in raw_admin_ids:
    clean = value.strip().strip('"').strip("'")
    if clean.isdigit():
        CONFIG_ADMIN_IDS.add(int(clean))

DB_ADMIN_IDS = set()


def resolve_database_path():
    candidates = [
        os.getenv('RAILWAY_VOLUME_MOUNT_PATH', '').strip(),
        os.getenv('PERSISTENT_DATA_DIR', '').strip(),
        os.getenv('DATA_DIR', '').strip(),
        '/data',
        '/mnt/data',
    ]
    persistent_dir = None
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            persistent_dir = candidate
            break

    db_env = os.getenv('DB_NAME', '').strip()
    if db_env:
        if os.path.isabs(db_env):
            target_path = db_env
        elif persistent_dir:
            target_path = os.path.join(persistent_dir, os.path.basename(db_env))
        else:
            target_path = db_env
    elif persistent_dir:
        target_path = os.path.join(persistent_dir, 'phantom_bot.db')
    else:
        target_path = 'phantom_bot.db'

    try:
        parent = os.path.dirname(os.path.abspath(target_path))
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
    except Exception:
        pass

    return target_path


DB_NAME = resolve_database_path()
MAX_SQLITE_INT = 9223372036854775807
DEFAULT_DURATION_PACKAGES = ((7, 5000), (15, 9000), (30, 15000), (60, 28000), (90, 40000))
DEFAULT_SHOP_PACKAGES = (
    (1000, 5000), (2000, 9000), (3000, 14000),
    (4000, 19000), (5000, 24000), (10000, 49000),
)
DEFAULT_REGISTRATION_TEMPLATE = (
    '✅ PHANTOM AUTOLIKE ACTIVATED\n\n'
    '👤 Player: {player_name}\n'
    '🆔 FF UID: {ff_uid}\n'
    '🌐 Region: {region}\n'
    '🎚️ FF Level: {ff_level}\n'
    '❤️ Target Likes: {target_likes}\n\n'
    'Your AutoLike registration is complete.'
)
LEGACY_LIKE_UPDATE_TEMPLATE = (
    '👑 PHANTOM AUTOLIKE SUCCESS\n\n'
    '👤 Player: {player_name}\n'
    '🆔 UID: {ff_uid}\n'
    '🌐 Region: {region}\n'
    '🎚️ FF Level: {ff_level}\n\n'
    '❤️ Before Likes: {before_likes}\n'
    '❤️ After Likes: {after_likes}\n'
    '💎 Likes Given: +{likes_given}\n\n'
    '🎯 Target Likes: {target_likes}\n'
    '📊 Progress: {progress}%\n'
    '⏳ Remaining: {remaining} likes'
)
DEFAULT_LIKE_UPDATE_TEMPLATE = (
    '👑 𝐏𝐇𝐀𝐍𝐓𝐎𝐌 𝐀𝐔𝐓𝐎𝐋𝐈𝐊𝐄 𝐒𝐔𝐂𝐂𝐄𝐒𝐒\n'
    '━━━━━━━━━━━━━━━━━━━━\n\n'
    '👤 Player: {player_name}\n'
    '🆔 UID: {ff_uid}\n'
    '🌐 Region: {region}\n'
    '🎖️ FF Level: {ff_level}\n\n'
    '💎 𝐋𝐈𝐊𝐄 𝐃𝐄𝐋𝐈𝐕𝐄𝐑𝐘\n'
    '❤️ Before: {before_likes}\n'
    '💖 After: {after_likes}\n'
    '⚡ Delivered Now: +{likes_given}\n\n'
    '🎯 𝐓𝐀𝐑𝐆𝐄𝐓 𝐓𝐑𝐀𝐂𝐊𝐈𝐍𝐆\n'
    '👑 Total Delivered: +{total_likes_given}\n'
    '🏆 Target: {target_likes}\n'
    '📊 Progress: {progress}%\n'
    '⏳ Remaining: {remaining} Likes\n\n'
    '━━━━━━━━━━━━━━━━━━━━\n'
    '✨ Thank you for choosing PHANTOM!'
)
DEFAULT_CHANNEL_ID = os.getenv('CHANNEL_ID', '').strip()
DEFAULT_CHANNEL_LINK = os.getenv('CHANNEL_LINK', '').strip()
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logging.getLogger('httpx').setLevel(logging.WARNING)
log = logging.getLogger('phantom')


@contextmanager
def db():
    c = sqlite3.connect(DB_NAME)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init_db():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, joined_at TEXT, is_blocked INTEGER DEFAULT 0, last_active TEXT);
        CREATE TABLE IF NOT EXISTS subscribers(user_id INTEGER PRIMARY KEY, subscribed_at TEXT);
        CREATE TABLE IF NOT EXISTS tickets(ticket_id TEXT PRIMARY KEY, user_id INTEGER, status TEXT DEFAULT 'open', created_at TEXT, subject TEXT);
        CREATE TABLE IF NOT EXISTS ticket_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, sender_id INTEGER, sender_type TEXT, message TEXT, media_type TEXT, media_id TEXT, sent_at TEXT);
        CREATE TABLE IF NOT EXISTS broadcast_history(id INTEGER PRIMARY KEY AUTOINCREMENT, broadcast_type TEXT, content TEXT, success_count INTEGER, failed_count INTEGER, sent_at TEXT);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS admin_users(user_id INTEGER PRIMARY KEY, added_by INTEGER NOT NULL, added_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS scheduled_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, target TEXT NOT NULL, content TEXT NOT NULL, send_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_by INTEGER NOT NULL, created_at TEXT NOT NULL, sent_at TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS ff_accounts(ff_uid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, player_name TEXT, created_at TEXT, region TEXT, ff_level INTEGER);
        CREATE TABLE IF NOT EXISTS emoji_packs(id INTEGER PRIMARY KEY AUTOINCREMENT, pack_link TEXT UNIQUE, pack_name TEXT, emoji_map TEXT, added_at TEXT);
        CREATE TABLE IF NOT EXISTS saved_emojis(custom_emoji_id TEXT PRIMARY KEY, emoji_char TEXT NOT NULL, added_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS message_templates(id INTEGER PRIMARY KEY CHECK(id=1), content TEXT, entities TEXT, media_type TEXT, media_id TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS autolike_orders(id INTEGER PRIMARY KEY AUTOINCREMENT, ff_uid TEXT, user_id INTEGER, player_name TEXT, target_likes INTEGER, manual_likes INTEGER NOT NULL DEFAULT 0, status TEXT DEFAULT 'pending', created_at TEXT, payment_status TEXT NOT NULL DEFAULT 'not_required', region TEXT, ff_level INTEGER);
        CREATE TABLE IF NOT EXISTS order_events(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, event_type TEXT NOT NULL, details TEXT NOT NULL, created_by INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS like_update_reports(report_id TEXT PRIMARY KEY, order_id INTEGER NOT NULL, ff_uid TEXT NOT NULL, admin_id INTEGER NOT NULL, user_id INTEGER NOT NULL, report_text TEXT NOT NULL, customer_sent INTEGER NOT NULL DEFAULT 0, group_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS processed_like_updates(update_id TEXT PRIMARY KEY, source_chat_id INTEGER, source_message_id INTEGER, order_id INTEGER NOT NULL, report_id TEXT NOT NULL UNIQUE, processed_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS like_update_deliveries(id INTEGER PRIMARY KEY AUTOINCREMENT, report_id TEXT NOT NULL, destination TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, started_at TEXT, delivered_at TEXT, telegram_message_id INTEGER, UNIQUE(report_id,destination));
        CREATE TABLE IF NOT EXISTS command_settings(command TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), updated_by INTEGER, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS like_prices(likes INTEGER PRIMARY KEY, price_minor INTEGER NOT NULL, updated_by INTEGER NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS customer_order_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, ff_uid TEXT NOT NULL, target_likes INTEGER NOT NULL, price_minor INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, order_id INTEGER);
        CREATE TABLE IF NOT EXISTS duration_package_prices(days INTEGER PRIMARY KEY, price_minor INTEGER NOT NULL, updated_by INTEGER NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS duration_order_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, ff_uid TEXT NOT NULL, duration_days INTEGER NOT NULL, likes_per_day INTEGER NOT NULL, target_likes INTEGER NOT NULL, price_minor INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, order_id INTEGER, payment_status TEXT NOT NULL DEFAULT 'not_started', payment_upi_id TEXT, payment_qr_file_id TEXT, payment_proof_file_id TEXT, payment_submitted_at TEXT, payment_reviewed_at TEXT, payment_reviewed_by INTEGER);
        CREATE TABLE IF NOT EXISTS shop_prices(likes INTEGER PRIMARY KEY CHECK(likes > 0), price_minor INTEGER NOT NULL CHECK(price_minor > 0), active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), updated_by INTEGER NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS shop_orders(order_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, username TEXT, full_name TEXT NOT NULL, ff_uid TEXT NOT NULL, likes INTEGER NOT NULL, price_minor INTEGER NOT NULL, status TEXT NOT NULL, payment_status TEXT NOT NULL, screenshot_file_id TEXT, upi_id TEXT NOT NULL, qr_file_id TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, reviewed_by INTEGER, reviewed_at TEXT, review_note TEXT);
        CREATE TABLE IF NOT EXISTS order_channel_notifications(order_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, message_id INTEGER NOT NULL, sent_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS force_join_chats(chat_id TEXT PRIMARY KEY, chat_type TEXT NOT NULL CHECK(chat_type IN ('channel','group')), title TEXT, invite_link TEXT NOT NULL, added_by INTEGER, added_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_shop_orders_status_created ON shop_orders(status,created_at);
        CREATE INDEX IF NOT EXISTS idx_shop_orders_user_created ON shop_orders(user_id,created_at);
        ''')
        order_columns = {row['name'] for row in c.execute('PRAGMA table_info(autolike_orders)')}
        for column, definition in (
                ('manual_likes', 'INTEGER NOT NULL DEFAULT 0'),
                ('duration_days', 'INTEGER'),
                ('price_minor', 'INTEGER'),
                ('payment_status', "TEXT NOT NULL DEFAULT 'not_required'")):
            if column not in order_columns:
                c.execute(f'ALTER TABLE autolike_orders ADD COLUMN {column} {definition}')
        for column, definition in (
                ('region', 'TEXT'),
                ('ff_level', 'INTEGER')):
            if column not in order_columns:
                c.execute(f'ALTER TABLE autolike_orders ADD COLUMN {column} {definition}')
        account_columns = {
            row['name'] for row in c.execute('PRAGMA table_info(ff_accounts)')
        }
        for column, definition in (
                ('region', 'TEXT'),
                ('ff_level', 'INTEGER')):
            if column not in account_columns:
                c.execute(f'ALTER TABLE ff_accounts ADD COLUMN {column} {definition}')
        report_columns = {
            row['name'] for row in c.execute('PRAGMA table_info(like_update_reports)')
        }
        for column, definition in (
                ('previous_delivered', 'INTEGER NOT NULL DEFAULT 0'),
                ('total_delivered', 'INTEGER NOT NULL DEFAULT 0'),
                ('remaining', 'INTEGER NOT NULL DEFAULT 0'),
                ('progress_percent', 'REAL NOT NULL DEFAULT 0'),
                ('target_completed', 'INTEGER NOT NULL DEFAULT 0')):
            if column not in report_columns:
                c.execute(
                    f'ALTER TABLE like_update_reports ADD COLUMN {column} {definition}')
        request_columns = {
            row['name'] for row in c.execute('PRAGMA table_info(duration_order_requests)')
        }
        for column, definition in (
                ('payment_status', "TEXT NOT NULL DEFAULT 'not_started'"),
                ('payment_upi_id', 'TEXT'),
                ('payment_qr_file_id', 'TEXT'),
                ('payment_proof_file_id', 'TEXT'),
                ('payment_submitted_at', 'TEXT'),
                ('payment_reviewed_at', 'TEXT'),
                ('payment_reviewed_by', 'INTEGER')):
            if column not in request_columns:
                c.execute(
                    f'ALTER TABLE duration_order_requests ADD COLUMN {column} {definition}')
        for column, definition in (
                ('player_name', 'TEXT'),
                ('ff_level', 'INTEGER')):
            if column not in request_columns:
                c.execute(
                    f'ALTER TABLE duration_order_requests ADD COLUMN {column} {definition}')
        shop_order_columns = {
            row['name'] for row in c.execute('PRAGMA table_info(shop_orders)')
        }
        for column, definition in (
                ('player_name', 'TEXT'),
                ('ff_level', 'INTEGER')):
            if column not in shop_order_columns:
                c.execute(f'ALTER TABLE shop_orders ADD COLUMN {column} {definition}')
        if not c.execute(
                "SELECT 1 FROM settings WHERE key='duration_packages_seeded'").fetchone():
            for days, price_minor in DEFAULT_DURATION_PACKAGES:
                c.execute(
                    'INSERT OR IGNORE INTO duration_package_prices(days,price_minor,updated_by,updated_at) VALUES(?,?,?,?)',
                    (days,price_minor,ADMIN_ID,now()))
            c.execute(
                "INSERT INTO settings(key,value) VALUES('duration_packages_seeded','1')")
        if not c.execute(
                "SELECT 1 FROM settings WHERE key='shop_packages_seeded'").fetchone():
            for likes, price_minor in DEFAULT_SHOP_PACKAGES:
                c.execute(
                    'INSERT OR IGNORE INTO shop_prices(likes,price_minor,active,updated_by,updated_at) '
                    'VALUES(?,?,1,?,?)',
                    (likes,price_minor,ADMIN_ID,now()))
            c.execute(
                "INSERT INTO settings(key,value) VALUES('shop_packages_seeded','1')")
        for key, value in (
                ('registration_template_original', DEFAULT_REGISTRATION_TEMPLATE),
                ('registration_template_active', DEFAULT_REGISTRATION_TEMPLATE),
                ('like_update_template_original', DEFAULT_LIKE_UPDATE_TEMPLATE),
                ('like_update_template_active', DEFAULT_LIKE_UPDATE_TEMPLATE)):
            c.execute(
                'INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)',
                (key,value))
        for key in ('like_update_template_original', 'like_update_template_active'):
            c.execute(
                'UPDATE settings SET value=? WHERE key=? AND value=?',
                (DEFAULT_LIKE_UPDATE_TEMPLATE, key, LEGACY_LIKE_UPDATE_TEMPLATE))
        c.execute(
            "INSERT OR IGNORE INTO settings(key,value) VALUES('admin_auto_delete','0')")
        c.execute(
            'INSERT OR IGNORE INTO command_settings(command,enabled,updated_by,updated_at) '
            "VALUES('automatic_uid_update',1,?,?)",
            (ADMIN_ID,now()))
        c.execute(
            "UPDATE like_update_deliveries SET status='unknown',"
            "last_error='Bot restarted while delivery was in progress' "
            "WHERE status='sending'")
        for destination, flag in (('customer','customer_sent'),('channel','group_sent')):
            c.execute(
                'INSERT OR IGNORE INTO like_update_deliveries('
                'report_id,destination,status,attempts,delivered_at) '
                f'SELECT report_id,?,\'sent\',1,created_at FROM like_update_reports WHERE {flag}=1',
                (destination,))
        if DEFAULT_CHANNEL_ID: c.execute("INSERT OR IGNORE INTO settings VALUES('channel_id', ?)", (DEFAULT_CHANNEL_ID,))
        if DEFAULT_CHANNEL_LINK: c.execute("INSERT OR IGNORE INTO settings VALUES('channel_link', ?)", (DEFAULT_CHANNEL_LINK,))
        # Always sync all configured admins from .env / environment into admin_users table
        all_config_admins = set(CONFIG_ADMIN_IDS)
        if ADMIN_ID:
            all_config_admins.add(ADMIN_ID)
        for user_id in all_config_admins:
            c.execute(
                'INSERT OR IGNORE INTO admin_users(user_id,added_by,added_at) VALUES(?,?,?)',
                (user_id, ADMIN_ID or user_id, now()))
        # Restore any persisted settings from backup file
        backup_settings = load_settings_from_backup()
        for b_key, b_val in backup_settings.items():
            if b_val:
                c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (b_key, str(b_val)))

        for key in ('player_api_url', 'player_api_key', 'player_api_region'):
            c.execute('DELETE FROM settings WHERE key=?', (key,))
        remove_settings_from_backup(
            ('player_api_url', 'player_api_key', 'player_api_region'))

        # Sync critical environment variables into settings table
        env_upi = os.getenv('UPI_ID', '').strip() or os.getenv('DEFAULT_UPI_ID', '').strip()
        if env_upi:
            c.execute("INSERT INTO settings(key,value) VALUES('upi_id',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''", (env_upi,))

        env_qr = os.getenv('PAYMENT_QR_FILE_ID', '').strip() or os.getenv('QR_FILE_ID', '').strip()
        if env_qr:
            c.execute("INSERT INTO settings(key,value) VALUES('payment_qr_file_id',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''", (env_qr,))

        env_notify_chat = os.getenv('ORDER_NOTIFY_CHAT_ID', '').strip()
        if env_notify_chat:
            c.execute("INSERT INTO settings(key,value) VALUES('order_notify_chat_id',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''", (env_notify_chat,))

        env_notify_token = os.getenv('ORDER_NOTIFY_BOT_TOKEN', '').strip()
        if env_notify_token:
            c.execute("INSERT INTO settings(key,value) VALUES('order_notify_bot_token',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''", (env_notify_token,))

        c.execute("UPDATE scheduled_messages SET status='failed', error='Bot restarted before send completed' WHERE status='sending'")
        DB_ADMIN_IDS.clear()
        DB_ADMIN_IDS.update(row['user_id'] for row in c.execute('SELECT user_id FROM admin_users'))
        DB_ADMIN_IDS.update(all_config_admins)


def get_settings_backup_paths():
    paths = []
    # 1. Project directory
    paths.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'persistent_settings.json'))
    # 2. Database directory
    try:
        db_dir = os.path.dirname(os.path.abspath(DB_NAME))
        if db_dir and os.path.isdir(db_dir):
            p = os.path.join(db_dir, 'persistent_settings.json')
            if p not in paths:
                paths.append(p)
    except Exception:
        pass
    return paths


def save_setting_to_backup(key, value):
    for p in get_settings_backup_paths():
        data = {}
        if os.path.exists(p):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    if content:
                        data = json.loads(content)
            except Exception:
                data = {}
        data[key] = str(value)
        try:
            parent = os.path.dirname(os.path.abspath(p))
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            log.warning("Could not backup setting %s to %s: %s", key, p, e)


def load_settings_from_backup():
    merged = {}
    for p in get_settings_backup_paths():
        if os.path.exists(p):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
                    if content:
                        d = json.loads(content)
                        if isinstance(d, dict):
                            merged.update(d)
            except Exception:
                pass
    return merged


def remove_settings_from_backup(keys):
    keys = set(keys)
    for path in get_settings_backup_paths():
        if not os.path.exists(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8') as backup_file:
                data = json.load(backup_file)
            if not isinstance(data, dict):
                continue
            changed = any(key in data for key in keys)
            if changed:
                for key in keys:
                    data.pop(key, None)
                with open(path, 'w', encoding='utf-8') as backup_file:
                    json.dump(data, backup_file, indent=2)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            log.warning('Could not remove retired settings from %s: %s', path, exc)


def setting(key, default=''):
    try:
        with db() as c:
            r = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
            if r and r['value'] is not None and str(r['value']).strip():
                return str(r['value'])
    except Exception:
        pass

    # 1. Check environment variable (e.g. UPI_ID, PAYMENT_QR_FILE_ID, CHANNEL_ID)
    env_key = key.upper()
    val = os.getenv(env_key) or os.getenv(f"DEFAULT_{env_key}")
    if val is not None and str(val).strip():
        return str(val).strip()

    # 2. Check persistent backup file
    backup = load_settings_from_backup()
    if key in backup and backup[key] is not None and str(backup[key]).strip():
        return str(backup[key]).strip()

    return default


def payment_qr_file_id_from_message(message):
    photos = getattr(message, 'photo', None)
    if photos:
        file_id = getattr(photos[-1], 'file_id', None)
        if isinstance(file_id, str) and file_id.strip():
            return file_id
    document = getattr(message, 'document', None)
    if document and str(getattr(document, 'mime_type', '')).lower().startswith('image/'):
        file_id = getattr(document, 'file_id', None)
        if isinstance(file_id, str) and file_id.strip():
            return file_id
    return None


def set_setting(key, value):
    with db() as c:
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))
    save_setting_to_backup(key, str(value))


async def ensure_automation_order(
        user_id, ff_uid, target_likes, fallback_name, created_by,
        duration_days=None, ff_level=None):
    player_name = (fallback_name or f'User {user_id}').strip()[:64]
    timestamp = now()

    with db() as c:
        c.execute(
            'INSERT INTO ff_accounts(ff_uid,user_id,player_name,created_at,region,ff_level) '
            'VALUES(?,?,?,?,?,?) ON CONFLICT(ff_uid) DO UPDATE SET '
            'user_id=excluded.user_id, player_name=excluded.player_name, '
            'ff_level=COALESCE(excluded.ff_level,ff_accounts.ff_level)',
            (str(ff_uid), int(user_id), player_name, timestamp, None, ff_level))

        existing = c.execute(
            "SELECT id FROM autolike_orders "
            "WHERE ff_uid=? AND status IN ('pending','processing','awaiting_payment','payment_review') "
            "ORDER BY id DESC LIMIT 1",
            (str(ff_uid),)).fetchone()
        if existing:
            c.execute(
                'UPDATE autolike_orders SET user_id=?,player_name=?,target_likes=?,'
                'ff_level=COALESCE(?,ff_level),'
                'payment_status=CASE WHEN payment_status IN (?,?) THEN ? ELSE payment_status END '
                'WHERE id=?',
                (int(user_id), player_name, int(target_likes), ff_level,
                 'unpaid', 'under_review', 'paid', existing['id']))
            order_id = existing['id']
        else:
            cur = c.execute(
                'INSERT INTO autolike_orders('
                'ff_uid,user_id,player_name,target_likes,duration_days,status,created_at,'
                'payment_status,region,ff_level) '
                "VALUES(?,?,?,?,?,'pending',?,'paid',?,?)",
                (str(ff_uid), int(user_id), player_name, int(target_likes),
                 duration_days, timestamp, None, ff_level))
            order_id = cur.lastrowid
        c.execute(
            'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
            'VALUES(?,?,?,?,?)',
            (order_id, 'automation_registered',
             f'Player {player_name}; level {ff_level or "—"}; target {int(target_likes)} likes.',
             int(created_by), timestamp))
    return order_id


def setting_enabled(key, default=False):
    value=setting(key,'1' if default else '0').strip().casefold()
    return value in {'1','true','yes','on'}

def mask_secret(secret):
    if not secret:
        return 'Not configured'
    s = str(secret).strip()
    if len(s) <= 8:
        return '*' * len(s)
    return f"{s[:4]}...{s[-4:]}"


def order_notify_chat_id():
    cid = setting('order_notify_chat_id', '').strip()
    if not cid:
        cid = channel_id().strip()
    return cid


def order_notify_bot_token():
    return setting('order_notify_bot_token', '').strip()


def order_notify_enabled():
    return setting_enabled('order_notify_enabled', default=True)


def get_order_notify_bot(context=None):
    token = order_notify_bot_token()
    if token and token != BOT_TOKEN:
        from telegram import Bot
        return Bot(token=token)
    if context and hasattr(context, 'bot') and context.bot:
        return context.bot
    from telegram import Bot
    return Bot(token=BOT_TOKEN)



def command_enabled(command, default=True):
    with db() as c:
        row=c.execute(
            'SELECT enabled FROM command_settings WHERE command=?',(command,)
        ).fetchone()
    return bool(row['enabled']) if row else default


def set_command_enabled(command, enabled, updated_by):
    with db() as c:
        c.execute(
            'INSERT INTO command_settings(command,enabled,updated_by,updated_at) '
            'VALUES(?,?,?,?) ON CONFLICT(command) DO UPDATE SET '
            'enabled=excluded.enabled,updated_by=excluded.updated_by,'
            'updated_at=excluded.updated_at',
            (command,int(bool(enabled)),updated_by,now()))


def has_admin_workflow(context):
    return any(context.user_data.get(key) for key in (
        'pending_admin_command','awaiting_forward','awaiting_template',
        'awaiting_broadcast_target','awaiting_broadcast_message',
        'awaiting_payment_qr_upload','registration_wizard',
        'registration_wizard_step','awaiting_managed_template',
        'awaiting_like_success_report','reply_ticket',
        'awaiting_order_info_uid','awaiting_order_info_edit',
        'awaiting_order_remove_serial','pending_order_deletion',
        'shop_awaiting_uid','shop_awaiting_player_name',
        'shop_awaiting_player_level','shop_awaiting_confirmation',
        'awaiting_order_player_name','awaiting_order_player_level',
        'shop_awaiting_payment_screenshot_order_id','awaiting_order_uid',
        'awaiting_order_confirmation','awaiting_payment_proof_request_id',
        'awaiting_order_search','awaiting_order_custom_msg','awaiting_order_chat_id','awaiting_order_bot_token'))


def all_admin_ids():
    ids = set(DB_ADMIN_IDS)
    ids.update(CONFIG_ADMIN_IDS)
    if ADMIN_ID:
        ids.add(ADMIN_ID)
    try:
        with db() as c:
            ids.update(row['user_id'] for row in c.execute('SELECT user_id FROM admin_users'))
    except Exception:
        pass
    return ids


def add_admin_user(user_id, added_by):
    with db() as c:
        c.execute('INSERT INTO admin_users(user_id,added_by,added_at) VALUES(?,?,?)', (user_id, added_by, now()))
    DB_ADMIN_IDS.add(user_id)


def is_admin(user_id):
    if not user_id:
        return False
    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return False
    if uid == ADMIN_ID or uid in CONFIG_ADMIN_IDS or uid in DB_ADMIN_IDS:
        return True
    try:
        with db() as c:
            row = c.execute('SELECT 1 FROM admin_users WHERE user_id=?', (uid,)).fetchone()
            if row:
                DB_ADMIN_IDS.add(uid)
                return True
    except Exception:
        pass
    return False


def is_owner(user_id):
    if not user_id:
        return False
    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return False
    return uid == ADMIN_ID or uid in CONFIG_ADMIN_IDS


class AdminContextProxy:
    def __init__(self, context, args):
        self._context = context
        self.args = args

    def __getattr__(self, name):
        return getattr(self._context, name)


class AdminPanelMessageProxy:
    def __init__(self, context, source_message):
        self._context = context
        self._source_message = source_message

    def __getattr__(self, name):
        return getattr(self._source_message, name)

    async def reply_text(self, text, **kwargs):
        if kwargs.get('reply_markup') is None:
            if any(self._context.user_data.get(key) for key in
                   ('pending_admin_command','awaiting_forward','awaiting_template',
                    'awaiting_broadcast_target','awaiting_broadcast_message',
                    'awaiting_payment_qr_upload','registration_wizard',
                    'registration_wizard_step','awaiting_managed_template',
                    'awaiting_like_success_report','awaiting_emoji_pack_forward',
                    'awaiting_order_info_uid','awaiting_order_info_edit')):
                kwargs['reply_markup']=admin_cancel_keyboard()
            else:
                kwargs['reply_markup']=admin_result_keyboard(self._context)
        return await edit_admin_panel(self._context,text,**kwargs)

    async def reply_document(self, document, filename=None, caption=None, **kwargs):
        return await self._context.bot.send_document(
            chat_id=self._context.user_data['admin_panel_chat_id'],
            document=document,
            filename=filename,
            caption=caption,
            **kwargs)


def admin_only(fn):
    @wraps(fn)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not is_admin(update.effective_user.id):
            if update.callback_query: await update.callback_query.answer('Admin only.', show_alert=True)
            elif update.effective_message: await update.effective_message.reply_text('⛔ Admin only.')
            return
        return await fn(update, context)
    return wrapped


def owner_only(fn):
    @wraps(fn)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not is_owner(update.effective_user.id):
            if update.effective_message:
                await update.effective_message.reply_text('⛔ Only the original bot owner can manage administrators.')
            return
        return await fn(update, context)
    return wrapped


def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def upsert_user(user):
    with db() as c:
        c.execute('''INSERT INTO users(user_id,username,full_name,joined_at,last_active) VALUES(?,?,?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,full_name=excluded.full_name,last_active=excluded.last_active''',
        (user.id, user.username, user.full_name, now(), now()))


def registered_user(uid):
    with db() as c: return c.execute('SELECT * FROM ff_accounts WHERE ff_uid=?', (str(uid),)).fetchone()


def channel_id(): return setting('channel_id', DEFAULT_CHANNEL_ID)
def channel_link(): return setting('channel_link', DEFAULT_CHANNEL_LINK)


def list_force_join_chats(chat_type=None):
    with db() as c:
        if chat_type:
            rows = c.execute(
                'SELECT chat_id, chat_type, title, invite_link, added_by, added_at '
                'FROM force_join_chats WHERE chat_type=? ORDER BY added_at ASC, rowid ASC',
                (chat_type,),
            ).fetchall()
        else:
            rows = c.execute(
                'SELECT chat_id, chat_type, title, invite_link, added_by, added_at '
                'FROM force_join_chats ORDER BY added_at ASC, rowid ASC'
            ).fetchall()
    return [dict(r) for r in rows]


def add_force_join_chat(chat_id, chat_type, title, invite_link, added_by):
    with db() as c:
        c.execute(
            '''INSERT INTO force_join_chats(chat_id, chat_type, title, invite_link, added_by, added_at)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET
                chat_type=excluded.chat_type,
                title=excluded.title,
                invite_link=excluded.invite_link,
                added_by=excluded.added_by,
                added_at=excluded.added_at''',
            (str(chat_id), chat_type, title or str(chat_id), invite_link, added_by, now()),
        )


def remove_force_join_chat(chat_type, identifier):
    items = list_force_join_chats(chat_type)
    ident = (identifier or '').strip()
    target = None
    if ident.isdigit():
        idx = int(ident)
        if 1 <= idx <= len(items):
            target = items[idx - 1]
    if target is None:
        norm = ident.lstrip('@').lower()
        for item in items:
            if item['chat_id'] == ident or item['invite_link'].lower() == ident.lower():
                target = item
                break
            if norm and item['invite_link'].rstrip('/').split('/')[-1].lower() == norm:
                target = item
                break
    if target is None:
        return None
    with db() as c:
        c.execute('DELETE FROM force_join_chats WHERE chat_id=? AND chat_type=?', (target['chat_id'], chat_type))
    return target


def get_force_join_targets():
    targets = list_force_join_chats()
    seen = {t['chat_id'] for t in targets}
    cid = str(channel_id()).strip()
    if cid and cid not in seen:
        targets.append({
            'chat_id': cid,
            'chat_type': 'channel',
            'title': '',
            'invite_link': channel_link(),
        })
    return targets


def has_force_join_targets():
    return bool(get_force_join_targets())


def force_join_prompt_text():
    targets = get_force_join_targets()
    if len(targets) == 1 and targets[0]['chat_type'] == 'channel':
        return 'Join our channel to continue.'
    return 'Join all required channels and groups to continue.'


def force_join_retry_text():
    targets = get_force_join_targets()
    if len(targets) == 1 and targets[0]['chat_type'] == 'channel':
        return 'Please join the channel first, then verify again.'
    return 'Please join all required channels and groups first, then verify again.'


async def membership_ok(user_id, context):
    targets = get_force_join_targets()
    if not targets:
        return True
    had_error = False
    for target in targets:
        try:
            m = await context.bot.get_chat_member(target['chat_id'], user_id)
            if m.status not in ('member', 'administrator', 'creator'):
                return False
        except Exception as e:
            log.warning('Membership check failed for %s: %s', target['chat_id'], e)
            had_error = True
    return None if had_error else True


def membership_keyboard(link_or_targets=None):
    rows = []
    if isinstance(link_or_targets, str):
        if link_or_targets:
            rows.append([InlineKeyboardButton(
                '📢 Join Channel', url=link_or_targets, style=KeyboardButtonStyle.SUCCESS)])
    else:
        targets = link_or_targets if link_or_targets is not None else get_force_join_targets()
        single_unnamed_channel = (
            len(targets) == 1
            and targets[0].get('chat_type') == 'channel'
            and not targets[0].get('title')
        )
        for target in targets:
            link = (target.get('invite_link') or '').strip()
            if not link:
                continue
            if single_unnamed_channel:
                label = '📢 Join Channel'
            elif target.get('chat_type') == 'group':
                label = f"👥 Join {target.get('title') or 'Group'}"
            else:
                label = f"📢 Join {target.get('title') or 'Channel'}"
            rows.append([InlineKeyboardButton(
                label, url=link, style=KeyboardButtonStyle.SUCCESS)])
    rows.append([InlineKeyboardButton(
        '🔄 Verify Membership', callback_data='verify_join',
        style=KeyboardButtonStyle.PRIMARY)])
    return InlineKeyboardMarkup(rows)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    for key in (
            'awaiting_order_uid','awaiting_order_confirmation','order_likes',
            'order_days','order_price_minor','order_uid',
            'awaiting_order_player_name','awaiting_order_player_level',
            'awaiting_payment_proof_request_id'):
        context.user_data.pop(key,None)
    clear_shop_checkout(context)
    upsert_user(update.effective_user)
    membership = True
    if not is_admin(update.effective_user.id) and has_force_join_targets():
        membership = await membership_ok(update.effective_user.id, context)
    if membership is not True:
        if membership is None:
            text = ('Welcome to *PHANTOM AUTOLIKE* 🥂\n\n'
                    'Membership could not be checked right now. Please try again shortly.')
        else:
            text = ('Welcome to *PHANTOM AUTOLIKE* 🥂\n\n'
                    + force_join_prompt_text())
        await update.message.reply_text(
            text, reply_markup=membership_keyboard(), parse_mode=ParseMode.MARKDOWN)
        return
    await update.message.reply_text(
        '🔰 PHANTOM AUTOLIKE 🔰\n\n'
        'Welcome to Phantom AutoLike Services.\n\n'
        'Choose an option below:',
        reply_markup=main_keyboard(update.effective_user.id))


def main_keyboard(user_id=None):
    rows = [
        [InlineKeyboardButton(
            '🛒 BUY AUTOLIKE', callback_data='shop:menu',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '📅 DURATION PLANS', callback_data='order:menu',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '👤 MY ACCOUNT', callback_data='account',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '🔔 GET UPDATES', callback_data='subscribe',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '💬 CUSTOMER SUPPORT', callback_data='support',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '📋 MY ORDERS', callback_data='myorders',
            style=KeyboardButtonStyle.PRIMARY)],
    ]
    if user_id is not None and is_admin(user_id):
        rows.append([InlineKeyboardButton(
            '👑 Admin Panel', callback_data='admin:menu',
            style=KeyboardButtonStyle.PRIMARY)])
    return InlineKeyboardMarkup(rows)

async def help_user(update, context):
    msg = ('👤 USER COMMANDS\n/start — Open dashboard\n/buy — Buy AutoLike package\n'
           'Orders require your FF UID, player name, and level.\n'
           '/prices — View duration-based packages\n/subscribe — Subscribe to updates\n'
           '/unsubscribe — Unsubscribe\n/myorders — Check your orders\n'
           '/support — Contact support\n/myid — Show Telegram ID')
    await update.effective_message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

async def subscribe(update, context):
    uid=update.effective_user.id
    with db() as c: c.execute('INSERT OR IGNORE INTO subscribers VALUES(?,?)',(uid,now()))
    await update.effective_message.reply_text('✅ You are subscribed to updates.')

async def unsubscribe(update, context):
    with db() as c: c.execute('DELETE FROM subscribers WHERE user_id=?',(update.effective_user.id,))
    await update.effective_message.reply_text('🔕 You are unsubscribed.')

async def myid(update, context): await update.effective_message.reply_text(f'Your Telegram User ID: `{update.effective_user.id}`', parse_mode=ParseMode.MARKDOWN)

async def admin_panel_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q=update.callback_query
    if not q or not q.message:
        return
    if not is_admin(q.from_user.id):
        await q.answer('Admin only.',show_alert=True)
        return
    context.user_data['admin_panel_chat_id']=q.message.chat_id
    context.user_data['admin_panel_message_id']=q.message.message_id
    context.user_data['admin_panel_user_id']=q.from_user.id
    try:
        await q.answer()
        await handle_admin_panel_callback(q,context)
    except TelegramError as exc:
        log.error('Admin panel button %s failed (%s)',q.data,type(exc).__name__)
        try:
            await edit_admin_panel(
                context,
                '⚠️ This button action could not be completed. Try again or send /admin.',
                reply_markup=admin_result_keyboard(context))
        except TelegramError as report_exc:
            log.error('Could not show admin panel error (%s)',type(report_exc).__name__)


async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q=update.callback_query
    if q.data and q.data.startswith('order_tg:'):
        return await handle_order_tg_callback(q, context)
    if q.data.startswith(
            ('orderreq:','durationreq:','payment:approve:','payment:reject:',
             'shop:payment:','shop:status:','shop:history:','like_report:')) \
            and not is_admin(q.from_user.id):
        await q.answer('Admin only.',show_alert=True)
        return
    payment_review_action=q.data.startswith(
        ('payment:approve:','payment:reject:','shop:payment:','shop:status:',
         'like_report:','subscribe','unsubscribe'))
    if not payment_review_action:
        await q.answer()
    if q.data=='order:menu':
        await show_order_packages(q.message)
    elif q.data=='shop:menu':
        await show_shop_packages(q.message,edit=True)
    elif q.data=='shop:back':
        await q.message.edit_text(
            '🔰 PHANTOM AUTOLIKE 🔰\n\nChoose an option below:',
            reply_markup=main_keyboard(q.from_user.id))
    elif q.data.startswith('shop:package:'):
        await select_shop_package(q,context)
    elif q.data=='shop:confirm' or q.data.startswith('shop:confirm:'):
        await confirm_shop_order(q,context)
    elif q.data=='shop:cancel':
        clear_shop_checkout(context)
        await q.message.edit_text(
            'Order cancelled. You can start again from BUY AUTOLIKE.',
            reply_markup=main_keyboard(q.from_user.id))
    elif q.data=='copy_upi' or q.data.startswith('copy_upi:'):
        parts=q.data.split(':',1)
        current_upi=parts[1].strip() if len(parts)>1 and parts[1].strip() else setting('upi_id').strip()
        await q.answer(f'UPI ID:\n{current_upi}\n\n(Tap the code in the message to copy!)',show_alert=True)
    elif q.data.startswith('shop:upload:'):
        await begin_shop_proof_upload(q,context,q.data.rsplit(':',1)[1])
    elif q.data.startswith('shop:payment:'):
        await review_shop_payment(q,context)
    elif q.data.startswith('shop:history:'):
        await show_shop_payment_history(q.message,q.data.rsplit(':',1)[1],edit=True)
    elif q.data.startswith('shop:status:'):
        await set_shop_order_status_from_callback(q,context)
    elif q.data.startswith('like_report:'):
        await deliver_like_update_report(q,context)
    elif q.data=='account':
        await show_customer_account(q.message,q.from_user)
    elif q.data.startswith('order:package:'):
        await select_order_package(q,context)
    elif q.data=='order:confirm' or q.data.startswith('order:confirm:'):
        await submit_duration_order_request(q,context)
    elif q.data=='order:cancel':
        for key in (
                'awaiting_order_uid','awaiting_order_player_name',
                'awaiting_order_player_level','awaiting_order_confirmation',
                'order_likes','order_days','order_price_minor','order_uid',
                'order_player_name','order_ff_level'):
            context.user_data.pop(key,None)
        await q.message.edit_text(
            'Order request cancelled. Use /start to return to the menu.',
            reply_markup=main_keyboard(q.from_user.id))
    elif q.data.startswith('orderreq:'):
        await handle_order_request_action(q,context)
    elif q.data.startswith('durationreq:'):
        await handle_duration_order_action(q,context)
    elif q.data.startswith('payment:upload:'):
        await begin_payment_proof_upload(q,context)
    elif q.data.startswith(('payment:approve:','payment:reject:')):
        await handle_payment_review_action(q,context)
    elif q.data=='myorders':
        await send_my_orders(q.message, q.from_user.id)
    elif q.data=='verify_join':
        membership=await membership_ok(q.from_user.id, context)
        if membership is True:
            await q.message.edit_text('✅ Membership verified. Send /start.')
        elif membership is False:
            await q.message.edit_text(
                force_join_retry_text(),
                reply_markup=membership_keyboard())
        else:
            await q.message.edit_text(
                'Membership could not be checked right now. Please try again shortly.',
                reply_markup=membership_keyboard())
    elif q.data=='subscribe':
        with db() as c: c.execute('INSERT OR IGNORE INTO subscribers VALUES(?,?)',(q.from_user.id,now()))
        await q.answer('Subscribed!', show_alert=True)
    elif q.data=='unsubscribe':
        with db() as c: c.execute('DELETE FROM subscribers WHERE user_id=?',(q.from_user.id,))
        await q.answer('Unsubscribed.', show_alert=True)
    elif q.data=='myid': await q.message.reply_text(f'Telegram User ID: `{q.from_user.id}`',parse_mode=ParseMode.MARKDOWN)
    elif q.data=='help': await q.message.reply_text('Use /help for user commands.')
    elif q.data=='support': await q.message.reply_text('Send your support message here. A ticket will be created automatically.')
    elif q.data.startswith('ticketreply:') and is_admin(q.from_user.id):
        tid=q.data.split(':',1)[1]; context.user_data['reply_ticket']=tid
        await q.message.reply_text(f'Send the reply for ticket {tid}.')


def format_price_minor(price_minor):
    rupees,paise=divmod(price_minor,100)
    return f'₹{rupees:,}' if not paise else f'₹{rupees:,}.{paise:02d}'


def parse_price_minor(value):
    if not re.fullmatch(r'\d+(?:\.\d{1,2})?', value or ''):
        return None
    rupees, _, paise = value.partition('.')
    if len(rupees)>17:
        return None
    price_minor=int(rupees) * 100 + int((paise + '00')[:2])
    return price_minor if price_minor <= MAX_SQLITE_INT else None


def clear_shop_checkout(context):
    for key in (
            'shop_awaiting_uid','shop_awaiting_player_name',
            'shop_awaiting_player_level','shop_awaiting_confirmation','shop_likes',
            'shop_price_minor','shop_uid','shop_player_name','shop_ff_level',
            'shop_awaiting_payment_screenshot_order_id'):
        context.user_data.pop(key,None)


def shop_package_name(likes):
    return f'{likes//1000}K Likes' if likes%1000==0 else f'{likes:,} Likes'


def shop_price_list_text(rows=None):
    if rows is None:
        with db() as c:
            rows=c.execute(
                'SELECT likes,price_minor FROM shop_prices WHERE active=1 ORDER BY likes'
            ).fetchall()
    lines=['🔰 PHANTOM AUTOLIKE PRICE LIST 🔰','']
    if not rows:
        lines.extend(['No packages are available right now.','Please contact customer support.'])
        return '\n'.join(lines)
    lines.extend(
        f"❤️ {shop_package_name(row['likes'])} — {format_price_minor(row['price_minor'])}"
        for row in rows)
    lines.extend(['','👇 Select your package.'])
    return '\n'.join(lines)


async def show_shop_packages(message,edit=False):
    with db() as c:
        rows=c.execute(
            'SELECT likes,price_minor FROM shop_prices WHERE active=1 ORDER BY likes'
        ).fetchall()
    buttons=[
        [InlineKeyboardButton(
            f"❤️ {shop_package_name(row['likes']).upper()} — {format_price_minor(row['price_minor'])}",
            callback_data=f"shop:package:{row['likes']}",
            style=KeyboardButtonStyle.SUCCESS if index%2==0 else KeyboardButtonStyle.PRIMARY)]
        for index,row in enumerate(rows)
    ]
    buttons.append([InlineKeyboardButton(
        '⬅️ Back to dashboard',callback_data='shop:back',
        style=KeyboardButtonStyle.PRIMARY)])
    keyboard=InlineKeyboardMarkup(buttons)
    text=shop_price_list_text(rows)
    if edit:
        return await message.edit_text(text,reply_markup=keyboard)
    return await message.reply_text(text,reply_markup=keyboard)


async def buy(update,context):
    clear_shop_checkout(context)
    await show_shop_packages(update.effective_message)


async def select_shop_package(q,context):
    try:
        likes=int(q.data.rsplit(':',1)[1])
    except (ValueError,IndexError):
        return await show_shop_packages(q.message,edit=True)
    if likes<=0 or likes>MAX_SQLITE_INT:
        return await show_shop_packages(q.message,edit=True)
    with db() as c:
        row=c.execute(
            'SELECT price_minor FROM shop_prices WHERE likes=? AND active=1',
            (likes,)).fetchone()
    if not row:
        return await show_shop_packages(q.message,edit=True)
    clear_shop_checkout(context)
    context.user_data.update(shop_awaiting_uid=True,shop_likes=likes)
    await q.message.edit_text(
        f'🎮 Please enter your Free Fire UID for the {shop_package_name(likes)} package.',
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                '❌ CANCEL ORDER',callback_data='shop:cancel',
                style=KeyboardButtonStyle.DANGER)
        ]]))


async def handle_shop_uid(update,context):
    message=update.effective_message
    raw=(message.text or '').strip() if message else ''
    if not raw.isascii() or not raw.isdigit() or not 6<=len(raw)<=20:
        await message.reply_text('Enter a valid numeric Free Fire UID (6–20 digits).')
        return
    likes=context.user_data.get('shop_likes')
    if not isinstance(likes,int):
        clear_shop_checkout(context)
        await message.reply_text('Your order session expired. Use /buy to start again.')
        return
    with db() as c:
        package=c.execute(
            'SELECT price_minor FROM shop_prices WHERE likes=? AND active=1',
            (likes,)).fetchone()
    if not package:
        clear_shop_checkout(context)
        await message.reply_text(
            'That package is no longer available. Use /buy to select an active package.')
        return
    context.user_data.pop('shop_awaiting_uid',None)
    account=registered_user(raw)
    context.user_data.update(
        shop_uid=raw,
        shop_player_name=account['player_name'] if account else None,
        shop_ff_level=account['ff_level'] if account else None)
    await show_shop_order_confirmation(message,context)


async def show_shop_order_confirmation(message,context):
    likes=context.user_data.get('shop_likes')
    uid=context.user_data.get('shop_uid')
    if not isinstance(likes,int) or not isinstance(uid,str):
        clear_shop_checkout(context)
        return await message.reply_text('Your order session expired. Use /buy to start again.')
    with db() as c:
        package=c.execute(
            'SELECT price_minor FROM shop_prices WHERE likes=? AND active=1',
            (likes,)).fetchone()
    if not package:
        clear_shop_checkout(context)
        return await message.reply_text(
            'That package is no longer available. Use /buy to select an active package.')
    context.user_data.update(
        shop_awaiting_confirmation=True,
        shop_price_minor=package['price_minor'])
    await message.reply_text(
        '🔰 PHANTOM AUTOLIKE ORDER\n\n'
        f'❤️ Package: {shop_package_name(likes)}\n'
        f'🆔 Free Fire UID: {uid}\n'
        f'💰 Amount: {format_price_minor(package["price_minor"])}\n\n'
        '👇 Confirm your order.',
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                '✅ CONFIRM ORDER',callback_data=f'shop:confirm:{likes}:{uid}',
                style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton(
                '❌ CANCEL ORDER',callback_data='shop:cancel',
                style=KeyboardButtonStyle.DANGER),
        ]]))


def generate_shop_order_id(connection):
    for _ in range(10):
        order_id='PH-'+uuid.uuid4().hex[:8].upper()
        if not connection.execute(
                'SELECT 1 FROM shop_orders WHERE order_id=?',(order_id,)).fetchone():
            return order_id
    raise RuntimeError('Could not generate a unique shop order ID.')


def upi_payment_url(upi_id,amount_minor,order_id):
    whole,paise=divmod(amount_minor,100)
    return 'upi://pay?'+urlencode({
        'pa':upi_id,
        'pn':'PHANTOM AUTOLIKE',
        'am':f'{whole}.{paise:02d}',
        'cu':'INR',
        'tn':f'Order {order_id}',
    })


def make_payment_keyboard(upi_id: str, upload_callback_data: str, use_copy_text: bool = True):
    rows = []
    if use_copy_text and CopyTextButton is not None:
        rows.append([InlineKeyboardButton('📋 Copy UPI ID', copy_text=CopyTextButton(upi_id))])
    else:
        rows.append([InlineKeyboardButton('📋 Copy UPI ID', callback_data=f'copy_upi:{upi_id}')])
    rows.append([
        InlineKeyboardButton(
            '📸 UPLOAD PAYMENT SCREENSHOT',
            callback_data=upload_callback_data,
            style=KeyboardButtonStyle.PRIMARY
        )
    ])
    return InlineKeyboardMarkup(rows)


def generate_upi_qr_bytes(pay_url: str) -> bytes | None:
    """Generate QR code image bytes as PNG for a given UPI pay URL."""
    if qrcode is not None:
        try:
            qr = qrcode.QRCode(
                version=None,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10,
                border=2,
            )
            qr.add_data(pay_url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            log.exception("Local QR code generation failed.")

    # Fallback to online QR service
    try:
        import urllib.request
        qr_url = f"https://api.qrserver.com/v1/create-qr-code/?size=400x400&data={quote_plus(pay_url)}"
        req = urllib.request.Request(qr_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                return resp.read()
    except Exception:
        log.exception("Online QR fallback fetch failed.")

    return None


async def deliver_payment_screen(
    target_message,
    caption: str,
    upload_callback_data: str,
    upi_id: str,
    pay_link: str,
    custom_qr_file_id: str = "",
    order_id_log: str = "",
):
    """Delivers payment screen with guaranteed QR code and easy-to-copy UPI details."""
    chat_id = target_message.chat_id
    bot = target_message.get_bot()

    primary_kb = make_payment_keyboard(upi_id, upload_callback_data, use_copy_text=True)
    fallback_kb = make_payment_keyboard(upi_id, upload_callback_data, use_copy_text=False)

    async def _try_send_photo(photo_payload):
        for kb in (primary_kb, fallback_kb):
            try:
                return await target_message.reply_photo(
                    photo=photo_payload,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            except TelegramError:
                try:
                    return await bot.send_photo(
                        chat_id=chat_id,
                        photo=photo_payload,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                    )
                except TelegramError:
                    continue
        return None

    async def _try_send_document(doc_payload):
        for kb in (primary_kb, fallback_kb):
            try:
                return await target_message.reply_document(
                    document=doc_payload,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            except TelegramError:
                try:
                    return await bot.send_document(
                        chat_id=chat_id,
                        document=doc_payload,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                    )
                except TelegramError:
                    continue
        return None

    # 1. Custom scanner QR file_id (photo or document)
    if custom_qr_file_id:
        res = await _try_send_photo(custom_qr_file_id)
        if res:
            return res
        res = await _try_send_document(custom_qr_file_id)
        if res:
            return res
        log.warning("Could not send custom QR for order %s; falling back to dynamic QR.", order_id_log)

    # 2. Dynamic in-memory QR image (local or fetched bytes)
    qr_data = generate_upi_qr_bytes(pay_link)
    if qr_data:
        res = await _try_send_photo(InputFile(io.BytesIO(qr_data), filename="payment_qr.png"))
        if res:
            return res
        log.warning("Could not send dynamic QR bytes for order %s; trying QR URL.", order_id_log)

    # 3. Direct QR URL via Telegram fetch
    qr_url = f"https://api.qrserver.com/v1/create-qr-code/?size=400x400&data={quote_plus(pay_link)}"
    res = await _try_send_photo(qr_url)
    if res:
        return res
    log.warning("Could not send QR URL for order %s; falling back to text.", order_id_log)

    # 4. Final fallback to text
    for kb in (primary_kb, fallback_kb):
        try:
            return await target_message.reply_text(
                caption,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        except TelegramError:
            try:
                return await bot.send_message(
                    chat_id=chat_id,
                    text=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            except TelegramError:
                continue

    raise TelegramError(f"Could not deliver payment screen for order {order_id_log}")


async def confirm_shop_order(q,context):
    likes=context.user_data.get('shop_likes')
    uid=context.user_data.get('shop_uid')
    expected_price=context.user_data.get('shop_price_minor')
    player_name=context.user_data.get('shop_player_name')
    ff_level=context.user_data.get('shop_ff_level')

    # Self-healing fallback: Recover order details if session was lost/restarted
    if not (isinstance(likes, int) and isinstance(uid, str) and isinstance(expected_price, int)):
        if q.data and ':' in q.data:
            parts = q.data.split(':')
            if len(parts) >= 4 and parts[0] == 'shop' and parts[1] == 'confirm':
                try:
                    likes = int(parts[2])
                    uid = str(parts[3]).strip()
                except (ValueError, IndexError):
                    pass
        if (not isinstance(likes, int) or not isinstance(uid, str)) and getattr(q, 'message', None) and getattr(q.message, 'text', None):
            m_text = q.message.text
            m_uid = re.search(r'(?:Free Fire UID|UID):\s*(\d{6,20})', m_text)
            if m_uid:
                uid = m_uid.group(1)
            m_pkg = re.search(r'Package:\s*([\d,]+)\s*(k|K)?\s*Likes', m_text)
            if m_pkg:
                val = int(m_pkg.group(1).replace(',', ''))
                likes = val * 1000 if m_pkg.group(2) else val
        if isinstance(likes, int) and isinstance(uid, str) and uid.isdigit():
            with db() as c:
                pkg_row = c.execute('SELECT price_minor FROM shop_prices WHERE likes=? AND active=1', (likes,)).fetchone()
                if pkg_row:
                    expected_price = pkg_row['price_minor']
                    context.user_data['shop_awaiting_confirmation'] = True
                    context.user_data['shop_likes'] = likes
                    context.user_data['shop_uid'] = uid
                    context.user_data['shop_price_minor'] = expected_price

    if (
        not context.user_data.get('shop_awaiting_confirmation')
        or not isinstance(likes,int)
        or not isinstance(uid,str)
        or not isinstance(expected_price,int)
    ):
        return await q.message.reply_text(
            'Order details are incomplete. Use /buy to start again.')
    if not uid.isascii() or not uid.isdigit() or not 6<=len(uid)<=20:
        clear_shop_checkout(context)
        return await q.message.reply_text('Invalid UID. Use /buy and enter a valid numeric UID.')
    account=registered_user(uid)
    if account:
        player_name=player_name or account['player_name']
        ff_level=ff_level or account['ff_level']
    package_price=None
    upi_id=''
    qr_file_id=''
    order_id=None
    package_missing=False
    price_changed=False
    payment_setup_missing=False
    with db() as c:
        package=c.execute(
            'SELECT price_minor FROM shop_prices WHERE likes=? AND active=1',
            (likes,)).fetchone()
        if not package:
            package_missing=True
        else:
            package_price=package['price_minor']
            if package_price!=expected_price:
                price_changed=True
            else:
                configured=c.execute(
                    "SELECT key,value FROM settings WHERE key IN ('upi_id','payment_qr_file_id')"
                ).fetchall()
                payment_settings={row['key']:row['value'] for row in configured}
                upi_id=payment_settings.get('upi_id','').strip() or setting('upi_id').strip()
                qr_file_id=payment_settings.get('payment_qr_file_id','').strip() or setting('payment_qr_file_id').strip()
                if upi_id and not payment_settings.get('upi_id'):
                    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('upi_id', ?)", (upi_id,))
                if qr_file_id and not payment_settings.get('payment_qr_file_id'):
                    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('payment_qr_file_id', ?)", (qr_file_id,))
                if not upi_id:
                    payment_setup_missing=True
                else:
                    user=q.from_user
                    order_id=generate_shop_order_id(c)
                    timestamp=now()
                    c.execute(
                        'INSERT INTO shop_orders(order_id,user_id,username,full_name,ff_uid,likes,price_minor,'
                        'status,payment_status,upi_id,qr_file_id,created_at,updated_at,player_name,ff_level) '
                        "VALUES(?,?,?,?,?,?,?,'WAITING_FOR_SCREENSHOT','UNPAID',?,?,?,?,?,?)",
                        (order_id,user.id,user.username,user.full_name,uid,likes,package_price,
                         upi_id,qr_file_id,timestamp,timestamp,player_name,ff_level))
    if package_missing:
        clear_shop_checkout(context)
        return await q.message.reply_text(
            'This package is no longer available. Use /buy to choose another package.')
    if price_changed:
        context.user_data['shop_price_minor']=package_price
        return await q.message.edit_text(
            '⚠️ This package price changed before confirmation.\n\n'
            f'❤️ Package: {shop_package_name(likes)}\n'
            f'🆔 Free Fire UID: {uid}\n'
            f'💰 Updated amount: {format_price_minor(package_price)}\n\n'
            'Review the updated amount before confirming.',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    '✅ CONFIRM ORDER',callback_data=f'shop:confirm:{likes}:{uid}',
                    style=KeyboardButtonStyle.SUCCESS),
                InlineKeyboardButton(
                    '❌ CANCEL ORDER',callback_data='shop:cancel',
                    style=KeyboardButtonStyle.DANGER),
            ]]))
    if payment_setup_missing:
        return await q.message.reply_text(
            'Payment setup is incomplete (UPI ID is not configured). Please contact customer support; '
            'no order has been created.')
    clear_shop_checkout(context)
    await send_order_group_notification('shop', order_id, context)
    pay_link=upi_payment_url(upi_id,package_price,order_id)
    payment_caption=(
        '💳 <b>PHANTOM PAYMENT GATEWAY</b>\n\n'
        f'🧾 <b>Order ID:</b> <code>{html.escape(str(order_id))}</code>\n'
        f'🎮 <b>FF UID:</b> <code>{html.escape(str(uid))}</code>\n'
        f'❤️ <b>Package:</b> {html.escape(shop_package_name(likes))}\n'
        f'💰 <b>Amount:</b> <b>{html.escape(format_price_minor(package_price))}</b>\n\n'
        f'🏦 <b>UPI ID:</b> <i>(Tap to copy)</i>\n'
        f'<code>{html.escape(upi_id)}</code>\n\n'
        '📸 <b>Scan the QR code above using any UPI app (GPay / PhonePe / Paytm / BHIM).</b>\n'
        '👇 After payment, upload your payment screenshot. '
        'An admin will verify it manually.')
    try:
        await deliver_payment_screen(
            target_message=q.message,
            caption=payment_caption,
            upload_callback_data=f'shop:upload:{order_id}',
            upi_id=upi_id,
            pay_link=pay_link,
            custom_qr_file_id=qr_file_id,
            order_id_log=str(order_id),
        )
    except TelegramError:
        log.exception('Could not deliver payment instructions for shop order %s',order_id)
        await q.message.reply_text(
            f'Order {order_id} was saved, but payment instructions could not be sent. '
            'Please contact customer support before paying.')
        return
    try:
        await q.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


def shop_payment_admin_caption(order):
    username=f"@{order['username']}" if order['username'] else 'Not set'
    return (
        '💳 NEW PAYMENT RECEIVED\n\n'
        f'🧾 Order ID: {order["order_id"]}\n'
        f'👤 Customer: {order["full_name"]}\n'
        f'🆔 Telegram ID: {order["user_id"]}\n'
        f'✈️ Username: {username}\n'
        f'🎮 FF UID: {order["ff_uid"]}\n'
        f'👤 Player: {order["player_name"] or "—"}\n'
        f'🎚️ Player level: {order["ff_level"] or "—"}\n'
        f'❤️ Package: {shop_package_name(order["likes"])}\n'
        f'💰 Amount: {format_price_minor(order["price_minor"])}\n'
        '📌 Status: PAYMENT PENDING')


def shop_payment_admin_keyboard(order_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            '✅ APPROVE PAYMENT',
            callback_data=f'shop:payment:approve:{order_id}',
            style=KeyboardButtonStyle.SUCCESS),
        InlineKeyboardButton(
            '❌ REJECT PAYMENT',
            callback_data=f'shop:payment:reject:{order_id}',
            style=KeyboardButtonStyle.DANGER),
    ]])


async def begin_shop_proof_upload(q,context,order_id):
    with db() as c:
        order=c.execute(
            'SELECT order_id,user_id,status,payment_status FROM shop_orders WHERE order_id=?',
            (order_id,)).fetchone()
    if not order or order['user_id']!=q.from_user.id:
        return await q.message.reply_text('This order does not belong to your account.')
    if order['status']!='WAITING_FOR_SCREENSHOT' or order['payment_status']!='UNPAID':
        return await q.message.reply_text(
            'This order is not waiting for a payment screenshot. Check /myorders for its status.')
    context.user_data['shop_awaiting_payment_screenshot_order_id']=order_id
    await q.message.reply_text(
        f'📸 Upload your payment screenshot as a photo for Order {order_id}. '
        'The payment will remain unverified until an admin reviews it.')


async def handle_shop_payment_proof(update,context):
    message=update.effective_message
    order_id=context.user_data.get('shop_awaiting_payment_screenshot_order_id')
    if not message or not isinstance(order_id,str):
        return
    if not message.photo:
        await message.reply_text('A payment screenshot is required. Please upload it as a photo.')
        return
    screenshot_file_id=message.photo[-1].file_id
    with db() as c:
        order=c.execute(
            'SELECT * FROM shop_orders WHERE order_id=? AND user_id=?',
            (order_id,update.effective_user.id)).fetchone()
        if (
            not order
            or order['status']!='WAITING_FOR_SCREENSHOT'
            or order['payment_status']!='UNPAID'
        ):
            context.user_data.pop('shop_awaiting_payment_screenshot_order_id',None)
            return await message.reply_text(
                'This order is no longer waiting for payment proof. Check /myorders for its status.')
        updated=c.execute(
            "UPDATE shop_orders SET status='PAYMENT_PENDING',payment_status='PENDING',"
            "screenshot_file_id=?,updated_at=? "
            "WHERE order_id=? AND user_id=? AND status='WAITING_FOR_SCREENSHOT' "
            "AND payment_status='UNPAID'",
            (screenshot_file_id,now(),order_id,update.effective_user.id))
        if updated.rowcount!=1:
            context.user_data.pop('shop_awaiting_payment_screenshot_order_id',None)
            return await message.reply_text(
                'This order was already updated. Check /myorders for its status.')
        order=dict(order)
        order['screenshot_file_id']=screenshot_file_id
    context.user_data.pop('shop_awaiting_payment_screenshot_order_id',None)
    await update_order_group_notification('shop', order_id, updated_by=f'Customer {update.effective_user.first_name}', context=context)
    notified=0
    for admin_id in sorted(all_admin_ids()):
        try:
            await context.bot.send_photo(
                chat_id=admin_id,
                photo=screenshot_file_id,
                caption=shop_payment_admin_caption(order),
                reply_markup=shop_payment_admin_keyboard(order_id))
            notified+=1
        except TelegramError:
            log.exception('Could not notify admin %s about shop order %s',admin_id,order_id)
    if notified:
        await message.reply_text(
            f'✅ Screenshot received for Order {order_id}. '
            'Payment is pending manual admin verification.')
    else:
        await message.reply_text(
            f'⚠️ Screenshot saved for Order {order_id}, but admin notification failed. '
            'Please contact support. An admin can retrieve it with /pendingpayments.')


async def review_shop_payment(q,context):
    parts=q.data.split(':')
    if len(parts)!=4 or parts[2] not in {'approve','reject'}:
        await q.answer('Invalid payment action.',show_alert=True)
        return
    action,order_id=parts[2],parts[3]
    with db() as c:
        order=c.execute(
            'SELECT * FROM shop_orders WHERE order_id=?',(order_id,)).fetchone()
        if not order or order['status']!='PAYMENT_PENDING' or order['payment_status']!='PENDING':
            result='This payment was already reviewed or is no longer pending.'
        else:
            status='PROCESSING' if action=='approve' else 'REJECTED'
            payment_status='PAID' if action=='approve' else 'REJECTED'
            updated=c.execute(
                "UPDATE shop_orders SET status=?,payment_status=?,reviewed_by=?,"
                "reviewed_at=?,updated_at=?,review_note=? "
                "WHERE order_id=? AND status='PAYMENT_PENDING' AND payment_status='PENDING'",
                (status,payment_status,q.from_user.id,now(),now(),
                 'Payment approved by admin' if action=='approve' else 'Payment proof rejected by admin',
                 order_id))
            result=(
                ('approved' if action=='approve' else 'rejected')
                if updated.rowcount==1 else 'already reviewed')
    if result not in {'approved','rejected'}:
        await q.answer(result,show_alert=True)
        await finish_payment_review_message(q,'⚠️ '+result)
        return
    if action=='approve':
        fallback_name = order['full_name'] or order['username'] or f"User {order['user_id']}"
        automation_order_id = await ensure_automation_order(
            order['user_id'], order['ff_uid'], order['likes'],
            order['player_name'] or fallback_name, q.from_user.id,
            ff_level=order['ff_level'])
        customer_text=(
            '✅ PAYMENT APPROVED\n\nYour payment has been manually verified.\n\n'
            f'🧾 Order ID: {order_id}\n🎮 FF UID: {order["ff_uid"]}\n'
            f'👤 Player: {order["player_name"]}\n🎚️ Level: {order["ff_level"]}\n'
            f'❤️ Package: {shop_package_name(order["likes"])}\n'
            f'⚙️ Automation record: #{automation_order_id}\n'
            'Your order is now awaiting AutoLike service processing. '
            'Likes have not been marked delivered.')
        admin_text=f'✅ Payment approved for {order_id}. Order status: PROCESSING.'
    else:
        customer_text=(
            '❌ PAYMENT REJECTED\n\n'
            f'🧾 Order ID: {order_id}\n'
            'An admin rejected the submitted payment proof. Please contact customer support.')
        admin_text=f'❌ Payment rejected for {order_id}.'
    try:
        await context.bot.send_message(order['user_id'],customer_text)
        admin_text+=' Customer notified.'
    except TelegramError:
        log.exception('Could not notify customer about shop order %s review',order_id)
        admin_text+=' Customer notification failed.'
    await q.answer('Payment '+result+'.')
    await finish_payment_review_message(q,admin_text)


async def show_customer_account(message,user):
    with db() as c:
        accounts=c.execute(
            'SELECT ff_uid,player_name FROM ff_accounts WHERE user_id=? ORDER BY created_at',
            (user.id,)).fetchall()
        order_count=c.execute(
            'SELECT COUNT(*) FROM shop_orders WHERE user_id=?',(user.id,)).fetchone()[0]
    username=f'@{user.username}' if user.username else 'Not set'
    uids='\n'.join(
        f"• {row['ff_uid']}"+(f" ({row['player_name']})" if row['player_name'] else '')
        for row in accounts) or 'No UID linked yet.'
    await message.reply_text(
        '👤 MY ACCOUNT\n\n'
        f'Name: {user.full_name}\nUsername: {username}\n'
        f'Telegram ID: {user.id}\n'
        f'Shop orders: {order_count}\n\nLinked Free Fire UIDs:\n{uids}')


def price_list_text(rows=None):
    if rows is None:
        with db() as c:
            rows=c.execute(
                'SELECT days,price_minor FROM duration_package_prices ORDER BY days').fetchall()
    if not rows:
        return '🔰 AUTOLIKE PRICE LIST 🔰\n\nNo packages are available right now.'
    lines=['🔰 AUTOLIKE PRICE LIST 🔰']
    lines.extend(
        f"💰 {row['days']} Days • 220 Likes/Day • {format_price_minor(row['price_minor'])}"
        for row in rows)
    lines.append('\n👇 Select your package to continue.')
    return '\n'.join(lines)


async def show_order_packages(message):
    with db() as c:
        rows=c.execute(
            'SELECT days,price_minor FROM duration_package_prices ORDER BY days').fetchall()
    if not rows:
        return await message.edit_text(
            '🔰 AUTOLIKE PRICE LIST 🔰\n\nNo packages are available right now. Please contact support.',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    '⬅️ Back', callback_data='order:cancel',
                    style=KeyboardButtonStyle.PRIMARY)
            ]]))
    button_styles={
        7:KeyboardButtonStyle.SUCCESS,
        15:KeyboardButtonStyle.PRIMARY,
        30:KeyboardButtonStyle.SUCCESS,
        60:KeyboardButtonStyle.PRIMARY,
        90:KeyboardButtonStyle.DANGER,
    }
    buttons=[
        [InlineKeyboardButton(
            f"{row['days']} Days — {format_price_minor(row['price_minor'])}",
            callback_data=f"order:package:{row['days']}",
            style=button_styles.get(row['days'],KeyboardButtonStyle.PRIMARY))]
        for row in rows
    ]
    buttons.append([InlineKeyboardButton(
        '⬅️ Back', callback_data='order:cancel',
        style=KeyboardButtonStyle.PRIMARY)])
    await message.edit_text(
        price_list_text(rows),
        reply_markup=InlineKeyboardMarkup(buttons))


async def select_order_package(q,context):
    try:
        days=int(q.data.rsplit(':',1)[1])
    except (ValueError,IndexError):
        return await show_order_packages(q.message)
    if days<=0 or days>MAX_SQLITE_INT:
        return await show_order_packages(q.message)
    with db() as c:
        row=c.execute(
            'SELECT price_minor FROM duration_package_prices WHERE days=?',(days,)).fetchone()
    if not row:
        return await show_order_packages(q.message)
    for key in (
            'awaiting_order_confirmation','order_likes','order_days','order_uid',
            'order_player_name','order_ff_level','awaiting_order_player_name',
            'awaiting_order_player_level','awaiting_payment_proof_request_id'):
        context.user_data.pop(key,None)
    context.user_data['awaiting_order_uid']=True
    context.user_data['order_days']=days
    context.user_data['order_price_minor']=row['price_minor']
    await q.message.edit_text(
        f'Package: {days} Days • 220 Likes/Day • {format_price_minor(row["price_minor"])}\n\n'
        'Send the FF UID already linked to your Telegram account by an admin. '
        'Buyers cannot register or change UID ownership themselves.',
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                '✖️ CANCEL CHECKOUT', callback_data='order:cancel',
                style=KeyboardButtonStyle.DANGER)
        ]]))


async def handle_customer_order_uid(update,context):
    message=update.effective_message
    user=update.effective_user
    uid=(message.text or '').strip() if message else ''
    if not uid.isascii() or not uid.isdigit() or not 6<=len(uid)<=20:
        await message.reply_text('Enter a valid FF UID using 6–20 digits, or tap Cancel.')
        return
    registered=registered_user(uid)
    if not registered or registered['user_id'] != user.id:
        context.user_data.pop('awaiting_order_uid',None)
        context.user_data.pop('order_days',None)
        context.user_data.pop('order_price_minor',None)
        await message.reply_text(
            'This UID is not linked to your Telegram account. No order was created. '
            'Please contact an admin to register your UID first.')
        return
    days=context.user_data.get('order_days')
    price_minor=context.user_data.get('order_price_minor')
    if not isinstance(days,int) or not isinstance(price_minor,int):
        context.user_data.pop('awaiting_order_uid',None)
        await message.reply_text('Your order session expired. Tap Order Likes and try again.')
        return
    context.user_data.pop('awaiting_order_uid',None)
    context.user_data['order_uid']=uid
    context.user_data['order_player_name']=registered['player_name']
    context.user_data['order_ff_level']=registered['ff_level']
    context.user_data['awaiting_order_confirmation']=True
    await message.reply_text(
        'Please confirm your order:\n'
        f'FF UID: {uid}\n'
        f'Package: {days} Days\n'
        f'Likes: 220/day · {days*220:,} total target likes\n'
        f'Final price: {format_price_minor(price_minor)}\n\n'
        'An admin will review your request. The bot does not process payment '
        'or automatically deliver likes.',
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                '✅ Confirm order',callback_data=f'order:confirm:{days}:{uid}',
                style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton(
                '❌ Cancel',callback_data='order:cancel',
                style=KeyboardButtonStyle.DANGER),
        ]]))


async def submit_duration_order_request(q,context):
    user=q.from_user
    days=context.user_data.get('order_days')
    price_minor=context.user_data.get('order_price_minor')
    uid=context.user_data.get('order_uid')
    player_name=context.user_data.get('order_player_name')
    ff_level=context.user_data.get('order_ff_level')

    # Self-healing fallback: Recover duration order details if session was lost/restarted
    if not (isinstance(days, int) and isinstance(price_minor, int) and isinstance(uid, str)):
        if q.data and ':' in q.data:
            parts = q.data.split(':')
            if len(parts) >= 4 and parts[0] == 'order' and parts[1] == 'confirm':
                try:
                    days = int(parts[2])
                    uid = str(parts[3]).strip()
                except (ValueError, IndexError):
                    pass
        if getattr(q, 'message', None) and getattr(q.message, 'text', None):
            m_text = q.message.text
            if not isinstance(uid,str):
                m_uid = re.search(r'(?:Free Fire UID|UID):\s*(\d{6,20})', m_text)
                if m_uid:
                    uid = m_uid.group(1)
            if not isinstance(days,int):
                m_days = re.search(r'(\d+)\s*Days', m_text)
                if m_days:
                    days = int(m_days.group(1))
            m_name = re.search(r'(?im)^Player:\s*(.+)$',m_text)
            m_level = re.search(r'(?im)^Player level:\s*(\d+)\s*$',m_text)
            if m_name:
                player_name=m_name.group(1).strip()
            if m_level:
                ff_level=int(m_level.group(1))
        if isinstance(days, int) and isinstance(uid, str) and uid.isdigit():
            with db() as c:
                pkg_row = c.execute('SELECT price_minor FROM duration_package_prices WHERE days=?', (days,)).fetchone()
                if pkg_row:
                    price_minor = pkg_row['price_minor']
                    context.user_data['awaiting_order_confirmation'] = True
                    context.user_data['order_days'] = days
                    context.user_data['order_uid'] = uid
                    context.user_data['order_price_minor'] = price_minor
                    if player_name:
                        context.user_data['order_player_name']=player_name
                    if ff_level:
                        context.user_data['order_ff_level']=ff_level

    if (
        not context.user_data.get('awaiting_order_confirmation')
        or not isinstance(days,int)
        or not isinstance(price_minor,int)
        or not isinstance(uid,str)
    ):
        return await q.message.edit_text(
            'Order details are incomplete. Tap Order Likes to start again.',
            reply_markup=main_keyboard(user.id))
    registered=registered_user(uid)
    if not registered or registered['user_id']!=user.id:
        for key in ('awaiting_order_confirmation','order_days','order_price_minor','order_uid',
                    'order_player_name','order_ff_level'):
            context.user_data.pop(key,None)
        return await q.message.edit_text(
            'This UID is no longer linked to your account. No order was created; contact an admin.',
            reply_markup=main_keyboard(user.id))
    player_name=player_name or registered['player_name']
    ff_level=ff_level or registered['ff_level']
    upi_id=setting('upi_id').strip()
    qr_file_id=setting('payment_qr_file_id').strip()
    if not upi_id:
        return await q.message.edit_text(
            'Payment setup is incomplete (UPI ID is not configured), so no order was created. Please contact an admin '
            'and try again after UPI details are configured.',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    '🔄 Try again',callback_data='order:confirm',
                    style=KeyboardButtonStyle.PRIMARY),
                InlineKeyboardButton(
                    '❌ Cancel',callback_data='order:cancel',
                    style=KeyboardButtonStyle.DANGER),
            ]]))
    total_likes=days*220
    with db() as c:
        cur=c.execute(
            "INSERT INTO duration_order_requests(user_id,ff_uid,duration_days,likes_per_day,target_likes,price_minor,player_name,ff_level,status,created_at,payment_status,payment_upi_id,payment_qr_file_id) "
            "VALUES(?,?,?,?,?,?,?,?,'awaiting_payment',?,'awaiting_screenshot',?,?)",
            (user.id,uid,days,220,total_likes,price_minor,player_name,ff_level,
             now(),upi_id,qr_file_id))
        request_id=cur.lastrowid
        order=c.execute(
            "INSERT INTO autolike_orders(ff_uid,user_id,player_name,target_likes,duration_days,price_minor,status,created_at,payment_status,ff_level) "
            "VALUES(?,?,?,?,?,?,'awaiting_payment',?,'unpaid',?)",
            (uid,user.id,player_name,total_likes,days,price_minor,now(),ff_level))
        order_id=order.lastrowid
        c.execute(
            'UPDATE duration_order_requests SET order_id=? WHERE id=?',
            (order_id,request_id))
        c.execute(
            'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',
            (order_id,'payment_requested',
             f'Customer requested {days} days at {format_price_minor(price_minor)}; '
             'payment not yet approved.',
             user.id,now()))
    for key in ('awaiting_order_confirmation','order_days','order_price_minor','order_uid',
                'order_player_name','order_ff_level'):
        context.user_data.pop(key,None)
    await send_order_group_notification('legacy', order_id, context)
    pay_link=upi_payment_url(upi_id,price_minor,order_id)
    payment_caption=(
        '💳 <b>PAYMENT DETAILS</b>\n\n'
        f'🆔 <b>Order ID:</b> <code>{html.escape(str(order_id))}</code>\n'
        f'📦 <b>Package:</b> {days} Days ({total_likes} Likes)\n'
        f'💰 <b>Amount:</b> <b>{html.escape(format_price_minor(price_minor))}</b>\n\n'
        f'🏦 <b>UPI ID:</b> <i>(Tap to copy)</i>\n'
        f'<code>{html.escape(upi_id)}</code>\n\n'
        '📸 <b>Scan the QR code above using any UPI app (GPay / PhonePe / Paytm / BHIM).</b>\n'
        '👇 After paying, tap the button below and upload your payment screenshot as a photo.')
    try:
        await deliver_payment_screen(
            target_message=q.message,
            caption=payment_caption,
            upload_callback_data=f'payment:upload:{request_id}',
            upi_id=upi_id,
            pay_link=pay_link,
            custom_qr_file_id=qr_file_id,
            order_id_log=str(order_id),
        )
    except TelegramError:
        log.exception('Could not send payment instructions for order %s',order_id)
        await q.message.edit_text(
            f'Order #{order_id} was created, but payment instructions could not be sent. '
            'Please contact support before paying.',
            reply_markup=main_keyboard(user.id))
        return
    await q.message.edit_text(
        f'✅ Order #{order_id} created. Complete payment using the details below, '
        'then upload the screenshot for admin approval.',
        reply_markup=main_keyboard(user.id))


async def begin_payment_proof_upload(q,context):
    try:
        request_id=int(q.data.rsplit(':',1)[1])
    except (ValueError,IndexError):
        return await q.message.reply_text('Invalid payment order. Open /myorders and try again.')
    with db() as c:
        request=c.execute(
            'SELECT id,order_id,user_id,status,payment_status '
            'FROM duration_order_requests WHERE id=?',(request_id,)).fetchone()
    if not request or request['user_id']!=q.from_user.id:
        return await q.message.reply_text('This payment order does not belong to your account.')
    if request['status']!='awaiting_payment' or request['payment_status']!='awaiting_screenshot':
        return await q.message.reply_text(
            'This order is not waiting for a payment screenshot. Check /myorders for its status.')
    context.user_data['awaiting_payment_proof_request_id']=request_id
    await q.message.reply_text(
        f'📤 Upload the payment screenshot for Order #{request["order_id"]} as a photo. '
        'The order will remain unpaid until an admin approves the proof.')


def payment_review_caption(request):
    return (
        f'💳 PAYMENT PROOF — Order ID: {request["order_id"]}\n'
        f'Customer Telegram ID: {request["user_id"]}\n'
        f'Free Fire UID: {request["ff_uid"]}\n'
        f'Player: {request["player_name"] or "—"} · Level: {request["ff_level"] or "—"}\n'
        f'Package: {request["duration_days"]} Days · '
        f'{request["likes_per_day"]} Likes/Day\n'
        f'Payment amount: {format_price_minor(request["price_minor"])}')


def payment_review_keyboard(request_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            '✅ APPROVE PAYMENT',
            callback_data=f'payment:approve:{request_id}',
            style=KeyboardButtonStyle.SUCCESS),
        InlineKeyboardButton(
            '❌ REJECT PAYMENT',
            callback_data=f'payment:reject:{request_id}',
            style=KeyboardButtonStyle.DANGER),
    ]])


async def handle_customer_payment_proof(update,context):
    message=update.effective_message
    request_id=context.user_data.get('awaiting_payment_proof_request_id')
    if not message or not isinstance(request_id,int):
        return
    if not message.photo:
        await message.reply_text('Payment proof is required. Please upload the screenshot as a photo.')
        return
    proof_file_id=message.photo[-1].file_id
    stale=False
    with db() as c:
        request=c.execute(
            'SELECT * FROM duration_order_requests WHERE id=? AND user_id=?',
            (request_id,update.effective_user.id)).fetchone()
        if (
            not request
            or request['status']!='awaiting_payment'
            or request['payment_status']!='awaiting_screenshot'
            or not request['order_id']
        ):
            stale=True
        else:
            order_update=c.execute(
                "UPDATE autolike_orders SET status='payment_review',payment_status='under_review' "
                "WHERE id=? AND user_id=? AND status='awaiting_payment' AND payment_status='unpaid'",
                (request['order_id'],update.effective_user.id))
            if order_update.rowcount!=1:
                stale=True
            else:
                request_update=c.execute(
                    "UPDATE duration_order_requests SET status='payment_review',"
                    "payment_status='under_review',payment_proof_file_id=?,payment_submitted_at=? "
                    "WHERE id=? AND user_id=? AND status='awaiting_payment' "
                    "AND payment_status='awaiting_screenshot'",
                    (proof_file_id,now(),request_id,update.effective_user.id))
                if request_update.rowcount!=1:
                    raise RuntimeError(
                        f'Payment request {request_id} changed while saving proof.')
                c.execute(
                    'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
                    'VALUES(?,?,?,?,?)',
                    (request['order_id'],'payment_submitted',
                     'Customer submitted a screenshot; admin approval is required.',
                     update.effective_user.id,now()))
                request=dict(request)
                request['payment_proof_file_id']=proof_file_id
    context.user_data.pop('awaiting_payment_proof_request_id',None)
    if stale:
        await message.reply_text(
            'This order is no longer waiting for a screenshot. Check /myorders for its status.')
        return
    caption=payment_review_caption(request)
    keyboard=payment_review_keyboard(request_id)
    notified=0
    for admin_id in sorted(all_admin_ids()):
        try:
            await context.bot.send_photo(
                chat_id=admin_id,
                photo=proof_file_id,
                caption=caption,
                reply_markup=keyboard)
            notified+=1
        except TelegramError:
            log.exception(
                'Could not notify admin %s about payment for order %s',
                admin_id,request['order_id'])
    if notified:
        await message.reply_text(
            f'✅ Screenshot received for Order #{request["order_id"]}. '
            'It is awaiting admin approval; the order is not marked paid yet.')
    else:
        await message.reply_text(
            f'⚠️ Screenshot saved for Order #{request["order_id"]}, but admin notification '
            'failed. Please contact support. An admin can retrieve it with /pendingpayments.')


@admin_only
async def pending_payments(update,context):
    with db() as c:
        duration_rows=c.execute(
            "SELECT id,order_id,user_id,ff_uid,player_name,ff_level,duration_days,likes_per_day,price_minor,"
            "payment_proof_file_id FROM duration_order_requests "
            "WHERE status='payment_review' AND payment_status='under_review' "
            "ORDER BY payment_submitted_at LIMIT 20").fetchall()
        shop_rows=c.execute(
            "SELECT * FROM shop_orders WHERE status='PAYMENT_PENDING' "
            "AND payment_status='PENDING' ORDER BY created_at LIMIT 20").fetchall()
    if not duration_rows and not shop_rows:
        return await update.message.reply_text('There are no payment proofs awaiting review.')
    sent=0
    failed=0
    for order in shop_rows:
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=order['screenshot_file_id'],
                caption=shop_payment_admin_caption(order),
                reply_markup=shop_payment_admin_keyboard(order['order_id']))
            sent+=1
        except TelegramError:
            failed+=1
            log.exception('Could not resend pending shop payment %s',order['order_id'])
    for request in duration_rows:
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=request['payment_proof_file_id'],
                caption=payment_review_caption(request),
                reply_markup=payment_review_keyboard(request['id']))
            sent+=1
        except TelegramError:
            failed+=1
            log.exception(
                'Could not resend pending payment proof for order %s',
                request['order_id'])
    await update.message.reply_text(
        f'Pending payment proofs: {len(shop_rows)+len(duration_rows)}\n'
        f'Sent: {sent}\nFailed: {failed}')


async def finish_payment_review_message(q,text,reply_markup=None):
    caption=(q.message.caption or '').strip()
    updated=(caption+'\n\n'+text).strip()
    try:
        await q.message.edit_caption(
            caption=updated[:1024],reply_markup=reply_markup)
    except TelegramError:
        log.exception('Could not update payment review message for callback %s',q.data)


async def handle_payment_review_action(q,context):
    parts=q.data.split(':')
    if len(parts)!=3 or parts[1] not in {'approve','reject'} or not parts[2].isdigit():
        await q.answer('Invalid payment action.',show_alert=True)
        await finish_payment_review_message(q,'⚠️ Invalid payment action.')
        return
    action=parts[1]
    request_id=int(parts[2])
    result=None
    request=None
    order_id=None
    with db() as c:
        request=c.execute(
            'SELECT * FROM duration_order_requests WHERE id=?',(request_id,)).fetchone()
        if (
            not request
            or request['status']!='payment_review'
            or request['payment_status']!='under_review'
        ):
            result='This payment was already reviewed or no longer exists.'
        else:
            order_id=request['order_id']
            order=c.execute(
                'SELECT id,status,payment_status FROM autolike_orders '
                'WHERE id=? AND user_id=?',(order_id,request['user_id'])).fetchone()
            registered=c.execute(
                'SELECT user_id FROM ff_accounts WHERE ff_uid=?',
                (request['ff_uid'],)).fetchone()
            if not order or order['status']!='payment_review' or order['payment_status']!='under_review':
                result='The linked order is not awaiting payment review.'
            elif action=='approve' and (
                    not registered or registered['user_id']!=request['user_id']):
                result='Payment was not approved: the FF UID is no longer linked to this buyer.'
            else:
                payment_status='paid' if action=='approve' else 'rejected'
                request_status='accepted' if action=='approve' else 'rejected'
                order_status='pending' if action=='approve' else 'payment_rejected'
                updated=c.execute(
                    'UPDATE duration_order_requests SET status=?,payment_status=?,'
                    'payment_reviewed_at=?,payment_reviewed_by=? '
                    "WHERE id=? AND status='payment_review' AND payment_status='under_review'",
                    (request_status,payment_status,now(),q.from_user.id,request_id))
                if updated.rowcount!=1:
                    result='This payment was already reviewed.'
                else:
                    order_updated=c.execute(
                        'UPDATE autolike_orders SET status=?,payment_status=? '
                        "WHERE id=? AND status='payment_review' AND payment_status='under_review'",
                        (order_status,payment_status,order_id))
                    if order_updated.rowcount!=1:
                        raise RuntimeError(
                            f'Payment order {order_id} changed during admin review.')
                    c.execute(
                        'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
                        'VALUES(?,?,?,?,?)',
                        (order_id,'payment_'+action,
                         f'Admin {q.from_user.id} {action}d the submitted payment proof.',
                         q.from_user.id,now()))
                    result='approved' if action=='approve' else 'rejected'
    if result not in {'approved','rejected'}:
        await q.answer(result or 'Payment action failed.',show_alert=True)
        keep_review_buttons=(
            'no longer linked' in (result or '')
            or 'not awaiting payment review' in (result or '')
        )
        await finish_payment_review_message(
            q,'⚠️ '+(result or 'Payment action failed.'),
            reply_markup=payment_review_keyboard(request_id) if keep_review_buttons else None)
        return
    if action=='approve':
        fallback_name=request['player_name']
        if not fallback_name:
            account=registered_user(request['ff_uid'])
            fallback_name=account['player_name'] if account else None
        await ensure_automation_order(
            request['user_id'], request['ff_uid'], request['duration_days'] * 220,
            fallback_name,
            q.from_user.id, request['duration_days'],
            ff_level=request['ff_level'])
        customer_notice=(
            f'✅ Payment approved for Order #{order_id} for {fallback_name} '
            f'(Level {request["ff_level"] or "—"}). The order is now registered as pending. '
            'Likes are not automatically delivered or verified.')
        admin_notice=f'✅ Payment approved for Order #{order_id}. Order is pending manual fulfillment.'
    else:
        customer_notice=(
            f'❌ Payment proof for Order #{order_id} was rejected by an admin. '
            'Please contact support; the order was not marked paid.')
        admin_notice=f'❌ Payment rejected for Order #{order_id}.'
    try:
        await context.bot.send_message(request['user_id'],customer_notice)
        admin_notice+=' Buyer notified.'
    except TelegramError:
        log.exception('Could not notify customer about payment review for order %s',order_id)
        admin_notice+=' Buyer notification failed.'
    await q.answer('Payment '+result+'.')
    await finish_payment_review_message(q,admin_notice)


async def finish_order_request_message(q,context,text):
    kwargs={}
    if (
        context.user_data.get('admin_panel_chat_id')==q.message.chat_id
        and context.user_data.get('admin_panel_message_id')==q.message.message_id
    ):
        kwargs['reply_markup']=admin_result_keyboard(context)
    return await q.message.edit_text(text,**kwargs)


async def handle_duration_order_action(q,context):
    parts=q.data.split(':')
    if len(parts)!=3 or parts[1] not in {'accept','reject'} or not parts[2].isdigit():
        return await finish_order_request_message(q,context,'Invalid AutoLike order action.')
    action,request_id=parts[1],int(parts[2])
    with db() as c:
        request=c.execute(
            'SELECT * FROM duration_order_requests WHERE id=?',(request_id,)).fetchone()
        if not request or request['status']!='pending':
            return await finish_order_request_message(
                q,context,'This AutoLike request was already handled or no longer exists.')
        if action=='reject':
            updated=c.execute(
                "UPDATE duration_order_requests SET status='rejected' WHERE id=? AND status='pending'",
                (request_id,))
            order_id=None
        else:
            registered=c.execute(
                'SELECT user_id,player_name FROM ff_accounts WHERE ff_uid=?',
                (request['ff_uid'],)).fetchone()
            if not registered or registered['user_id']!=request['user_id']:
                return await finish_order_request_message(
                    q,context,
                    f"Cannot accept request #{request_id}: its FF UID is no longer linked to that buyer.")
            updated=c.execute(
                "UPDATE duration_order_requests SET status='accepted' WHERE id=? AND status='pending'",
                (request_id,))
            if updated.rowcount!=1:
                return await finish_order_request_message(
                    q,context,'This AutoLike request was already handled.')
            cur=c.execute(
                'INSERT INTO autolike_orders(ff_uid,user_id,player_name,target_likes,duration_days,price_minor,created_at) '
                'VALUES(?,?,?,?,?,?,?)',
                (request['ff_uid'],request['user_id'],registered['player_name'],
                 request['target_likes'],request['duration_days'],request['price_minor'],now()))
            order_id=cur.lastrowid
            c.execute(
                'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',
                (order_id,'registered',
                 f"Admin accepted {request['duration_days']}-day request #{request_id}; target {request['target_likes']} likes; price {format_price_minor(request['price_minor'])}",
                 q.from_user.id,now()))
            c.execute(
                'UPDATE duration_order_requests SET order_id=? WHERE id=?',
                (order_id,request_id))
    if updated.rowcount!=1:
        return await finish_order_request_message(
            q,context,'This AutoLike request was already handled.')
    if action=='reject':
        try:
            await context.bot.send_message(
                request['user_id'],
                f'❌ Your {request["duration_days"]}-day AutoLike request #{request_id} was rejected by an admin.')
            notify='Buyer notified.'
        except TelegramError:
            log.exception('Could not notify buyer about rejected duration order %s',request_id)
            notify='Buyer notification failed.'
        return await finish_order_request_message(
            q,context,f'AutoLike request #{request_id} rejected. {notify}')
    await ensure_automation_order(
        request['user_id'], request['ff_uid'], request['target_likes'],
        registered['player_name'] if 'registered' in locals() else None,
        q.from_user.id, request['duration_days'])
    try:
        await context.bot.send_message(
            request['user_id'],
            f'✅ An admin accepted your request #{request_id} and registered order #{order_id}.\n'
            f"Package: {request['duration_days']} days · "
            f"{request['likes_per_day']} likes/day · "
            f"{format_price_minor(request['price_minor'])}.\n"
            'The bot does not automatically deliver or verify likes.')
        notify='Buyer notified.'
    except TelegramError:
        log.exception('Could not notify buyer about accepted duration order %s',request_id)
        notify='Buyer notification failed.'
    await finish_order_request_message(
        q,context,
        f'✅ AutoLike request #{request_id} accepted and order #{order_id} registered. '
        f'No likes were automatically delivered. {notify}')


async def handle_order_request_action(q,context):
    parts=q.data.split(':')
    if len(parts)!=3 or parts[1] not in {'confirm','reject'} or not parts[2].isdigit():
        await finish_order_request_message(q,context,'Invalid customer order action.')
        return
    action,request_id=parts[1],int(parts[2])
    if action=='reject':
        with db() as c:
            cur=c.execute(
                "UPDATE customer_order_requests SET status='rejected' WHERE id=? AND status='pending'",
                (request_id,))
            request=c.execute(
                'SELECT user_id FROM customer_order_requests WHERE id=?',(request_id,)).fetchone()
        if not request or not cur.rowcount:
            await finish_order_request_message(
                q,context,'This request was already handled or no longer exists.')
            return
        try:
            await context.bot.send_message(
                request['user_id'],
                f'❌ Your order request #{request_id} was declined by an admin. Contact support if you need help.')
            notify='Buyer notified.'
        except TelegramError:
            log.exception('Could not notify buyer about rejected order request %s',request_id)
            notify='Buyer notification failed.'
        await finish_order_request_message(
            q,context,f'Order request #{request_id} rejected. {notify}')
        return

    with db() as c:
        request=c.execute(
            'SELECT * FROM customer_order_requests WHERE id=?',(request_id,)).fetchone()
        if not request or request['status']!='pending':
            await finish_order_request_message(
                q,context,'This request was already handled or no longer exists.')
            return
        registered=c.execute(
            'SELECT user_id,player_name FROM ff_accounts WHERE ff_uid=?',
            (request['ff_uid'],)).fetchone()
        if not registered or registered['user_id'] != request['user_id']:
            await finish_order_request_message(
                q,context,
                f'Cannot register request #{request_id}: its UID is no longer linked to that buyer. '
                'Check the UID registration and review the request again.')
            return
        updated=c.execute(
            "UPDATE customer_order_requests SET status='confirmed' WHERE id=? AND status='pending'",
            (request_id,))
        if updated.rowcount!=1:
            await finish_order_request_message(q,context,'This request was already handled.')
            return
        cur=c.execute(
            'INSERT INTO autolike_orders(ff_uid,user_id,player_name,target_likes,created_at) VALUES(?,?,?,?,?)',
            (request['ff_uid'],request['user_id'],registered['player_name'],
             request['target_likes'],now()))
        order_id=cur.lastrowid
        c.execute(
            'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',
            (order_id,'registered',
             f"Customer request #{request_id}; payment manually confirmed by admin; price {format_price_minor(request['price_minor'])}; target {request['target_likes']} likes",
             q.from_user.id,now()))
        c.execute(
            'UPDATE customer_order_requests SET order_id=? WHERE id=?',
            (order_id,request_id))
    await ensure_automation_order(
        request['user_id'], request['ff_uid'], request['target_likes'],
        registered['player_name'], q.from_user.id)
    try:
        await context.bot.send_message(
            request['user_id'],
            f'✅ An admin marked payment received for request #{request_id} and registered order #{order_id}.\n'
            f"Target: {request['target_likes']:,} likes for UID {request['ff_uid']}.\n"
            'This bot does not deliver or independently verify likes.')
        notify='Buyer notified.'
    except TelegramError:
        log.exception('Could not notify buyer for confirmed order request %s',request_id)
        notify='Buyer notification failed.'
    await finish_order_request_message(
        q,context,
        f'✅ Request #{request_id} marked paid by admin; order #{order_id} registered. '
        f'No likes were delivered by the bot. {notify}')

async def create_ticket_message(update, context):
    m=update.effective_message; user=update.effective_user
    body=m.text or m.caption or '[media]'
    media_type='text'; media_id=None
    if m.photo: media_type='photo'; media_id=m.photo[-1].file_id
    elif m.video: media_type='video'; media_id=m.video.file_id
    elif m.document: media_type='document'; media_id=m.document.file_id
    with db() as c:
        row=c.execute("SELECT ticket_id FROM tickets WHERE user_id=? AND status IN ('open','pending_user') ORDER BY created_at DESC LIMIT 1",(user.id,)).fetchone()
        if row: tid=row['ticket_id']
        else:
            tid='TICK-'+uuid.uuid4().hex[:8].upper()
            c.execute('INSERT INTO tickets VALUES(?,?,\'open\',?,?)',(tid,user.id,now(),body[:50]))
        c.execute('INSERT INTO ticket_messages(ticket_id,sender_id,sender_type,message,media_type,media_id,sent_at) VALUES(?,?,?,?,?,?,?)',(tid,user.id,'user',body,media_type,media_id,now()))
    if not is_admin(user.id):
        kb=InlineKeyboardMarkup([[InlineKeyboardButton('↩️ Reply to ticket',callback_data=f'ticketreply:{tid}')]])
        cap=f'🎫 Support ticket {tid}\nFrom: {user.full_name} ({user.id})\n\n{body}'
        notified=False
        for admin_id in sorted(all_admin_ids()):
            try:
                if media_type=='photo': await context.bot.send_photo(admin_id,media_id,caption=cap,reply_markup=kb)
                elif media_type=='video': await context.bot.send_video(admin_id,media_id,caption=cap,reply_markup=kb)
                elif media_type=='document': await context.bot.send_document(admin_id,media_id,caption=cap,reply_markup=kb)
                else: await context.bot.send_message(admin_id,cap,reply_markup=kb)
                notified=True
            except Exception as e:
                log.exception('Ticket notify failed for admin %s: %s',admin_id,e)
        if notified:
            reply_text = f'✅ Your support message was sent. Ticket: {tid}'
            c_text, c_ents = await chat_automation_apply_emojis(reply_text)
            if c_ents:
                await m.reply_text(c_text, entities=c_ents)
            else:
                await m.reply_text(c_text)
        else: await m.reply_text('Your ticket was saved, but admin notification failed.')


def broadcast_message_summary(message):
    return message.text or message.caption or '[Telegram media/message]'


async def admin_broadcast_flow_reply(context,message,text,waiting=False):
    reply_markup=(
        broadcast_target_keyboard()
        if context.user_data.get('awaiting_broadcast_target')
        else admin_cancel_keyboard() if waiting
        else admin_result_keyboard(context))
    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context,text,reply_markup=reply_markup)
    else:
        await message.reply_text(text,reply_markup=reply_markup)


async def handle_admin_broadcast_input(update,context):
    user=update.effective_user
    message=update.effective_message
    if not user or not is_admin(user.id):
        return False
    data=context.user_data
    if data.get('awaiting_broadcast_target'):
        raw_target=(message.text or '').strip()
        target=normalize_broadcast_target(raw_target)
        if target is None:
            await admin_broadcast_flow_reply(
                context,message,
                f'"{raw_target[:60]}" is not a target. Tap a target button, or send all, subscribers, channel, or both.',
                waiting=True)
            data['broadcast_flow_last_message_id']=message.message_id
            return True
        data.pop('awaiting_broadcast_target',None)
        data['broadcast_target']=target
        data['awaiting_broadcast_message']=True
        await admin_broadcast_flow_reply(
            context,message,
            f'Now send any text, photo, video, document, sticker, or other Telegram message to broadcast to {data["broadcast_target"]}.',
            waiting=True)
        data['broadcast_flow_last_message_id']=message.message_id
        return True
    if not data.get('awaiting_broadcast_message'):
        return False

    target=data.pop('broadcast_target')
    data.pop('awaiting_broadcast_message',None)
    ok,failed=await deliver_message_to_target(
        context.bot,target,message.chat_id,message.message_id)
    with db() as c:
        c.execute(
            'INSERT INTO broadcast_history(broadcast_type,content,success_count,failed_count,sent_at) VALUES(?,?,?,?,?)',
            (target,broadcast_message_summary(message)[:200],ok,failed,now()))
    await admin_broadcast_flow_reply(
        context,message,
        f'📣 Broadcast finished for {target}.\nSuccess: {ok}\nFailed: {failed}')
    data['broadcast_flow_last_message_id']=message.message_id
    return True


async def handle_any_admin_broadcast_message(update,context):
    message=update.message
    if not message or not update.effective_user or not is_admin(update.effective_user.id):
        return
    if context.user_data.pop('broadcast_flow_last_message_id',None)==message.message_id:
        return
    await handle_admin_broadcast_input(update,context)


async def handle_message(update, context):
    user=update.effective_user; m=update.effective_message
    if not user: return
    upsert_user(user)
    if context.user_data.get('shop_awaiting_payment_screenshot_order_id'):
        await handle_shop_payment_proof(update,context)
        return
    if context.user_data.get('shop_awaiting_uid'):
        await handle_shop_uid(update,context)
        return
    if context.user_data.get('awaiting_order_uid'):
        await handle_customer_order_uid(update,context)
        return
    if context.user_data.get('awaiting_payment_proof_request_id'):
        await handle_customer_payment_proof(update,context)
        return
    if is_admin(user.id):
        if context.user_data.get('awaiting_order_remove_serial'):
            raw_serial=(m.text or '').strip()
            serial=raw_serial.lstrip('0')
            if (
                    not raw_serial.isascii()
                    or not raw_serial.isdigit()
                    or not serial):
                await edit_admin_panel(
                    context,
                    'Enter the positive list number shown before the order (for example: 2).',
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton(
                            '❌ Cancel',callback_data='admin:orders:remove_cancel',
                            style=KeyboardButtonStyle.DANGER)
                    ]]))
                return
            state=context.user_data.get('all_orders_state',{})
            selected=state.get('visible_serials',{}).get(serial)
            if not selected:
                await edit_admin_panel(
                    context,
                    'That number is not on the currently displayed All Orders page. '
                    'Enter one of the visible list numbers, or cancel.',
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton(
                            '❌ Cancel',callback_data='admin:orders:remove_cancel',
                            style=KeyboardButtonStyle.DANGER)
                    ]]))
                return
            order=fetch_all_order_detail(selected['kind'],selected['id'])
            if not order:
                context.user_data.pop('awaiting_order_remove_serial',None)
                return await show_all_orders(
                    m,context,
                    status_filter=state.get('filter','all'),
                    page=state.get('page',0),
                    search_query=state.get('search'),
                    alert_text='⚠️ That order no longer exists.')
            context.user_data.pop('awaiting_order_remove_serial',None)
            context.user_data['pending_order_deletion']=selected
            package=(
                f"{shop_package_name(order['likes'])}"
                if selected['kind']=='shop'
                else f"{(order.get('target_likes') or 0):,} likes"
            )
            await edit_admin_panel(
                context,
                '⚠️ <b>CONFIRM ORDER REMOVAL</b>\n\n'
                f"List number: <b>#{serial}</b>\n"
                f"Order ID: <code>{html.escape(selected['ref'])}</code>\n"
                f"Free Fire UID: <code>{html.escape(str(order['ff_uid'] or '—'))}</code>\n"
                f"Package: {html.escape(package)}\n"
                f"Status: {html.escape(str(order['status']))}\n\n"
                'This permanently deletes the order and its linked request, event, delivery-report, '
                'and notification records. The customer and Free Fire account will remain. '
                'This cannot be undone.',
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(
                        '🗑️ YES, REMOVE THIS ORDER',
                        callback_data='admin:orders:remove_confirm',
                        style=KeyboardButtonStyle.DANGER)],
                    [InlineKeyboardButton(
                        'Cancel',callback_data='admin:orders:remove_cancel',
                        style=KeyboardButtonStyle.PRIMARY)],
                ]))
            return
        if context.user_data.get('awaiting_order_search'):
            context.user_data.pop('awaiting_order_search', None)
            search_text = (m.text or '').strip()
            state = context.user_data.get('all_orders_state', {})
            status_filter = state.get('filter', 'all')
            await show_all_orders(m, context, status_filter=status_filter, page=0, search_query=search_text)
            return
        if context.user_data.get('awaiting_order_custom_msg'):
            custom_msg_data = context.user_data.pop('awaiting_order_custom_msg', None)
            msg_text = m.text or m.caption or ''
            if not msg_text.strip():
                await m.reply_text("Message cannot be empty. Send a text message.")
                return
            user_id = custom_msg_data['user_id']
            ref = custom_msg_data['ref']
            ff_uid = custom_msg_data['ff_uid']
            member_name = custom_msg_data['member_name']
            bot = context.bot
            delivered, deliv_note = await send_custom_order_message(bot, user_id, ref, ff_uid, msg_text)
            with db() as c:
                c.execute(
                    'INSERT INTO order_events(order_id, event_type, details, created_by, created_at) VALUES(?,?,?,?,?)',
                    (0, 'custom_admin_message', f"Admin {user.id} messaged {user_id} regarding {ref}: {msg_text[:100]}", user.id, now())
                )
            if delivered:
                res_text = (
                    f"✅ <b>Custom Message Delivered Successfully!</b>\n\n"
                    f"• <b>Recipient:</b> {html.escape(str(member_name))} (ID: <code>{user_id}</code>)\n"
                    f"• <b>Order ID:</b> <code>{ref}</code>\n"
                    f"• <b>Delivery Status:</b> Delivered\n\n"
                    f"<i>Message text:</i>\n{html.escape(msg_text)}"
                )
            else:
                res_text = (
                    f"⚠️ <b>Custom Message Delivery Failed</b>\n\n"
                    f"• <b>Recipient:</b> {html.escape(str(member_name))} (ID: <code>{user_id}</code>)\n"
                    f"• <b>Order ID:</b> <code>{ref}</code>\n"
                    f"• <b>Delivery Status:</b> {deliv_note}\n\n"
                    f"<i>The user may have blocked the bot or not started chat.</i>"
                )
            if context.user_data.get('admin_panel_message_id'):
                await edit_admin_panel(
                    context, res_text, parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("⬅️ Back to All Orders", callback_data="admin:orders:filter:all:0"),
                        InlineKeyboardButton("🏠 Main Menu", callback_data="admin:menu"),
                    ]])
                )
            else:
                await m.reply_text(res_text, parse_mode=ParseMode.HTML)
            return
        if context.user_data.get('awaiting_order_chat_id'):
            context.user_data.pop('awaiting_order_chat_id', None)
            cid_text = (m.text or '').strip()
            await apply_order_chat_id_setting(cid_text, m, context)
            return
        if context.user_data.get('awaiting_order_bot_token'):
            context.user_data.pop('awaiting_order_bot_token', None)
            tok_text = (m.text or '').strip()
            await apply_order_bot_token_setting(tok_text, m, context)
            return
        if context.user_data.get('awaiting_order_info_uid'):
            panel_message = (
                AdminPanelMessageProxy(context, m)
                if context.user_data.get('admin_panel_message_id') else m)
            panel_update = SimpleNamespace(
                effective_message=panel_message,
                effective_user=user)
            raw_uid = (m.text or '').strip()
            if raw_uid.isascii() and raw_uid.isdigit() and 6 <= len(raw_uid) <= 20:
                context.user_data.pop('awaiting_order_info_uid', None)
            await edit_order_info(
                panel_update, AdminContextProxy(context, raw_uid.split()))
            return
        if context.user_data.get('awaiting_order_info_edit'):
            await handle_player_profile_edit_input(update, context)
            return
        if context.user_data.get('awaiting_emoji_pack_forward'):
            extracted = extract_custom_emojis_from_message(m)
            if not extracted:
                await m.reply_text(
                    '⚠️ No custom/premium emojis found in that message.\n'
                    'Please forward a message containing Telegram Premium custom emojis, or tap Done below.',
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton('✅ Done', callback_data='admin:emoji_pack:done', style=KeyboardButtonStyle.SUCCESS)],
                        [InlineKeyboardButton('⬅️ Back to Automation', callback_data='admin:category:automation', style=KeyboardButtonStyle.PRIMARY)],
                    ])
                )
                return
            added_count, total = save_custom_emojis_to_pack(extracted)
            skipped = len(extracted) - added_count
            await m.reply_text(
                f'💎 *Emoji Pack Updated!*\n'
                f'• Added from this message: *{added_count}* new emoji(s)\n'
                f'• Duplicates skipped: *{skipped}*\n'
                f'• Total emojis in pack: *{total}*\n\n'
                'Forward another message to add more, or tap *✅ Done* to finish.',
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('✅ Done', callback_data='admin:emoji_pack:done', style=KeyboardButtonStyle.SUCCESS)],
                    [InlineKeyboardButton('⬅️ Back to Automation', callback_data='admin:category:automation', style=KeyboardButtonStyle.PRIMARY)],
                ])
            )
            return
        if 'registration_wizard' in context.user_data:
            await handle_registration_wizard_message(update,context)
            return
        if context.user_data.get('awaiting_managed_template'):
            await handle_managed_template_message(update,context)
            return
        if context.user_data.get('awaiting_like_success_report'):
            parsed, missing, err_msg = parse_like_update_details(m.text or m.caption or '')
            if not parsed:
                if missing:
                    missing_str = ', '.join(missing)
                    field_word = 'field' if len(missing) == 1 else 'fields'
                    await m.reply_text(
                        f'⚠️ Missing required {field_word}: {missing_str}. Send Player, UID, Region, '
                        'Before Likes, After Likes, and Likes Given; your update is still awaited.')
                elif err_msg:
                    await m.reply_text(
                        f'⚠️ {err_msg}; your update is still awaited.')
                else:
                    await m.reply_text(
                        '⚠️ I could not read that update. Send Player, UID, Region, '
                        'Before Likes, After Likes, and Likes Given; your update is still awaited.')
                return
            context.user_data.pop('awaiting_like_success_report',None)
            await handle_like_success_report(update,context,preparsed_source=parsed)
            return
        if await handle_admin_broadcast_input(update,context):
            return
        if context.user_data.get('awaiting_payment_qr_upload'):
            qr_file_id=payment_qr_file_id_from_message(m)
            if not qr_file_id:
                await m.reply_text(
                    'Please upload the payment QR as a photo or an image file. '
                    'The previous QR is unchanged.')
                return
            set_setting('payment_qr_file_id',qr_file_id)
            context.user_data.pop('awaiting_payment_qr_upload',None)
            result='✅ Payment QR saved. Future checkouts will use the new QR.'
            if context.user_data.get('admin_panel_message_id'):
                await edit_admin_panel(
                    context,result,reply_markup=admin_result_keyboard(context))
            else:
                await m.reply_text(result)
            return
        if context.user_data.get('awaiting_forward'):
            if not m.reply_to_message:
                await edit_admin_panel(
                    context,
                    'Reply to the source message to forward it, or cancel from the panel.',
                    reply_markup=admin_cancel_keyboard())
                return
            context.user_data.pop('awaiting_forward', None)
            panel_message=AdminPanelMessageProxy(context,m)
            panel_update=SimpleNamespace(
                message=panel_message,
                effective_message=panel_message,
                effective_user=user,
                effective_chat=update.effective_chat,
                callback_query=None)
            await ADMIN_COMMAND_HANDLERS['forward'](
                panel_update,AdminContextProxy(context,[]))
            return
        pending_command=context.user_data.pop('pending_admin_command', None)
        if pending_command:
            args=(m.text or m.caption or '').split()
            panel_message=AdminPanelMessageProxy(context,m)
            panel_update=SimpleNamespace(
                message=panel_message,
                effective_message=panel_message,
                effective_user=user,
                effective_chat=update.effective_chat,
                callback_query=None)
            await ADMIN_COMMAND_HANDLERS[pending_command](
                panel_update,AdminContextProxy(context,args))
            return
        if context.user_data.pop('awaiting_template',False):
            if not m.text and not m.caption:
                context.user_data['awaiting_template']=True
                if context.user_data.get('admin_panel_message_id'):
                    await edit_admin_panel(
                        context,
                        'Please send a text message (optionally with a photo/video/document).',
                        reply_markup=admin_cancel_keyboard())
                else:
                    await m.reply_text('Please send a text message (optionally with a photo/video/document).')
                return
            content=m.text or m.caption or ''
            entities=m.entities or m.caption_entities or []
            # Save entity offsets exactly as Telegram supplied them.
            import json
            ents=[{'type':e.type,'offset':e.offset,'length':e.length,'custom_emoji_id':e.custom_emoji_id,'url':e.url,'user':e.user.to_dict() if e.user else None,'language':e.language} for e in entities]
            mt='text'; mid=None
            if m.photo: mt='photo'; mid=m.photo[-1].file_id
            elif m.video: mt='video'; mid=m.video.file_id
            elif m.document: mt='document'; mid=m.document.file_id
            with db() as c: c.execute('INSERT INTO message_templates(id,content,entities,media_type,media_id,updated_at) VALUES(1,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET content=excluded.content,entities=excluded.entities,media_type=excluded.media_type,media_id=excluded.media_id,updated_at=excluded.updated_at',(content,json.dumps(ents),mt,mid,now()))
            if context.user_data.get('admin_panel_message_id'):
                await edit_admin_panel(
                    context,
                    '✅ Message template saved. Use Send by UID to deliver it.',
                    reply_markup=admin_result_keyboard(context))
            else:
                await m.reply_text('✅ Message template saved. Use /senduid FF_UID to deliver it.')
            return
        if 'reply_ticket' in context.user_data:
            tid=context.user_data.pop('reply_ticket'); row=None
            with db() as c:
                row=c.execute('SELECT user_id FROM tickets WHERE ticket_id=?',(tid,)).fetchone()
                c.execute('INSERT INTO ticket_messages(ticket_id,sender_id,sender_type,message,sent_at) VALUES(?,?,?,?,?)',(tid,user.id,'admin',m.text or m.caption or '[media]',now()))
                c.execute("UPDATE tickets SET status='pending_user' WHERE ticket_id=?",(tid,))
            if row:
                try: await context.bot.copy_message(row['user_id'],m.chat_id,m.message_id); await m.reply_text(f'✅ Reply sent for {tid}.')
                except Exception as e: await m.reply_text(f'❌ Could not send reply: {e}')
            return
        if (command_enabled('automatic_uid_update')
                and await handle_like_success_report(update,context)):
            return
        # Admin's ordinary messages are not treated as customer tickets.
        return
    await create_ticket_message(update,context)


async def handle_admin_auto_delete(update,context):
    message=update.effective_message
    user=update.effective_user
    if (not message or not user or not is_admin(user.id)
            or getattr(getattr(message,'from_user',None),'is_bot',False)
            or not setting_enabled('admin_auto_delete')
            or has_admin_workflow(context)):
        return
    try:
        await message.delete()
    except TelegramError as exc:
        log.warning(
            'Could not auto-delete admin message %s in chat %s (%s)',
            getattr(message,'message_id',None),
            getattr(message,'chat_id',None),
            type(exc).__name__)


def admin_help_text():
    descriptions = {
        'admin': '— Open or reuse the dashboard.',
        'adminhelp': '— Show this command list.',
        'addadmin': 'USER_ID — Add an administrator (original owner only).',
        'removeadmin': 'USER_ID — Remove a database administrator (original owner only).',
        'listadmins': '— List administrators (original owner only).',
        'registeruid': '— Start the step-by-step UID and AutoLike registration.',
        'unregisteruid': 'FF_UID — Remove a UID registration.',
        'uidinfo': 'FF_UID — Show the registered owner for a UID.',
        'setprice': 'DAYS PRICE_IN_RUPEES — Set a duration-based package price.',
        'removeprice': 'DAYS — Remove a duration package.',
        'pricelist': '— Show configured package prices (admin only).',
        'pendingorders': '— Review and accept/reject customer AutoLike requests.',
        'setlikeprice': 'LIKES PRICE_IN_RUPEES — Set a shop package price.',
        'addpackage': 'LIKES PRICE_IN_RUPEES — Add or edit a shop package.',
        'delpackage': 'LIKES — Remove a shop package.',
        'shopprices': '— List active likes-based shop packages.',
        'orders': '— List recent likes-based customer orders.',
        'allorders': '— Browse every historical AutoLike and shop order with filters.',
        'allorderinfo': 'ORDER_ID — Inspect an order and update its status.',
        'pending': '— Review pending payment screenshots.',
        'orderstats': '— Show all-time order counts, confirmed revenue and likes.',
        'orderinfo': 'ORDER_ID — Inspect a shop order.',
        'setorderstatus': 'ORDER_ID STATUS — Update an allowed shop order status.',
        'setupi': 'UPI_ID — Set the UPI handle used for future checkouts.',
        'showupi': '— Show the configured UPI ID.',
        'removeupi': '— Remove the configured UPI ID.',
        'setscanner': '— Reply to a payment QR photo to save or replace it.',
        'showscanner': '— Preview the saved payment QR.',
        'removescanner': '— Remove the saved payment QR.',
        'pendingpayments': '— Resend payment proofs awaiting admin review.',
        'paymenthistory': '[pending|approved|rejected|all] — Filter shop payment history.',
        'paymentsettings': '— Show configured payment methods.',
        'editorderinfo': 'FF_UID — Open and edit the player profile linked to this UID.',
        'setautolike': 'FF_UID LIKES USER_TG_ID PLAYER_NAME — Record an order.',
        'updatelikes': 'FF_UID LIKES — Record admin-reported progress.',
        'completeautolike': 'FF_UID — Manually mark an order complete.',
        'stopautolike': 'FF_UID — Stop the active order.',
        'orderstatus': 'FF_UID — Show order status.',
        'addemojipack': 'PACK_LINK — Read and save an emoji pack.',
        'listemojipacks': '— List saved emoji pack links.',
        'setmessage': '— Then send the text or media template to save/replace it.',
        'registrationtemplate': '— Manage the registration activation template.',
        'likeupdatetemplate': '— Manage the automatic like-update report template.',
        'automaticuidupdate': '— Start the guided Like Update report workflow.',
        'saveemojipack': '— Forward messages with Premium Emojis to save to the persistent Emoji Pack.',
        'senduid': 'FF_UID — Send the saved template to the registered owner.',
        'forwarduid': 'FF_UID — Send the template to the owner and forward that exact message to the channel.',
        'send': 'USER_TG_ID MESSAGE — Send a direct message.',
        'setchannel': 'CHANNEL_LINK or CHANNEL_ID INVITE_LINK — Configure the channel.',
        'addchannel': 'LINK/@USER or CHAT_ID INVITE_LINK — Add a force-join channel.',
        'addgroup': 'LINK/@USER or CHAT_ID INVITE_LINK — Add a force-join group.',
        'listchannels': '— Show added force-join channels.',
        'listgroups': '— Show added force-join groups.',
        'removechannel': 'CHAT_ID or NUMBER — Remove a force-join channel.',
        'removegroup': 'CHAT_ID or NUMBER — Remove a force-join group.',
        'channelinfo': '— Show channel details and bot permissions.',
        'testchannel': '— Test the bot’s channel posting permission.',
        'broadcast': 'subscribers|all|channel|both MESSAGE — Send text directly, or provide just a target and then send any message/media.',
        'schedule': 'subscribers|channel|both YYYY-MM-DDTHH:MM MESSAGE — Schedule a message.',
        'scheduled': '— List scheduled messages.',
        'cancelschedule': 'MESSAGE_ID — Cancel a pending message.',
        'stats': '— Show bot and order statistics.',
        'users': '— List user records.',
        'tickets': '— List support tickets.',
        'history': '— Show broadcast history.',
        'backup': '— Create and download a SQLite backup.',
        'restoredb': '— View, restore, or reset the SQLite database (owner only).',
        'forward': '— Reply to a source message to forward it to the channel.',
    }
    return '👑 ADMIN COMMANDS\n' + '\n'.join(
        f'/{command} {description}'
        for command, description in descriptions.items()
        if command in ADMIN_COMMAND_HANDLERS)


@admin_only
async def admin_help(update,context):
    clear_admin_flow(context)
    await show_admin_panel(update,context,admin_help_text())

@admin_only
async def admin_dashboard(update,context):
    clear_admin_flow(context)
    await show_admin_panel(update,context,'👑 PHANTOM ADMIN DASHBOARD\nChoose a section below.')


@owner_only
async def add_admin(update, context):
    if len(context.args) != 1 or not context.args[0].isdigit():
        return await update.message.reply_text('Usage: /addadmin USER_ID')
    user_id = int(context.args[0])
    if user_id <= 0:
        return await update.message.reply_text('USER_ID must be a positive numeric Telegram ID.')
    if is_admin(user_id):
        return await update.message.reply_text('That user is already an administrator.')
    add_admin_user(user_id, update.effective_user.id)
    await update.message.reply_text(f'✅ Admin added: {user_id}. They should send /start to the bot.')


@owner_only
async def remove_admin(update, context):
    if len(context.args) != 1 or not context.args[0].isdigit():
        return await update.message.reply_text('Usage: /removeadmin USER_ID')
    user_id = int(context.args[0])
    if user_id == ADMIN_ID:
        return await update.message.reply_text('The original owner cannot be removed.')
    with db() as c:
        cur = c.execute('DELETE FROM admin_users WHERE user_id=?', (user_id,))
    DB_ADMIN_IDS.discard(user_id)
    if cur.rowcount:
        await update.message.reply_text(f'✅ Admin removed: {user_id}.')
    else:
        await update.message.reply_text('That user is not a database administrator.')


@owner_only
async def list_admins(update, context):
    added = sorted(DB_ADMIN_IDS - ({ADMIN_ID} if ADMIN_ID else set()))
    lines = [f'👑 Owner: {ADMIN_ID}']
    lines.extend(f'🛡️ Admin: {user_id}' for user_id in added)
    await update.message.reply_text('ADMINISTRATORS\n' + '\n'.join(lines))


ADMIN_PANEL_CATEGORIES = {
    'orders': (
        ('🆔 Register UID', 'registeruid'),
        ('🗑️ Unregister UID', 'unregisteruid'),
        ('🔍 UID info', 'uidinfo'),
        ('📦 All Orders', 'allorders'),
        ('🔔 Order Group Config', 'ordernotifyconfig'),
        ('🔎 Order Details / Status', 'allorderinfo'),
        ('📊 Order statistics', 'orderstats'),
        ('📈 Update likes', 'updatelikes'),
        ('✅ Complete order', 'completeautolike'),
        ('🛑 Stop order', 'stopautolike'),
    ),
    'messages': (
        ('✉️ Set template', 'setmessage'),
        ('📝 Registration activation template', 'registrationtemplate'),
        ('📈 Like-update template', 'likeupdatetemplate'),
        ('📤 Send by UID', 'senduid'),
        ('↗️ Send and forward by UID', 'forwarduid'),
        ('🌈 Add emoji pack', 'addemojipack'),
        ('🎨 List emoji packs', 'listemojipacks'),
        ('💬 Direct message', 'send'),
        ('📣 Broadcast', 'broadcast'),
        ('⏰ Schedule message', 'schedule'),
        ('🗓️ Scheduled list', 'scheduled'),
        ('❌ Cancel scheduled', 'cancelschedule'),
    ),
    'channel': (
        ('📢 Set channel', 'setchannel'),
        ('ℹ️ Channel info', 'channelinfo'),
        ('🤖 Order Bot & Group', 'ordernotifyconfig'),
        ('🧪 Test posting', 'testchannel'),
        ('↪️ Forward message', 'forward'),
    ),
    'reports': (
        ('📊 Statistics', 'stats'),
        ('👥 Users', 'users'),
        ('🎫 Tickets', 'tickets'),
        ('📜 Broadcast history', 'history'),
        ('💾 Database backup', 'backup'),
        ('📥 Restore database', 'restoredb'),
        ('🛠️ Command list', 'adminhelp'),
    ),
    'pricing': (
        ('💰 Set package price', 'setprice'),
        ('📋 Price list', 'pricelist'),
        ('🗑️ Remove price', 'removeprice'),
        ('🧾 Customer requests', 'pendingorders'),
    ),
    'payments': (
        ('💳 Set UPI ID', 'setupi'),
        ('📸 Set payment QR', 'setscanner'),
        ('🏷 Add / Edit package price', 'addpackage'),
        ('📋 View all packages', 'shopprices'),
        ('🗑 Remove package', 'delpackage'),
        ('🧾 Pending payments', 'pendingpayments'),
        ('📊 Payment history', 'paymenthistory'),
        ('⚙️ Payment settings', 'paymentsettings'),
    ),
    'automation': (
        ('⚡ Automatic UID Update', 'automaticuidupdate'),
        ('💎 Save Emoji Pack', 'saveemojipack'),
    ),
}

OWNER_PANEL_COMMANDS = (
    ('➕ Add admin', 'addadmin'),
    ('➖ Remove admin', 'removeadmin'),
    ('👑 List admins', 'listadmins'),
    ('📥 Restore database', 'restoredb'),
)

ADMIN_PANEL_PROMPTS = {
    'unregisteruid': 'Send the Free Fire UID to unregister.',
    'uidinfo': 'Send the Free Fire UID to look up.',
    'setautolike': 'Send: FF_UID LIKES USER_TG_ID PLAYER_NAME',
    'updatelikes': 'Send: FF_UID MANUALLY_REPORTED_LIKES',
    'completeautolike': 'Send the UID for the order manually marked complete.',
    'stopautolike': 'Send the Free Fire UID whose active order should be stopped.',
    'orderstatus': 'Send the Free Fire UID to check.',
    'addemojipack': 'Send the Telegram custom-emoji pack link.',
    'senduid': 'Send the Free Fire UID whose saved template should be sent.',
    'forwarduid': 'Send the Free Fire UID whose saved template should be sent and forwarded.',
    'setchannel': 'Send a public channel link, or: CHANNEL_ID JOIN_LINK',
    'broadcast': 'First choose subscribers, all, channel, or both; then send any text or media message.',
    'send': 'Send: USER_TG_ID MESSAGE',
    'schedule': 'Send: subscribers|channel|both YYYY-MM-DDTHH:MM MESSAGE (local time)',
    'cancelschedule': 'Send the scheduled message ID to cancel.',
    'addadmin': 'Send the new admin’s numeric Telegram user ID.',
    'removeadmin': 'Send the database admin’s numeric Telegram user ID to remove.',
    'setprice': 'Send: DAYS PRICE_IN_RUPEES (example: 7 60 or 30 180).',
    'removeprice': 'Send the package duration in days to remove.',
    'setupi': 'Send the UPI ID to use for future payment requests.',
    'addpackage': 'Send: LIKES PRICE_IN_RUPEES (for example: 1500 75).',
    'setlikeprice': 'Send: LIKES PRICE_IN_RUPEES (shop price; duration /setprice stays unchanged).',
    'delpackage': 'Send the like quantity to remove from the shop.',
    'orderinfo': 'Send a shop Order ID such as PH-1234ABCD.',
    'setorderchatid': 'Send the Telegram Group or Channel Chat ID (e.g. -1001234567890 or @channel).',
    'setorderbottoken': 'Send the Telegram Bot Token for order notifications (or default/reset to use main bot).',
    'allorderinfo': 'Send an AutoLike order ID (AL-123) or a shop order ID (PH-1234ABCD).',
    'setorderstatus': 'Send: ORDER_ID STATUS (PENDING, PROCESSING, COMPLETED, or CANCELLED).',
    'automaticuidupdate': 'Send a Like Update message with Player, UID, Region, Before Likes, After Likes, and Likes Given.',
    'editorderinfo': 'Send only the numeric Free Fire UID to open its player profile.',
    'saveemojipack': '💎 Forward a Telegram message containing Premium Emojis to save to the Emoji Pack, or tap Done.',
}

ADMIN_PANEL_DIRECT_COMMANDS = {
    'adminhelp', 'registeruid', 'listemojipacks', 'setmessage', 'registrationtemplate',
    'likeupdatetemplate','allorders','channelinfo','ordernotifyconfig','testordernotify',
    'testchannel', 'stats', 'users', 'tickets', 'history', 'backup',
    'scheduled', 'listadmins', 'pricelist', 'pendingorders',
    'showupi', 'removeupi', 'setscanner', 'showscanner',
    'removescanner', 'pendingpayments',
    'shopprices','paymenthistory','paymentsettings','orders',
    'pending','orderstats','automaticuidupdate','restoredb',
}

ADMIN_PANEL_ACTIONS = {
    'orders': '📦 UID & Orders',
    'messages': '✉️ Messages & Emoji',
    'channel': '📢 Channel',
    'reports': '📊 Reports',
    'pricing': '💰 Pricing & Requests',
    'payments': '💳 PAYMENT & PRICING',
    'automation': '⚙️ AUTOMATION & DELIVERY',
}


def admin_keyboard(user_id):
    rows = [
        [InlineKeyboardButton(
            label, callback_data=f'admin:category:{category}',
            style=KeyboardButtonStyle.PRIMARY)]
        for category, label in ADMIN_PANEL_ACTIONS.items()
    ]
    if is_owner(user_id):
        rows.append([InlineKeyboardButton(
            '🔐 Admin permissions', callback_data='admin:category:owner',
            style=KeyboardButtonStyle.PRIMARY)])
    return InlineKeyboardMarkup(rows)


def admin_button_style(command):
    if command in {
            'removeadmin','unregisteruid','stopautolike','cancelschedule',
            'removeprice','removeupi','removescanner','delpackage'}:
        return KeyboardButtonStyle.DANGER
    if command in {
            'registeruid','setautolike','completeautolike','addadmin',
            'testchannel','setprice','setupi','setscanner','addpackage',
            'setlikeprice','restoredb','saveemojipack'}:
        return KeyboardButtonStyle.SUCCESS
    return KeyboardButtonStyle.PRIMARY


def admin_category_keyboard(category, user_id):
    if category == 'owner':
        commands = OWNER_PANEL_COMMANDS if is_owner(user_id) else ()
        title = '🔐 ADMIN PERMISSIONS'
    else:
        commands = ADMIN_PANEL_CATEGORIES.get(category, ())
        title = ADMIN_PANEL_ACTIONS.get(category,'ADMIN MENU')
    if category == 'automation':
        return title, automation_settings_keyboard()
    rows = [
        [
            InlineKeyboardButton(
                label,
                callback_data=f'admin:cmd:{command}',
                style=admin_button_style(command))
            for label, command in commands[index:index + 2]
        ]
        for index in range(0, len(commands), 2)
    ]
    rows.append([InlineKeyboardButton('⬅️ Main menu', callback_data='admin:menu')])
    return title, InlineKeyboardMarkup(rows)


def automation_settings_keyboard():
    auto_updates=command_enabled('automatic_uid_update')
    auto_delete=setting_enabled('admin_auto_delete')
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            '⚡ Start UID Update',
            callback_data='admin:cmd:automaticuidupdate',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '💎 Save Emoji Pack',
            callback_data='admin:cmd:saveemojipack',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '📦 All Orders',
            callback_data='admin:cmd:allorders',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '✏️ Edit Order Info',
            callback_data='admin:cmd:editorderinfo',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            f'🔄 Automatic UID Update Command: {"ON" if auto_updates else "OFF"}',
            callback_data='admin:automation:toggle:autodetect',
            style=KeyboardButtonStyle.SUCCESS if auto_updates else KeyboardButtonStyle.DANGER)],
        [InlineKeyboardButton(
            f'🗑 Admin Auto-Delete: {"ON" if auto_delete else "OFF"}',
            callback_data='admin:automation:toggle:autodelete',
            style=KeyboardButtonStyle.SUCCESS if auto_delete else KeyboardButtonStyle.DANGER)],
        [InlineKeyboardButton('⬅️ Main menu',callback_data='admin:menu')],
    ])


def automation_settings_text():
    auto_updates='ON' if command_enabled('automatic_uid_update') else 'OFF'
    auto_delete='ON' if setting_enabled('admin_auto_delete') else 'OFF'
    emoji_count=get_saved_emoji_pack_count()
    return (
        '⚙️ AUTOMATION & DELIVERY\n\n'
        f'Automatic UID Update command/detection: {auto_updates}\n'
        f'Admin-message auto-delete: {auto_delete}\n'
        f'💎 Saved Emoji Pack: {emoji_count} premium emoji(s)\n\n'
        '• Tap "💎 Save Emoji Pack" to forward messages and store custom emojis.\n'
        '• Chat Automation automatically uses these saved emojis in automatic replies.\n\n'
        'Auto-delete applies only to processed, non-command admin messages. '
        'Bot previews, replies, and messages needed to finish an admin workflow are kept.')


def admin_cancel_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton('Cancel', callback_data='admin:cancel', style=KeyboardButtonStyle.DANGER),
        InlineKeyboardButton('Back to panel', callback_data='admin:menu', style=KeyboardButtonStyle.PRIMARY),
    ]])


def broadcast_target_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '👥 All users', callback_data='admin:broadcast:target:all',
                style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton(
                '🔔 Subscribers', callback_data='admin:broadcast:target:subscribers',
                style=KeyboardButtonStyle.PRIMARY),
        ],
        [
            InlineKeyboardButton(
                '📢 Channel', callback_data='admin:broadcast:target:channel',
                style=KeyboardButtonStyle.PRIMARY),
            InlineKeyboardButton(
                '🌐 Both', callback_data='admin:broadcast:target:both',
                style=KeyboardButtonStyle.PRIMARY),
        ],
        [InlineKeyboardButton(
            '❌ Cancel', callback_data='admin:cancel',
            style=KeyboardButtonStyle.DANGER)],
    ])


def normalize_broadcast_target(value):
    target=' '.join((value or '').casefold().split())
    aliases={
        'all':'all','user':'all','users':'all','all user':'all','all users':'all',
        'everyone':'all','everybody':'all','sabko':'all','sab ko':'all','sabhi':'all',
        'subscriber':'subscribers','subscribers':'subscribers','sub':'subscribers',
        'channel':'channel','channels':'channel',
        'both':'both','channel and subscribers':'both','subscribers and channel':'both',
    }
    return aliases.get(target)


def admin_result_keyboard(context):
    category=context.user_data.get('admin_panel_category','main')
    if category in ADMIN_PANEL_CATEGORIES or category=='owner':
        back=InlineKeyboardButton(
            '⬅️ Back',
            callback_data=f'admin:category:{category}',
            style=KeyboardButtonStyle.PRIMARY)
    else:
        back=InlineKeyboardButton(
            '⬅️ Back to panel', callback_data='admin:menu',
            style=KeyboardButtonStyle.PRIMARY)
    return InlineKeyboardMarkup([[
        back,
        InlineKeyboardButton(
            '🏠 Main Menu', callback_data='admin:menu',
            style=KeyboardButtonStyle.PRIMARY),
    ]])


async def edit_admin_panel(context,text,**kwargs):
    chat_id=context.user_data.get('admin_panel_chat_id')
    message_id=context.user_data.get('admin_panel_message_id')
    if chat_id is None or message_id is None:
        raise RuntimeError('Admin panel message is not initialized.')
    if 'reply_markup' not in kwargs:
        user_id=context.user_data.get('admin_panel_user_id')
        if user_id is not None:
            kwargs['reply_markup']=admin_result_keyboard(context)
    try:
        return await context.bot.edit_message_text(
            chat_id=chat_id,message_id=message_id,text=text,**kwargs)
    except BadRequest as e:
        if 'message is not modified' not in str(e).lower():
            raise
        if 'reply_markup' in kwargs:
            try:
                return await context.bot.edit_message_reply_markup(
                    chat_id=chat_id,message_id=message_id,
                    reply_markup=kwargs['reply_markup'])
            except BadRequest as markup_error:
                if 'message is not modified' not in str(markup_error).lower():
                    raise
        return None


async def show_admin_panel(update,context,text):
    chat_id=update.effective_message.chat_id
    context.user_data['admin_panel_user_id']=update.effective_user.id
    keyboard=admin_keyboard(update.effective_user.id)
    if context.user_data.get('admin_panel_chat_id')==chat_id and context.user_data.get('admin_panel_message_id'):
        try:
            await edit_admin_panel(context,text,reply_markup=keyboard)
        except BadRequest as e:
            if 'message to edit not found' not in str(e).lower():
                raise
        else:
            context.user_data['admin_panel_category']='main'
            return
    message=await update.effective_message.reply_text(text,reply_markup=keyboard)
    context.user_data['admin_panel_chat_id']=message.chat_id
    context.user_data['admin_panel_message_id']=message.message_id
    context.user_data['admin_panel_category']='main'


def clear_admin_flow(context):
    for key in (
            'pending_admin_command','awaiting_forward','awaiting_template',
            'awaiting_broadcast_target','awaiting_broadcast_message',
            'broadcast_target','broadcast_flow_last_message_id','reply_ticket',
            'awaiting_payment_qr_upload','registration_wizard',
            'registration_wizard_step','registration_wizard_editing',
            'awaiting_managed_template','managed_template_draft',
            'managed_template_draft_type','awaiting_like_success_report',
            'awaiting_emoji_pack_forward','confirm_database_reset',
            'awaiting_order_info_uid','awaiting_order_info_edit',
            'order_info_edit_uid',
            'awaiting_order_search','awaiting_order_custom_msg','awaiting_order_chat_id','awaiting_order_bot_token'):
        context.user_data.pop(key,None)


def database_restore_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            '📥 View / download current database',
            callback_data='admin:database:view',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '🗑️ Remove database and create a new one',
            callback_data='admin:database:reset',
            style=KeyboardButtonStyle.DANGER)],
        [InlineKeyboardButton(
            '⬅️ Back to panel',callback_data='admin:menu',
            style=KeyboardButtonStyle.PRIMARY)],
    ])


def database_reset_confirmation_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            '🗑️ YES, DELETE AND RECREATE',
            callback_data='admin:database:reset:confirm',
            style=KeyboardButtonStyle.DANGER)],
        [InlineKeyboardButton(
            'Cancel',callback_data='admin:database:menu',
            style=KeyboardButtonStyle.PRIMARY)],
    ])


async def handle_admin_panel_callback(q, context):
    action = q.data.removeprefix('admin:')
    if action in ('cancel','menu') or action.startswith(('category:','cmd:')):
        clear_admin_flow(context)
    if action == 'cancel':
        category=context.user_data.get('admin_panel_category','main')
        text,keyboard=admin_category_keyboard(category,q.from_user.id) if category!='main' else ('👑 PHANTOM ADMIN DASHBOARD\nChoose a section below.',admin_keyboard(q.from_user.id))
        await edit_admin_panel(context,'Cancelled.\n\n'+text,reply_markup=keyboard)
        return
    if action == 'menu':
        context.user_data['admin_panel_category']='main'
        await edit_admin_panel(
            context,'👑 PHANTOM ADMIN DASHBOARD\nChoose a section below.',
            reply_markup=admin_keyboard(q.from_user.id))
        return
    if action.startswith('category:'):
        category = action.removeprefix('category:')
        if category == 'owner' and not is_owner(q.from_user.id):
            await edit_admin_panel(context,'⛔ Only the original owner can manage administrators.')
            return
        if category not in ADMIN_PANEL_CATEGORIES and category != 'owner':
            await edit_admin_panel(context,'Unknown admin panel section.')
            return
        context.user_data['admin_panel_category']=category
        title, keyboard = admin_category_keyboard(category, q.from_user.id)
        if category=='automation':
            title=automation_settings_text()
        await edit_admin_panel(context,title, reply_markup=keyboard)
        return
    if action.startswith('database:'):
        if not is_owner(q.from_user.id):
            context.user_data.pop('confirm_database_reset',None)
            await edit_admin_panel(context,'⛔ Only the original owner can manage the database.')
            return
        if action=='database:menu':
            context.user_data.pop('confirm_database_reset',None)
            await edit_admin_panel(
                context,database_restore_menu_text(),
                reply_markup=database_restore_keyboard())
        elif action=='database:view':
            context.user_data.pop('confirm_database_reset',None)
            if not Path(DB_NAME).is_file():
                await edit_admin_panel(
                    context,'Database not found yet. Start the bot first.',
                    reply_markup=database_restore_keyboard())
                return
            try:
                await send_database_copy(q,context)
            except (OSError,sqlite3.Error,TelegramError):
                log.exception('Could not send current database to its owner')
                await edit_admin_panel(
                    context,
                    '❌ Could not send the database file. Start a private chat with the bot and try again.',
                    reply_markup=database_restore_keyboard())
            else:
                await edit_admin_panel(
                    context,
                    '✅ A copy of the current database was sent to your private bot chat. '
                    'Open it with a SQLite viewer.',
                    reply_markup=database_restore_keyboard())
        elif action=='database:reset':
            context.user_data['confirm_database_reset']=True
            await edit_admin_panel(
                context,
                '⚠️ This permanently removes the current database contents and creates a fresh database. '
                'Orders, users, and saved records will be lost. Download a copy first if you may need it. '
                'Bot defaults and configured admins/settings may be initialized again.\n\n'
                'Are you sure you want to continue?',
                reply_markup=database_reset_confirmation_keyboard())
        elif action=='database:reset:confirm':
            if not context.user_data.pop('confirm_database_reset',False):
                await edit_admin_panel(
                    context,'Reset confirmation expired. Open Restore database and confirm again.',
                    reply_markup=database_restore_keyboard())
                return
            try:
                recreate_database()
            except (OSError,sqlite3.Error,RuntimeError):
                log.exception('Could not recreate the database')
                await edit_admin_panel(
                    context,
                    '❌ The database could not be recreated. The existing database was left in place.',
                    reply_markup=database_restore_keyboard())
            else:
                await edit_admin_panel(
                    context,
                    '✅ The database was reset and recreated. Existing orders, users, and records were removed.',
                    reply_markup=database_restore_keyboard())
        else:
            await edit_admin_panel(
                context,'Unknown database action.',
                reply_markup=database_restore_keyboard())
        return
    if action.startswith('automation:toggle:'):
        setting_name=action.removeprefix('automation:toggle:')
        if setting_name=='autodetect':
            set_command_enabled(
                'automatic_uid_update',
                not command_enabled('automatic_uid_update'),
                q.from_user.id)
        elif setting_name=='autodelete':
            set_setting(
                'admin_auto_delete',
                not setting_enabled('admin_auto_delete'))
        else:
            await edit_admin_panel(context,'Unknown automation setting.')
            return
        context.user_data['admin_panel_category']='automation'
        await edit_admin_panel(
            context,automation_settings_text(),
            reply_markup=automation_settings_keyboard())
        return
    if action.startswith('broadcast:target:'):
        target=normalize_broadcast_target(
            action.removeprefix('broadcast:target:'))
        if target is None:
            await edit_admin_panel(
                context,'Unknown broadcast target. Choose one of the buttons below.',
                reply_markup=broadcast_target_keyboard())
            return
        context.user_data.pop('awaiting_broadcast_target',None)
        context.user_data['broadcast_target']=target
        context.user_data['awaiting_broadcast_message']=True
        await edit_admin_panel(
            context,
            f'Now send any text, photo, video, document, sticker, or other Telegram message to broadcast to {target}.',
            reply_markup=admin_cancel_keyboard())
        return
    if action.startswith('registration:'):
        await handle_registration_callback(action,q,context)
        return
    if action.startswith('template:'):
        await handle_template_admin_callback(action,q,context)
        return
    if action.startswith('orders:'):
        await handle_all_orders_callback(action,q,context)
        return
    if action.startswith('orderedit:'):
        await handle_player_profile_edit_callback(action, q, context)
        return
    if action.startswith('ordernotify:'):
        sub = action.removeprefix('ordernotify:')
        if sub == 'toggle':
            set_setting('order_notify_enabled', '0' if order_notify_enabled() else '1')
            await order_notify_config_menu(q, context)
            return
        elif sub == 'resettoken':
            set_setting('order_notify_bot_token', '')
            await order_notify_config_menu(q, context)
            return
    if action == 'emoji_pack:done':
        context.user_data.pop('awaiting_emoji_pack_forward', None)
        total = get_saved_emoji_pack_count()
        text = (
            '✅ *Emoji Pack Saved Successfully!*\n\n'
            f'💎 Total Premium Emojis stored: *{total}*\n\n'
            'These emojis will now be used automatically by Chat Automation when sending automatic replies.'
        )
        if context.user_data.get('admin_panel_message_id'):
            await edit_admin_panel(
                context,
                text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('💎 Add more emojis', callback_data='admin:cmd:saveemojipack', style=KeyboardButtonStyle.SUCCESS)],
                    [InlineKeyboardButton('⚙️ Automation menu', callback_data='admin:category:automation', style=KeyboardButtonStyle.PRIMARY)],
                    [InlineKeyboardButton('⬅️ Main menu', callback_data='admin:menu', style=KeyboardButtonStyle.PRIMARY)],
                ])
            )
        else:
            await q.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
        return
    if not action.startswith('cmd:'):
        await edit_admin_panel(context,'Unknown admin panel action.')
        return

    command = action.removeprefix('cmd:')
    if command not in ADMIN_COMMAND_HANDLERS:
        await edit_admin_panel(context,'This command is not available in the admin panel.')
        return
    if command in ('addadmin','removeadmin','listadmins') and not is_owner(q.from_user.id):
        await edit_admin_panel(context,'⛔ Only the original owner can manage administrators.')
        return
    if command == 'restoredb' and not is_owner(q.from_user.id):
        await edit_admin_panel(context,'⛔ Only the owner can restore the database.')
        return
    if command == 'forward':
        context.user_data['awaiting_forward'] = True
        await edit_admin_panel(
            context,
            'Reply to the source message with any text to forward it to the configured channel.',
            reply_markup=admin_cancel_keyboard())
    elif command == 'broadcast':
        context.user_data['awaiting_broadcast_target']=True
        await edit_admin_panel(
            context,
            'Choose who should receive the next message:',
            reply_markup=broadcast_target_keyboard())
    elif command == 'saveemojipack':
        context.user_data['awaiting_emoji_pack_forward'] = True
        total = get_saved_emoji_pack_count()
        text = (
            '💎 *SAVE EMOJI PACK*\n\n'
            'Please forward any Telegram message containing Premium / Custom Emojis here (or send messages with custom emojis).\n\n'
            f'• Current saved emojis: *{total}*\n'
            '• You can forward multiple messages in a row.\n'
            '• Duplicates will be skipped automatically.\n'
            '• Previously saved emojis will never be deleted.\n\n'
            'Tap *✅ Done* below when you are finished.'
        )
        await edit_admin_panel(
            context,
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton('✅ Done', callback_data='admin:emoji_pack:done', style=KeyboardButtonStyle.SUCCESS)],
                [InlineKeyboardButton('⬅️ Back to Automation', callback_data='admin:category:automation', style=KeyboardButtonStyle.PRIMARY)],
            ])
        )
    elif command in ADMIN_PANEL_DIRECT_COMMANDS:
        panel_message=AdminPanelMessageProxy(context,q.message)
        panel_update = SimpleNamespace(
            message=panel_message,
            effective_message=panel_message,
            effective_user=q.from_user,
            effective_chat=q.message.chat,
            callback_query=None)
        await ADMIN_COMMAND_HANDLERS[command](
            panel_update, AdminContextProxy(context, []))
    else:
        context.user_data['pending_admin_command'] = command
        await edit_admin_panel(
            context,
            ADMIN_PANEL_PROMPTS[command],
            reply_markup=admin_cancel_keyboard())

@admin_only
async def register_uid(update,context):
    initial={}
    args=context.args
    if args:
        if (len(args)<3 or not args[0].isascii() or not args[0].isdigit()
                or not 6<=len(args[0])<=20):
            return await update.effective_message.reply_text(
                'Use /registeruid without arguments to start registration. '
                'Legacy format: /registeruid FF_UID USER_TG_ID PLAYER_NAME.')
        if (not args[1].isascii() or not args[1].isdigit()
                or not 0<int(args[1])<=MAX_SQLITE_INT):
            return await update.effective_message.reply_text(
                'Telegram User ID must be a positive number.')
        if not ' '.join(args[2:]).strip() or len(' '.join(args[2:]))>64:
            return await update.effective_message.reply_text(
                'FF Name must be between 1 and 64 characters.')
        initial={
            'ff_uid':args[0],
            'user_id':int(args[1]),
            'player_name':' '.join(args[2:]),
        }
    await start_registration_wizard(update.effective_message,context,initial)


REGISTRATION_FIELDS=(
    'region','ff_uid','target_likes','user_id','player_name','ff_level')
REGISTRATION_FIELD_PROMPTS={
    'region':'🌐 Enter the Free Fire region (for example: IND).',
    'ff_uid':'🆔 Enter the numeric Free Fire UID.',
    'target_likes':'❤️ Enter the targeted likes as a positive number.',
    'user_id':'👤 Enter the customer Telegram User ID.',
    'player_name':'🎮 Enter the Free Fire player name.',
    'ff_level':'🎚️ Enter the Free Fire level as a positive number.',
}
REGISTRATION_FIELD_LABELS={
    'region':'Region',
    'ff_uid':'FF UID',
    'target_likes':'Targeted Likes',
    'user_id':'Telegram User ID',
    'player_name':'FF Name',
    'ff_level':'FF Level',
}


def registration_next_field(values):
    return next((field for field in REGISTRATION_FIELDS if field not in values),None)


async def start_registration_wizard(message,context,initial=None):
    context.user_data['registration_wizard']=dict(initial or {})
    context.user_data.pop('registration_wizard_editing',None)
    field=registration_next_field(context.user_data['registration_wizard'])
    if field is None:
        return await show_registration_confirmation(message,context)
    context.user_data['registration_wizard_step']=field
    await message.reply_text(
        REGISTRATION_FIELD_PROMPTS[field],reply_markup=admin_cancel_keyboard())


def registration_summary(values):
    return (
        '🔰 PHANTOM AUTOLIKE REGISTRATION\n\n'
        f"🌐 Region: {values['region']}\n"
        f"🆔 FF UID: {values['ff_uid']}\n"
        f"❤️ Targeted Likes: {values['target_likes']:,}\n"
        f"👤 Customer: {values['player_name']}\n"
        f"🎚️ FF Level: {values['ff_level']}\n\n"
        'Review the registration details.'
    )


def registration_confirmation_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            '✅ Confirm',callback_data='admin:registration:confirm',
            style=KeyboardButtonStyle.SUCCESS),
        InlineKeyboardButton(
            '✏️ Edit',callback_data='admin:registration:edit',
            style=KeyboardButtonStyle.PRIMARY),
        InlineKeyboardButton(
            '❌ Cancel',callback_data='admin:registration:cancel',
            style=KeyboardButtonStyle.DANGER),
    ]])


async def show_registration_confirmation(message,context):
    text=registration_summary(context.user_data['registration_wizard'])
    keyboard=registration_confirmation_keyboard()
    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context,text,reply_markup=keyboard)
    else:
        await message.reply_text(text,reply_markup=keyboard)


async def handle_registration_wizard_message(update,context):
    values=context.user_data.get('registration_wizard')
    if not isinstance(values,dict):
        context.user_data.pop('registration_wizard',None)
        context.user_data.pop('registration_wizard_step',None)
        return
    message=update.effective_message
    reply=(
        AdminPanelMessageProxy(context,message)
        if context.user_data.get('admin_panel_message_id') else message)
    raw=(message.text or '').strip() if message else ''
    field=context.user_data.get('registration_wizard_step')
    if field not in REGISTRATION_FIELDS:
        context.user_data.pop('registration_wizard_step',None)
        return await show_registration_confirmation(reply,context)
    value=raw
    if field=='region':
        if not value or len(value)>32 or any(ch.isspace() for ch in value):
            return await reply.reply_text(
                'Enter a region code up to 32 characters without spaces.',
                reply_markup=admin_cancel_keyboard())
    elif field=='ff_uid':
        if not value.isascii() or not value.isdigit() or not 6<=len(value)<=20:
            return await reply.reply_text(
                'FF UID must contain 6–20 digits.',
                reply_markup=admin_cancel_keyboard())
    elif field=='target_likes':
        if not value.isascii() or not value.isdigit() or not 0<int(value)<=MAX_SQLITE_INT:
            return await reply.reply_text(
                'Targeted Likes must be a positive whole number.',
                reply_markup=admin_cancel_keyboard())
        value=int(value)
    elif field=='user_id':
        if not value.isascii() or not value.isdigit() or not 0<int(value)<=MAX_SQLITE_INT:
            return await reply.reply_text(
                'Telegram User ID must be a positive whole number.',
                reply_markup=admin_cancel_keyboard())
        value=int(value)
    elif field=='player_name':
        if not value or len(value)>64:
            return await reply.reply_text(
                'FF Name must be between 1 and 64 characters.',
                reply_markup=admin_cancel_keyboard())
    elif field=='ff_level':
        if not value.isascii() or not value.isdigit() or not 0<int(value)<=1000:
            return await reply.reply_text(
                'FF Level must be between 1 and 1000.',
                reply_markup=admin_cancel_keyboard())
        value=int(value)
    values[field]=value
    if context.user_data.pop('registration_wizard_editing',False):
        context.user_data.pop('registration_wizard_step',None)
        return await show_registration_confirmation(reply,context)
    next_field=registration_next_field(values)
    if next_field:
        context.user_data['registration_wizard_step']=next_field
        return await reply.reply_text(
            REGISTRATION_FIELD_PROMPTS[next_field],
            reply_markup=admin_cancel_keyboard())
    context.user_data.pop('registration_wizard_step',None)
    await show_registration_confirmation(reply,context)


def registration_edit_keyboard():
    buttons=[
        [
            InlineKeyboardButton(
                REGISTRATION_FIELD_LABELS[field],
                callback_data=f'admin:registration:field:{field}',
                style=KeyboardButtonStyle.PRIMARY)
        ]
        for field in REGISTRATION_FIELDS
    ]
    buttons.append([
        InlineKeyboardButton(
            '⬅️ Back to confirmation',
            callback_data='admin:registration:summary',
            style=KeyboardButtonStyle.SUCCESS)
    ])
    return InlineKeyboardMarkup(buttons)


async def confirm_uid_registration(q,context):
    values=context.user_data.get('registration_wizard')
    if not isinstance(values,dict) or registration_next_field(values):
        return await edit_admin_panel(
            context,'Registration details are incomplete.',
            reply_markup=admin_result_keyboard(context))
    timestamp=now()
    with db() as c:
        c.execute(
            'INSERT INTO ff_accounts(ff_uid,user_id,player_name,created_at,region,ff_level) '
            'VALUES(?,?,?,?,?,?) ON CONFLICT(ff_uid) DO UPDATE SET '
            'user_id=excluded.user_id,player_name=excluded.player_name,'
            'created_at=excluded.created_at,region=excluded.region,ff_level=excluded.ff_level',
            (values['ff_uid'],values['user_id'],values['player_name'],timestamp,
             values['region'],values['ff_level']))
        order=c.execute(
            'INSERT INTO autolike_orders('
            'ff_uid,user_id,player_name,target_likes,manual_likes,status,created_at,'
            'payment_status,region,ff_level) '
            "VALUES(?,?,?, ?,0,'pending',?,'not_required',?,?)",
            (values['ff_uid'],values['user_id'],values['player_name'],
             values['target_likes'],timestamp,values['region'],values['ff_level']))
        c.execute(
            'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
            'VALUES(?,?,?,?,?)',
            (order.lastrowid,'registered_with_autolike',
             f"Target: {values['target_likes']}; region: {values['region']}; "
             f"level: {values['ff_level']}",q.from_user.id,timestamp))
    template=setting(
        'registration_template_active',DEFAULT_REGISTRATION_TEMPLATE)
    activation=render_template(template,{
        'player_name':values['player_name'],
        'ff_uid':values['ff_uid'],
        'region':values['region'],
        'target_likes':f"{values['target_likes']:,}",
        'ff_level':str(values['ff_level']),
    })
    try:
        await context.bot.send_message(values['user_id'],activation)
        activation_result='Customer activation message sent.'
    except TelegramError:
        log.exception('Could not send activation message for FF UID %s',values['ff_uid'])
        activation_result='Registration saved, but Telegram could not deliver the activation message.'
    context.user_data.pop('registration_wizard',None)
    context.user_data.pop('registration_wizard_step',None)
    context.user_data.pop('registration_wizard_editing',None)
    await q.edit_message_text(
        '✅ UID registered and AutoLike order created.\n'
        f"🎮 Player: {values['player_name']}\n"
        f"🆔 FF UID: {values['ff_uid']}\n"
        f"❤️ Target: {values['target_likes']:,} likes\n"
        f'📨 {activation_result}',
        reply_markup=admin_result_keyboard(context))


async def handle_registration_callback(action,q,context):
    values=context.user_data.get('registration_wizard')
    if action=='registration:cancel':
        context.user_data.pop('registration_wizard',None)
        context.user_data.pop('registration_wizard_step',None)
        context.user_data.pop('registration_wizard_editing',None)
        await q.edit_message_text(
            'UID registration cancelled.',reply_markup=admin_result_keyboard(context))
    elif action=='registration:edit':
        if not isinstance(values,dict):
            return await edit_admin_panel(
                context,'Registration session expired.',
                reply_markup=admin_result_keyboard(context))
        await q.edit_message_text(
            'Choose a field to edit:',reply_markup=registration_edit_keyboard())
    elif action=='registration:summary':
        if not isinstance(values,dict):
            return await edit_admin_panel(
                context,'Registration session expired.',
                reply_markup=admin_result_keyboard(context))
        await edit_admin_panel(
            context,registration_summary(values),
            reply_markup=registration_confirmation_keyboard())
    elif action.startswith('registration:field:'):
        field=action.rsplit(':',1)[1]
        if not isinstance(values,dict) or field not in REGISTRATION_FIELDS:
            return await edit_admin_panel(
                context,'Invalid registration field.',
                reply_markup=admin_result_keyboard(context))
        context.user_data['registration_wizard_step']=field
        context.user_data['registration_wizard_editing']=True
        await q.edit_message_text(
            REGISTRATION_FIELD_PROMPTS[field],
            reply_markup=admin_cancel_keyboard())
    elif action=='registration:confirm':
        await confirm_uid_registration(q,context)


TEMPLATE_CONFIG={
    'registration':{
        'label':'Registration Activation',
        'original':'registration_template_original',
        'active':'registration_template_active',
        'sample':{
            'player_name':'Example Player','ff_uid':'1234567890',
            'region':'IND','target_likes':'2,500','ff_level':'65',
        },
    },
    'likeupdate':{
        'label':'AutoLike Update',
        'original':'like_update_template_original',
        'active':'like_update_template_active',
        'sample':{
            'player_name':'Example Player','ff_uid':'1234567890',
            'region':'IND','ff_level':'65',
            'before_likes':'1,500','after_likes':'2,500',
            'likes_given':'1,000','total_likes_given':'1,000',
            'target_likes':'5,000',
            'progress':'20','remaining':'4,000',
        },
    },
}


def render_template(template,values):
    return re.sub(
        r'\{([a-z_]+)\}',
        lambda match:str(values.get(match.group(1),match.group(0))),
        template or '')


def template_controls_keyboard(template_type):
    rows=[
        [InlineKeyboardButton(
            '📄 View Original Template',
            callback_data=f'admin:template:{template_type}:original',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '✏️ Edit Active Template',
            callback_data=f'admin:template:{template_type}:edit',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '👁 Preview Template',
            callback_data=f'admin:template:{template_type}:preview',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '💾 Save Template',
            callback_data=f'admin:template:{template_type}:save',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '🔄 Reset to Original',
            callback_data=f'admin:template:{template_type}:reset',
            style=KeyboardButtonStyle.DANGER)],
        [InlineKeyboardButton(
            '⬅️ Back to Messages',
            callback_data='admin:category:messages',
            style=KeyboardButtonStyle.PRIMARY)],
    ]
    return InlineKeyboardMarkup(rows)


async def show_template_admin_menu(message,context,template_type):
    config=TEMPLATE_CONFIG[template_type]
    text=(
        f"📝 {config['label']} Template\n\n"
        'Edit creates an unsaved draft. Preview it, then use Save Template to '
        'make it active. Reset restores the immutable original.')
    await message.reply_text(
        text,reply_markup=template_controls_keyboard(template_type))


@admin_only
async def registration_template_menu(update,context):
    await show_template_admin_menu(
        update.effective_message,context,'registration')


@admin_only
async def like_update_template_menu(update,context):
    await show_template_admin_menu(
        update.effective_message,context,'likeupdate')


async def handle_template_admin_callback(action,q,context):
    parts=action.split(':')
    if len(parts)!=3 or parts[1] not in TEMPLATE_CONFIG:
        return await edit_admin_panel(
            context,'Invalid template action.',
            reply_markup=admin_result_keyboard(context))
    template_type,operation=parts[1],parts[2]
    config=TEMPLATE_CONFIG[template_type]
    keyboard=template_controls_keyboard(template_type)
    if operation=='original':
        body=setting(config['original'])
        return await edit_admin_panel(
            context,f"📄 ORIGINAL {config['label'].upper()} TEMPLATE\n\n{body}",
            reply_markup=keyboard)
    if operation=='edit':
        if context.user_data.get('managed_template_draft_type')!=template_type:
            context.user_data['managed_template_draft']=setting(config['active'])
        context.user_data['awaiting_managed_template']=template_type
        context.user_data['managed_template_draft_type']=template_type
        return await edit_admin_panel(
            context,
            f"Send the full new {config['label']} template as a text message. "
            'It will remain a draft until you press Save Template.',
            reply_markup=admin_cancel_keyboard())
    if operation=='preview':
        draft=context.user_data.get('managed_template_draft')
        template=(
            draft if context.user_data.get('managed_template_draft_type')==template_type
            and draft is not None else setting(config['active']))
        preview=render_template(template,config['sample'])
        return await edit_admin_panel(
            context,f"👁 {config['label'].upper()} TEMPLATE PREVIEW\n\n{preview}",
            reply_markup=keyboard)
    if operation=='save':
        draft=context.user_data.get('managed_template_draft')
        if (context.user_data.get('managed_template_draft_type')!=template_type
                or draft is None):
            return await edit_admin_panel(
                context,'No unsaved draft for this template.',
                reply_markup=keyboard)
        set_setting(config['active'],draft)
        context.user_data.pop('managed_template_draft',None)
        context.user_data.pop('managed_template_draft_type',None)
        context.user_data.pop('awaiting_managed_template',None)
        return await edit_admin_panel(
            context,f"✅ {config['label']} active template saved.",
            reply_markup=keyboard)
    if operation=='reset':
        set_setting(config['active'],setting(config['original']))
        if context.user_data.get('managed_template_draft_type')==template_type:
            context.user_data.pop('managed_template_draft',None)
            context.user_data.pop('managed_template_draft_type',None)
            context.user_data.pop('awaiting_managed_template',None)
        return await edit_admin_panel(
            context,f"✅ {config['label']} active template reset to original.",
            reply_markup=keyboard)
    await edit_admin_panel(
        context,'Unknown template action.',reply_markup=keyboard)


async def handle_managed_template_message(update,context):
    template_type=context.user_data.get('awaiting_managed_template')
    config=TEMPLATE_CONFIG.get(template_type)
    message=update.effective_message
    content=(message.text or '').strip() if message else ''
    reply=(
        AdminPanelMessageProxy(context,message)
        if context.user_data.get('admin_panel_message_id') else message)
    if not config:
        context.user_data.pop('awaiting_managed_template',None)
        return await reply.reply_text('Template edit session expired.')
    if not content or len(content)>3500:
        return await reply.reply_text(
            'Template must contain text and be no longer than 3,500 characters.')
    context.user_data['managed_template_draft']=content
    context.user_data['managed_template_draft_type']=template_type
    context.user_data.pop('awaiting_managed_template',None)
    await reply.reply_text(
        f"✅ {config['label']} template draft recorded. It is not active yet; "
        'preview it or press Save Template.',
        reply_markup=template_controls_keyboard(template_type))

@admin_only
async def unregister_uid(update,context):
    if len(context.args)!=1: return await update.message.reply_text('Usage: /unregisteruid FF_UID')
    if not context.args[0].isdigit(): return await update.message.reply_text('FF_UID must be numeric.')
    with db() as c: cur=c.execute('DELETE FROM ff_accounts WHERE ff_uid=?',(context.args[0],))
    await update.message.reply_text('✅ UID registration removed.' if cur.rowcount else 'UID not found.')

@admin_only
async def uid_info(update,context):
    if len(context.args)!=1: return await update.message.reply_text('Usage: /uidinfo FF_UID')
    if not context.args[0].isdigit(): return await update.message.reply_text('FF_UID must be numeric.')
    r=registered_user(context.args[0])
    if not r: return await update.message.reply_text('UID is not registered.')
    await update.message.reply_text(f"UID: {r['ff_uid']}\nOwner Telegram ID: {r['user_id']}\nPlayer: {r['player_name'] or 'Not set'}")


@admin_only
async def set_price(update,context):
    if len(context.args)!=2 or not context.args[0].isdigit() or len(context.args[0])>4:
        return await update.message.reply_text('Usage: /setprice DAYS PRICE_IN_RUPEES (example: /setprice 30 180)')
    days=int(context.args[0])
    price_minor=parse_price_minor(context.args[1])
    if days<=0 or days>3650:
        return await update.message.reply_text('DAYS must be between 1 and 3650.')
    if price_minor is None or price_minor<=0:
        return await update.message.reply_text('Price must be a positive rupee amount with at most 2 decimal places.')
    with db() as c:
        c.execute(
            'INSERT INTO duration_package_prices(days,price_minor,updated_by,updated_at) VALUES(?,?,?,?) '
            'ON CONFLICT(days) DO UPDATE SET price_minor=excluded.price_minor,updated_by=excluded.updated_by,updated_at=excluded.updated_at',
            (days,price_minor,update.effective_user.id,now()))
    await update.message.reply_text(
        f'✅ Price set: {days} days · 220 likes/day = {format_price_minor(price_minor)}.')


@admin_only
async def remove_price(update,context):
    if len(context.args)!=1 or not context.args[0].isdigit() or len(context.args[0])>19 or int(context.args[0])<=0:
        return await update.message.reply_text('Usage: /removeprice DAYS')
    days=int(context.args[0])
    with db() as c:
        cur=c.execute('DELETE FROM duration_package_prices WHERE days=?',(days,))
    await update.message.reply_text(
        f'✅ Removed the {days}-day package.' if cur.rowcount
        else f'No price package exists for {days} days.')


@admin_only
async def set_like_price(update,context):
    if len(context.args)!=2 or not context.args[0].isascii() or not context.args[0].isdigit():
        return await update.effective_message.reply_text(
            'Usage: /setlikeprice LIKES PRICE_IN_RUPEES')
    likes=int(context.args[0])
    price_minor=parse_price_minor(context.args[1])
    if likes<=0 or likes>MAX_SQLITE_INT:
        return await update.effective_message.reply_text('LIKES must be a positive whole number.')
    if price_minor is None or price_minor<=0:
        return await update.effective_message.reply_text(
            'Price must be a positive amount with at most 2 decimal places.')
    with db() as c:
        c.execute(
            'INSERT INTO shop_prices(likes,price_minor,active,updated_by,updated_at) '
            'VALUES(?,?,1,?,?) ON CONFLICT(likes) DO UPDATE SET '
            'price_minor=excluded.price_minor,active=1,updated_by=excluded.updated_by,'
            'updated_at=excluded.updated_at',
            (likes,price_minor,update.effective_user.id,now()))
    await update.effective_message.reply_text(
        '✅ PACKAGE UPDATED\n\n'
        f'❤️ Likes: {likes:,}\n💰 Price: {format_price_minor(price_minor)}')


@admin_only
async def add_package(update,context):
    return await set_like_price(update,context)


@admin_only
async def delete_package(update,context):
    if (
        len(context.args)!=1
        or not context.args[0].isascii()
        or not context.args[0].isdigit()
        or int(context.args[0])<=0
        or int(context.args[0])>MAX_SQLITE_INT
    ):
        return await update.effective_message.reply_text('Usage: /delpackage LIKES')
    likes=int(context.args[0])
    with db() as c:
        cur=c.execute('DELETE FROM shop_prices WHERE likes=?',(likes,))
    await update.effective_message.reply_text(
        f'✅ Removed {likes:,} likes from the shop.'
        if cur.rowcount else 'That shop package does not exist.')


@admin_only
async def shop_prices(update,context):
    await update.effective_message.reply_text(shop_price_list_text())


@admin_only
async def payment_settings(update,context):
    upi_id=setting('upi_id').strip()
    qr_configured=bool(setting('payment_qr_file_id').strip())
    qr_mode = "Custom scanner image" if qr_configured else ("Auto-generated dynamic QR (Active)" if upi_id else "Not configured")
    upi_line = f'🏦 <b>UPI ID:</b> <code>{html.escape(upi_id)}</code>\n' if upi_id else '🏦 <b>UPI ID:</b> Not configured\n'
    await update.effective_message.reply_text(
        '🔰 <b>PHANTOM PAYMENT CONTROL PANEL</b>\n\n'
        f'{upi_line}'
        f'📸 <b>Payment QR:</b> {qr_mode}\n\n'
        'Orders will automatically display the QR code and copyable UPI ID. '
        'Use /setupi to change the UPI ID and /setscanner to upload an optional custom QR image.',
        parse_mode=ParseMode.HTML)


@admin_only
async def shop_orders(update,context):
    with db() as c:
        rows=c.execute(
            'SELECT order_id,user_id,ff_uid,likes,price_minor,status,created_at '
            'FROM shop_orders ORDER BY created_at DESC LIMIT 10').fetchall()
    if not rows:
        return await update.effective_message.reply_text('No shop orders have been placed.')
    text='🧾 RECENT SHOP ORDERS\n\n'+'\n'.join(
        f"{row['order_id']} · UID {row['ff_uid']} · {row['likes']:,} likes · "
        f"{format_price_minor(row['price_minor'])} · {row['status']}"
        for row in rows)
    await update.effective_message.reply_text(text)


def normalize_order_status(status, order_type='legacy'):
    raw = str(status or '').strip().lower()
    if raw in {'completed', 'complete', 'done', 'success'}:
        return 'completed'
    if raw in {'processing', 'in_progress', 'active', 'delivering'}:
        return 'processing'
    if raw in {'cancelled', 'canceled', 'stopped', 'rejected', 'payment_rejected', 'failed'}:
        return 'cancelled'
    return 'new'


def normalized_order_status(status, order_type='legacy'):
    return normalize_order_status(status, order_type)


STATUS_BADGES = {
    'new': '🆕 NEW',
    'processing': '⚙️ PROCESSING',
    'completed': '✅ COMPLETED',
    'cancelled': '❌ CANCELLED',
}


def get_status_badge(status):
    norm = normalize_order_status(status)
    return STATUS_BADGES.get(norm, f"📦 {norm.upper()}")


def all_order_rows(status_filter='all', search_query=None):
    with db() as c:
        legacy = c.execute('''
            SELECT o.id, o.user_id, o.ff_uid, o.player_name, o.target_likes, o.manual_likes,
                   o.status, o.created_at, o.price_minor, o.payment_status, o.duration_days,
                   u.username, u.full_name
            FROM autolike_orders o
            LEFT JOIN users u ON u.user_id = o.user_id
        ''').fetchall()
        shop = c.execute('''
            SELECT s.order_id, s.user_id, s.ff_uid, s.likes AS target_likes, 0 AS manual_likes,
                   s.status, s.created_at, s.price_minor, s.payment_status,
                   s.username, s.full_name, s.screenshot_file_id
            FROM shop_orders s
        ''').fetchall()

    rows = []
    for row in legacy:
        norm = normalize_order_status(row['status'], 'legacy')
        rows.append({
            'kind': 'legacy',
            'id': str(row['id']),
            'ref': f"AL-{row['id']}",
            'user_id': row['user_id'],
            'ff_uid': str(row['ff_uid'] or ''),
            'player_name': row['player_name'] or row['full_name'] or row['username'] or '—',
            'username': row['username'] or '',
            'full_name': row['full_name'] or row['player_name'] or '',
            'target_likes': row['target_likes'],
            'manual_likes': row['manual_likes'],
            'status': norm,
            'raw_status': row['status'],
            'payment_status': row['payment_status'] or 'not_required',
            'price_minor': row['price_minor'],
            'duration_days': row['duration_days'],
            'created_at': row['created_at'] or '',
        })

    for row in shop:
        norm = normalize_order_status(row['status'], 'shop')
        rows.append({
            'kind': 'shop',
            'id': str(row['order_id']),
            'ref': str(row['order_id']),
            'user_id': row['user_id'],
            'ff_uid': str(row['ff_uid'] or ''),
            'player_name': row['full_name'] or row['username'] or '—',
            'username': row['username'] or '',
            'full_name': row['full_name'] or '',
            'target_likes': row['target_likes'],
            'manual_likes': 0,
            'status': norm,
            'raw_status': row['status'],
            'payment_status': row['payment_status'] or 'PENDING',
            'price_minor': row['price_minor'],
            'duration_days': None,
            'created_at': row['created_at'] or '',
        })

    def get_sort_key(r):
        created = r['created_at'] or ''
        raw_id = r['id']
        num_id = int(raw_id) if raw_id.isdigit() else 0
        return (created, num_id, raw_id)

    rows.sort(key=get_sort_key, reverse=True)

    if status_filter and status_filter != 'all':
        rows = [r for r in rows if r['status'] == status_filter]

    if search_query:
        sq = str(search_query).strip().lower()
        rows = [
            r for r in rows
            if sq in r['ff_uid'].lower()
            or sq in str(r['user_id']).lower()
            or sq in r['ref'].lower()
            or sq in r['id'].lower()
            or sq in (r['player_name'] or '').lower()
            or sq in (r['username'] or '').lower()
            or sq in (r['full_name'] or '').lower()
        ]

    for idx, r in enumerate(rows, 1):
        r['serial'] = idx

    return rows


def build_order_status_notification(kind, order, new_status):
    norm = normalize_order_status(new_status, kind)
    data = dict(order) if order else {}
    if kind == 'legacy':
        ref = f"AL-{data.get('id', '—')}"
        ff_uid = data.get('ff_uid', '—')
        target = data.get('target_likes')
        package_info = f"• <b>Package:</b> {target:,} Likes" if target else "• <b>Service:</b> AutoLike"
        if data.get('duration_days'):
            package_info += f" ({data.get('duration_days')} Days)"
    else:
        ref = str(data.get('order_id', '—'))
        ff_uid = data.get('ff_uid', '—')
        likes = data.get('likes') or data.get('target_likes')
        package_info = f"• <b>Package:</b> {shop_package_name(likes)}" if likes else "• <b>Service:</b> AutoLike"

    if norm == 'processing':
        return (
            "⚙️ <b>ORDER STATUS UPDATE: PROCESSING</b>\n\n"
            "Dear Customer,\n"
            "<b>Your order is now being processed.</b>\n\n"
            "📋 <b>Order Details:</b>\n"
            f"• <b>Order ID:</b> <code>{ref}</code>\n"
            f"• <b>Free Fire UID:</b> <code>{ff_uid}</code>\n"
            f"{package_info}\n"
            "• <b>Current Status:</b> ⚙️ Processing\n\n"
            "Our automated system is actively fulfilling your order. We will notify you once completion is confirmed!"
        )
    elif norm == 'completed':
        return (
            "✅ <b>ORDER STATUS UPDATE: COMPLETED</b>\n\n"
            "Dear Customer,\n"
            "<b>Your order has been successfully completed.</b> 🎉\n\n"
            "📋 <b>Order Details:</b>\n"
            f"• <b>Order ID:</b> <code>{ref}</code>\n"
            f"• <b>Free Fire UID:</b> <code>{ff_uid}</code>\n"
            f"{package_info}\n"
            "• <b>Current Status:</b> ✅ Completed\n\n"
            "Thank you for choosing <b>PHANTOM AUTOLIKE</b>! All requested Free Fire likes have been successfully delivered."
        )
    elif norm == 'cancelled':
        return (
            "❌ <b>ORDER STATUS UPDATE: CANCELLED</b>\n\n"
            "Dear Customer,\n"
            "Your order has been <b>CANCELLED</b>.\n\n"
            "📋 <b>Order Details:</b>\n"
            f"• <b>Order ID:</b> <code>{ref}</code>\n"
            f"• <b>Free Fire UID:</b> <code>{ff_uid}</code>\n"
            f"{package_info}\n"
            "• <b>Current Status:</b> ❌ Cancelled\n\n"
            "If you have any questions or need assistance, please contact support via /support."
        )
    else:
        return (
            "🆕 <b>ORDER STATUS UPDATE: NEW</b>\n\n"
            "Dear Customer,\n"
            "Your order has been received and registered in our system.\n\n"
            "📋 <b>Order Details:</b>\n"
            f"• <b>Order ID:</b> <code>{ref}</code>\n"
            f"• <b>Free Fire UID:</b> <code>{ff_uid}</code>\n"
            f"{package_info}\n"
            "• <b>Current Status:</b> 🆕 New / Pending\n\n"
            "Our team will begin processing your order shortly."
        )


async def send_order_status_notification(bot, user_id, kind, order, new_status):
    text = build_order_status_notification(kind, order, new_status)
    try:
        await bot.send_message(user_id, text, parse_mode=ParseMode.HTML)
        return True, "Delivered"
    except TelegramError as e:
        try:
            clean_text = re.sub(r'<[^>]+>', '', text)
            await bot.send_message(user_id, clean_text)
            return True, "Delivered (Plain Text)"
        except TelegramError as e2:
            log.warning('Could not notify customer %s about order status %s: %s', user_id, new_status, e2)
            return False, f"Failed ({type(e2).__name__})"


async def send_custom_order_message(bot, user_id, ref, ff_uid, message_text):
    text = (
        "💬 <b>MESSAGE FROM ADMIN REGARDING YOUR ORDER</b>\n\n"
        f"🧾 <b>Order ID:</b> <code>{ref}</code>\n"
        f"🎮 <b>Free Fire UID:</b> <code>{ff_uid}</code>\n\n"
        "<b>Admin Message:</b>\n"
        f"{html.escape(message_text)}\n\n"
        "<i>If you have any questions, reply via /support.</i>"
    )
    try:
        await bot.send_message(user_id, text, parse_mode=ParseMode.HTML)
        return True, "Delivered"
    except TelegramError as e:
        try:
            clean_text = re.sub(r'<[^>]+>', '', text)
            await bot.send_message(user_id, clean_text)
            return True, "Delivered (Plain Text)"
        except TelegramError as e2:
            log.warning('Could not send custom message to user %s: %s', user_id, e2)
            return False, f"Failed ({type(e2).__name__})"


def format_order_group_notification(kind, order, updated_by=None):
    if order and not isinstance(order, dict):
        order = dict(order)
    if kind == 'legacy':
        ref = f"AL-{order['id']}"
        member_name = order.get('player_name') or order.get('full_name') or order.get('username') or f"User {order['user_id']}"
        tg_uid = str(order['user_id'])
        ff_uid = str(order['ff_uid'])
        target = order.get('target_likes')
        details = f"{target:,} Likes" if target else "AutoLike"
        if order.get('duration_days'):
            details += f" ({order['duration_days']} Days)"
        amount = format_price_minor(order['price_minor']) if order.get('price_minor') else '—'
    else:
        ref = str(order['order_id'])
        member_name = order.get('full_name') or order.get('username') or f"User {order['user_id']}"
        tg_uid = str(order['user_id'])
        ff_uid = str(order['ff_uid'])
        likes = order.get('likes') or order.get('target_likes')
        details = shop_package_name(likes) if likes else "Shop AutoLike"
        amount = format_price_minor(order['price_minor']) if order.get('price_minor') else '—'

    date_str = order.get('created_at') or '—'
    norm_status = normalize_order_status(order['status'], kind)
    badge = get_status_badge(norm_status)

    text = (
        "🔔 <b>NEW MEMBER ORDER NOTIFICATION</b>\n\n"
        f"👤 <b>Member Name:</b> {html.escape(str(member_name))}\n"
        f"🆔 <b>Member UID (TG):</b> <code>{tg_uid}</code>\n"
        f"🎮 <b>Free Fire UID:</b> <code>{ff_uid}</code>\n"
        f"🧾 <b>Order ID / Ticket ID:</b> <code>{ref}</code>\n"
        f"📦 <b>Order Details:</b> {html.escape(str(details))}\n"
        f"💰 <b>Order Amount:</b> {amount}\n"
        f"📅 <b>Order Date & Time:</b> <code>{date_str}</code>\n"
        f"📌 <b>Current Order Status:</b> {badge}"
    )
    if updated_by:
        text += f"\n\n<i>(Last updated by @{updated_by})</i>"
    return text


def build_order_group_keyboard(kind, order_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚙️ PROCESSING", callback_data=f"order_tg:processing:{kind}:{order_id}"),
            InlineKeyboardButton("✅ COMPLETED", callback_data=f"order_tg:completed:{kind}:{order_id}"),
        ],
        [
            InlineKeyboardButton("👁️ VIEW ORDER", callback_data=f"order_tg:view:{kind}:{order_id}"),
        ]
    ])


async def send_order_group_notification(kind, order_id, context=None):
    if not order_notify_enabled():
        return
    chat_id = order_notify_chat_id()
    if not chat_id:
        return
    order = fetch_all_order_detail(kind, order_id)
    if not order:
        return
    ref = f"AL-{order['id']}" if kind == 'legacy' else str(order['order_id'])
    text = format_order_group_notification(kind, order)
    keyboard = build_order_group_keyboard(kind, order_id)
    bot = get_order_notify_bot(context)
    try:
        msg = await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        msg_id = msg.message_id if isinstance(getattr(msg, 'message_id', None), (int, str)) else 0
        with db() as c:
            c.execute(
                'INSERT INTO order_channel_notifications(order_id,chat_id,message_id,sent_at) '
                'VALUES(?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET chat_id=excluded.chat_id, '
                'message_id=excluded.message_id, sent_at=excluded.sent_at',
                (ref, str(chat_id), msg_id, now())
            )
        log.info("Sent order notification to %s for order %s", chat_id, ref)
    except Exception as e:
        log.warning("Could not send order notification to group/channel %s for order %s: %s", chat_id, ref, e)


async def update_order_group_notification(kind, order_id, updated_by=None, context=None):
    order = fetch_all_order_detail(kind, order_id)
    if not order:
        return
    ref = f"AL-{order['id']}" if kind == 'legacy' else str(order['order_id'])
    with db() as c:
        row = c.execute('SELECT chat_id, message_id FROM order_channel_notifications WHERE order_id=?', (ref,)).fetchone()
    if not row:
        return
    chat_id = row['chat_id']
    message_id = row['message_id']
    text = format_order_group_notification(kind, order, updated_by=updated_by)
    keyboard = build_order_group_keyboard(kind, order_id)
    bot = get_order_notify_bot(context)
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    except Exception as e:
        log.debug("Could not edit order notification message %s in %s: %s", message_id, chat_id, e)


async def update_order_status_unified(kind, order_id, requested_status, admin_user, context):
    norm_status = normalize_order_status(requested_status, kind)
    order = fetch_all_order_detail(kind, order_id)
    if not order:
        return False, "Order not found.", None, False

    current_norm = normalize_order_status(order['status'], kind)
    ref = f"AL-{order['id']}" if kind == 'legacy' else str(order['order_id'])

    if current_norm == norm_status:
        return False, f"Order {ref} is already in {norm_status.upper()} status. Duplicate notification was not sent.", order, False

    admin_identifier = getattr(admin_user, 'username', None) or getattr(admin_user, 'first_name', None) or getattr(admin_user, 'id', 'admin')
    admin_id_val = getattr(admin_user, 'id', 0)

    if kind == 'legacy':
        db_status = {
            'new': 'pending',
            'processing': 'in_progress',
            'completed': 'completed',
            'cancelled': 'cancelled',
        }.get(norm_status, norm_status)
        with db() as c:
            c.execute('UPDATE autolike_orders SET status=? WHERE id=?', (db_status, order['id']))
            c.execute(
                'INSERT INTO order_events(order_id, event_type, details, created_by, created_at) VALUES(?,?,?,?,?)',
                (order['id'], 'status_changed', f"Status changed to {norm_status.upper()} by {admin_identifier}", admin_id_val, now())
            )
    else:
        db_status = norm_status.upper()
        with db() as c:
            c.execute(
                'UPDATE shop_orders SET status=?, updated_at=?, review_note=? WHERE order_id=?',
                (db_status, now(), f"Status changed to {norm_status.upper()} by {admin_identifier}", order['order_id'])
            )
            c.execute(
                'INSERT INTO order_events(order_id, event_type, details, created_by, created_at) VALUES(?,?,?,?,?)',
                (0, 'shop_status_changed', f"Order {ref} status changed to {norm_status.upper()} by {admin_identifier}", admin_id_val, now())
            )

    bot = getattr(context, 'bot', None) or get_order_notify_bot(context)
    notify_ok, notify_msg = await send_order_status_notification(bot, order['user_id'], kind, order, norm_status)

    await update_order_group_notification(kind, order_id, updated_by=admin_identifier, context=context)

    updated_order = fetch_all_order_detail(kind, order_id)
    return True, notify_msg, updated_order, notify_ok


async def handle_order_tg_callback(q, context):
    parts = q.data.split(':')
    if len(parts) < 2 or parts[0] != 'order_tg':
        return

    if parts[1] == 'test':
        sub = parts[2] if len(parts) > 2 else ''
        if sub == 'proc':
            await q.answer("Test button: PROCESSING clicked! Order status would change to PROCESSING.", show_alert=True)
        elif sub == 'comp':
            await q.answer("Test button: COMPLETED clicked! Order status would change to COMPLETED.", show_alert=True)
        else:
            await q.answer("Test button: VIEW ORDER clicked! Full order details popup works correctly.", show_alert=True)
        return

    if len(parts) != 4:
        await q.answer("Invalid action.", show_alert=True)
        return

    action, kind, order_id = parts[1], parts[2], parts[3]
    order = fetch_all_order_detail(kind, order_id)
    if not order:
        await q.answer("Order not found.", show_alert=True)
        return

    ref = f"AL-{order['id']}" if kind == 'legacy' else str(order['order_id'])

    if action == 'view':
        norm = normalize_order_status(order['status'], kind)
        badge = get_status_badge(norm)
        if kind == 'legacy':
            target = order.get('target_likes')
            details = f"{target:,} Likes" if target else "AutoLike"
            if order.get('duration_days'): details += f" ({order['duration_days']} Days)"
            amount = format_price_minor(order['price_minor']) if order.get('price_minor') else '—'
            member_name = order.get('player_name') or f"User {order['user_id']}"
        else:
            likes = order.get('likes') or order.get('target_likes')
            details = shop_package_name(likes) if likes else "Shop AutoLike"
            amount = format_price_minor(order['price_minor']) if order.get('price_minor') else '—'
            member_name = order.get('full_name') or order.get('username') or f"User {order['user_id']}"

        view_text = (
            f"📋 ORDER DETAILS\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Order ID: {ref}\n"
            f"Status: {badge}\n"
            f"Member: {member_name} (ID: {order['user_id']})\n"
            f"Free Fire UID: {order['ff_uid']}\n"
            f"Package: {details}\n"
            f"Amount: {amount}\n"
            f"Payment: {order['payment_status']}\n"
            f"Created: {order['created_at'] or '—'}"
        )
        await q.answer(view_text, show_alert=True)
        return

    if action in ('processing', 'completed'):
        success, msg, updated_order, notify_ok = await update_order_status_unified(
            kind, order_id, action, q.from_user, context
        )
        if not success:
            await q.answer(msg, show_alert=True)
            return

        deliv_str = "Customer notified." if notify_ok else f"Customer notification: {msg}"
        await q.answer(f"✅ Order {ref} marked as {action.upper()}!\n{deliv_str}", show_alert=False)


ALL_ORDER_FILTERS = ('all', 'new', 'processing', 'completed', 'cancelled')
ORDERS_PER_PAGE = 6


async def show_all_orders(message, context, status_filter='all', page=0, search_query=None, selected_ref=None, alert_text=None):
    if status_filter not in ALL_ORDER_FILTERS:
        status_filter = 'all'

    context.user_data['all_orders_state'] = {
        'filter': status_filter,
        'page': page,
        'search': search_query,
        'selected': selected_ref,
    }

    all_rows = all_order_rows(status_filter=status_filter, search_query=search_query)
    total = len(all_rows)

    last_page = max(((total - 1) // ORDERS_PER_PAGE) * ORDERS_PER_PAGE, 0)
    page = min(max(0, (page // ORDERS_PER_PAGE) * ORDERS_PER_PAGE), last_page) if total > 0 else 0
    selected_page_rows = all_rows[page:page + ORDERS_PER_PAGE]

    selected_order_obj = None
    if selected_ref:
        for r in all_rows:
            if r['ref'] == selected_ref or r['id'] == selected_ref:
                selected_order_obj = r
                break

    lines = []
    if alert_text:
        lines.append(alert_text)
        lines.append('')

    search_badge = f" [Search: '{html.escape(search_query)}']" if search_query else ""
    filter_label = status_filter.upper()
    lines.append(f"📦 <b>ALL ORDERS · {filter_label}</b>{search_badge}")
    lines.append(f"<i>Total Orders: {total:,} (Newest First · Complete History)</i>\n")

    if selected_page_rows:
        for r in selected_page_rows:
            is_selected = (selected_order_obj and (r['ref'] == selected_order_obj['ref']))
            marker = " 👈 <i>[OPEN]</i>" if is_selected else ""
            badge = get_status_badge(r['status'])
            target_str = f"{r['target_likes']:,} likes" if r['target_likes'] else "AutoLike"
            amount_str = f" · {format_price_minor(r['price_minor'])}" if r['price_minor'] else ""
            date_str = r['created_at'][:19] if r['created_at'] else "—"

            lines.append(
                f"<b>{r['serial']}.</b> {badge} <b>{r['ref']}</b>{marker}\n"
                f"   👤 {html.escape(str(r['player_name']))} (UID: <code>{r['ff_uid']}</code>)\n"
                f"   📦 {target_str}{amount_str} · <code>{date_str}</code>"
            )
        context.user_data['all_orders_state']['page'] = page
        context.user_data['all_orders_state']['visible_serials'] = {
            str(row['serial']): {
                'kind': row['kind'],
                'id': row['id'],
                'ref': row['ref'],
            }
            for row in selected_page_rows
        }

        start_idx = page + 1
        end_idx = min(page + len(selected_page_rows), total)
        lines.append(f"\n<i>Showing {start_idx}–{end_idx} of {total} orders.</i>")
    else:
        if search_query:
            lines.append("<i>No orders matched your search query.</i>")
        else:
            lines.append("<i>No orders found in this filter category.</i>")

    if selected_order_obj:
        s_kind = selected_order_obj['kind']
        full_detail = fetch_all_order_detail(s_kind, selected_order_obj['id'])
        s_order = dict(full_detail) if full_detail else selected_order_obj
        s_ref = selected_order_obj['ref']
        s_norm = normalize_order_status(s_order['status'], s_kind)
        s_badge = get_status_badge(s_norm)

        lines.append("\n━━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append(f"🔎 <b>ORDER DETAILS: {s_ref}</b> (Serial #{selected_order_obj['serial']})")
        lines.append(f"• <b>Status:</b> {s_badge}")
        lines.append(f"• <b>Customer Name:</b> {html.escape(str(s_order.get('full_name') or s_order.get('player_name') or s_order.get('username') or '—'))}")
        lines.append(f"• <b>Telegram UID:</b> <code>{s_order.get('user_id')}</code>")
        lines.append(f"• <b>Free Fire UID:</b> <code>{s_order.get('ff_uid')}</code>")
        if s_order.get('region') or s_order.get('ff_level'):
            lines.append(f"• <b>Region / Level:</b> {s_order.get('region') or '—'} / {s_order.get('ff_level') or '—'}")

        target_likes = s_order.get('target_likes') or s_order.get('likes')
        likes_str = f"{target_likes:,} Likes" if target_likes else "AutoLike"
        if s_order.get('duration_days'):
            likes_str += f" ({s_order.get('duration_days')} Days)"
        lines.append(f"• <b>Package:</b> {html.escape(likes_str)}")
        if s_kind == 'legacy' and s_order.get('manual_likes') is not None:
            lines.append(f"• <b>Delivered Likes:</b> {s_order['manual_likes']:,}")

        price = format_price_minor(s_order['price_minor']) if s_order.get('price_minor') else '—'
        lines.append(f"• <b>Amount:</b> {price}")
        lines.append(f"• <b>Payment Status:</b> <code>{s_order.get('payment_status') or '—'}</code>")
        lines.append(f"• <b>Created:</b> <code>{s_order.get('created_at') or '—'}</code>")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━")

    keyboard_rows = []

    if selected_order_obj:
        s_kind = selected_order_obj['kind']
        s_id = selected_order_obj['id']
        s_norm = normalize_order_status(selected_order_obj['status'], s_kind)

        status_btns = [
            InlineKeyboardButton(
                f"{'• ' if s_norm=='new' else ''}🆕 NEW",
                callback_data=f"admin:orders:set:{s_kind}:{s_id}:new",
                style=KeyboardButtonStyle.SUCCESS if s_norm=='new' else KeyboardButtonStyle.PRIMARY
            ),
            InlineKeyboardButton(
                f"{'• ' if s_norm=='processing' else ''}⚙️ PROCESSING",
                callback_data=f"admin:orders:set:{s_kind}:{s_id}:processing",
                style=KeyboardButtonStyle.SUCCESS if s_norm=='processing' else KeyboardButtonStyle.PRIMARY
            ),
            InlineKeyboardButton(
                f"{'• ' if s_norm=='completed' else ''}✅ COMPLETED",
                callback_data=f"admin:orders:set:{s_kind}:{s_id}:completed",
                style=KeyboardButtonStyle.SUCCESS if s_norm=='completed' else KeyboardButtonStyle.PRIMARY
            ),
        ]
        keyboard_rows.append(status_btns)

        keyboard_rows.append([
            InlineKeyboardButton("💬 Message Member", callback_data=f"admin:orders:msg:{s_kind}:{s_id}", style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton("❌ Close Details", callback_data="admin:orders:close", style=KeyboardButtonStyle.DANGER),
        ])

    filter_labels = [
        ('all', 'ALL'),
        ('new', 'NEW'),
        ('processing', 'PROCESSING'),
        ('completed', 'COMPLETED'),
    ]
    fb_row = [
        InlineKeyboardButton(
            f"{'• ' if f_key == status_filter else ''}{f_label}",
            callback_data=f"admin:orders:filter:{f_key}:0",
            style=KeyboardButtonStyle.SUCCESS if f_key == status_filter else KeyboardButtonStyle.PRIMARY
        )
        for f_key, f_label in filter_labels
    ]
    keyboard_rows.append(fb_row)

    if selected_page_rows:
        keyboard_rows.append([InlineKeyboardButton(
            "🗑 Remove order by number",
            callback_data="admin:orders:remove",
            style=KeyboardButtonStyle.DANGER)])

    if selected_page_rows:
        order_btns = []
        for r in selected_page_rows:
            is_sel = (selected_order_obj and r['ref'] == selected_order_obj['ref'])
            st_icon = {'new': '🆕', 'processing': '⚙️', 'completed': '✅', 'cancelled': '❌'}.get(r['status'], '📦')
            label = f"{'• ' if is_sel else ''}#{r['serial']} {st_icon} {r['ref']}"
            btn = InlineKeyboardButton(
                label,
                callback_data=f"admin:orders:detail:{r['kind']}:{r['id']}",
                style=KeyboardButtonStyle.SUCCESS if is_sel else KeyboardButtonStyle.PRIMARY
            )
            order_btns.append(btn)
        for i in range(0, len(order_btns), 2):
            keyboard_rows.append(order_btns[i:i+2])

    nav_row = []
    if page > 0:
        prev_p = max(page - ORDERS_PER_PAGE, 0)
        nav_row.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"admin:orders:page:{prev_p}"))

    if search_query:
        nav_row.append(InlineKeyboardButton("❌ Clear Search", callback_data="admin:orders:clear_search", style=KeyboardButtonStyle.DANGER))
    else:
        nav_row.append(InlineKeyboardButton("🔍 Search Orders", callback_data="admin:orders:search", style=KeyboardButtonStyle.PRIMARY))

    if page + ORDERS_PER_PAGE < total:
        next_p = page + ORDERS_PER_PAGE
        nav_row.append(InlineKeyboardButton("Next ➡️", callback_data=f"admin:orders:page:{next_p}"))
    keyboard_rows.append(nav_row)

    keyboard_rows.append([InlineKeyboardButton("⬅️ Back to Admin Panel", callback_data="admin:menu")])

    markup = InlineKeyboardMarkup(keyboard_rows)
    text_content = '\n'.join(lines)

    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text_content, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        sent = await message.reply_text(text_content, parse_mode=ParseMode.HTML, reply_markup=markup)
        context.user_data['admin_panel_chat_id'] = sent.chat_id
        context.user_data['admin_panel_message_id'] = sent.message_id


@admin_only
async def all_orders(update, context):
    await show_all_orders(update.effective_message, context)


def legacy_order_transition_buttons(order):
    current = normalize_order_status(order['status'], 'legacy')
    statuses = [
        ('new', '🆕 New', KeyboardButtonStyle.SUCCESS if current=='new' else KeyboardButtonStyle.PRIMARY),
        ('processing', '⚙️ Processing', KeyboardButtonStyle.SUCCESS if current=='processing' else KeyboardButtonStyle.PRIMARY),
        ('completed', '✅ Completed', KeyboardButtonStyle.SUCCESS if current=='completed' else KeyboardButtonStyle.PRIMARY),
        ('cancelled', '❌ Cancelled', KeyboardButtonStyle.DANGER if current=='cancelled' else KeyboardButtonStyle.PRIMARY),
    ]
    return [
        InlineKeyboardButton(
            ('• ' if status == current else '') + label,
            callback_data=f"admin:orders:set:legacy:{order['id']}:{status}",
            style=style)
        for status, label, style in statuses
    ]


def all_order_detail_keyboard(kind, order):
    rows = []
    if kind == 'legacy':
        buttons = legacy_order_transition_buttons(order)
        rows.extend([buttons[index:index+2] for index in range(0, len(buttons), 2)])
        ref = f"AL-{order['id']}"
    else:
        current = normalize_order_status(order['status'], 'shop')
        statuses = [
            ('new', '🆕 New', KeyboardButtonStyle.SUCCESS if current=='new' else KeyboardButtonStyle.PRIMARY),
            ('processing', '⚙️ Processing', KeyboardButtonStyle.SUCCESS if current=='processing' else KeyboardButtonStyle.PRIMARY),
            ('completed', '✅ Completed', KeyboardButtonStyle.SUCCESS if current=='completed' else KeyboardButtonStyle.PRIMARY),
            ('cancelled', '❌ Cancelled', KeyboardButtonStyle.DANGER if current=='cancelled' else KeyboardButtonStyle.PRIMARY),
        ]
        buttons = [
            InlineKeyboardButton(
                ('• ' if status == current else '') + label,
                callback_data=f"admin:orders:set:shop:{order['order_id']}:{status}",
                style=style)
            for status, label, style in statuses
        ]
        rows.extend([buttons[index:index+2] for index in range(0, len(buttons), 2)])
        ref = order['order_id']
    rows.append([
        InlineKeyboardButton("💬 Message Member", callback_data=f"admin:orders:msg:{kind}:{order['id'] if kind=='legacy' else order['order_id']}", style=KeyboardButtonStyle.SUCCESS),
        InlineKeyboardButton("⬅️ Back to All Orders", callback_data="admin:orders:filter:all:0")
    ])
    return InlineKeyboardMarkup(rows), ref


def fetch_all_order_detail(kind, order_id):
    if kind == 'legacy' and not str(order_id).isdigit():
        return None
    with db() as c:
        if kind == 'legacy':
            row = c.execute(
                'SELECT o.*, COALESCE(o.region,a.region) AS region, '
                'COALESCE(o.ff_level,a.ff_level) AS ff_level, '
                'u.username, u.full_name '
                'FROM autolike_orders o '
                'LEFT JOIN ff_accounts a ON a.ff_uid=o.ff_uid '
                'LEFT JOIN users u ON u.user_id=o.user_id '
                'WHERE o.id=?', (int(order_id),)).fetchone()
        else:
            row = c.execute(
                'SELECT s.*, u.username, u.full_name '
                'FROM shop_orders s '
                'LEFT JOIN users u ON u.user_id=s.user_id '
                'WHERE s.order_id=?', (order_id,)).fetchone()
        return dict(row) if row else None


def delete_order_record(kind,order_id):
    with db() as c:
        if kind=='legacy':
            if not str(order_id).isascii() or not str(order_id).isdigit():
                return False
            numeric_id=int(order_id)
            if not c.execute(
                    'SELECT 1 FROM autolike_orders WHERE id=?',(numeric_id,)).fetchone():
                return False
            c.execute(
                'DELETE FROM like_update_deliveries WHERE report_id IN '
                '(SELECT report_id FROM like_update_reports WHERE order_id=?)',
                (numeric_id,))
            c.execute(
                'DELETE FROM processed_like_updates WHERE order_id=? OR report_id IN '
                '(SELECT report_id FROM like_update_reports WHERE order_id=?)',
                (numeric_id,numeric_id))
            c.execute('DELETE FROM like_update_reports WHERE order_id=?',(numeric_id,))
            c.execute('DELETE FROM order_events WHERE order_id=?',(numeric_id,))
            c.execute(
                'DELETE FROM duration_order_requests WHERE order_id=?',(numeric_id,))
            c.execute(
                'DELETE FROM customer_order_requests WHERE order_id=?',(numeric_id,))
            c.execute(
                'DELETE FROM order_channel_notifications WHERE order_id=?',
                (f'AL-{numeric_id}',))
            deleted=c.execute(
                'DELETE FROM autolike_orders WHERE id=?',(numeric_id,))
            return deleted.rowcount==1
        if kind=='shop':
            order_id=str(order_id)
            if not c.execute(
                    'SELECT 1 FROM shop_orders WHERE order_id=?',(order_id,)).fetchone():
                return False
            c.execute(
                'DELETE FROM order_channel_notifications WHERE order_id=?',
                (order_id,))
            deleted=c.execute(
                'DELETE FROM shop_orders WHERE order_id=?',(order_id,))
            return deleted.rowcount==1
        return False


def all_order_detail_text(kind, order):
    if kind == 'legacy':
        target = f"{order['target_likes']:,}" if order['target_likes'] is not None else '—'
        badge = get_status_badge(order['status'])
        member_name = order.get('player_name') or order.get('full_name') or order.get('username') or '—'
        return (
            '🔎 AUTO LIKE ORDER DETAILS\n\n'
            f"Order: AL-{order['id']}\n"
            f"Player / Name: {member_name}\n"
            f"Telegram User ID: {order['user_id']}\n"
            f"FF UID: {order['ff_uid']}\n"
            f"Region: {order.get('region') or '—'}\n"
            f"FF Level: {order.get('ff_level') or '—'}\n"
            f"Target Likes: {target}\n"
            f"Delivered Likes: {order['manual_likes']:,}\n"
            f"Status: {badge}\n"
            f"Payment: {order['payment_status']}\n"
            f"Amount: {format_price_minor(order['price_minor']) if order['price_minor'] else '—'}\n"
            f"Created: {order['created_at'] or '—'}"
        )
    badge = get_status_badge(order['status'])
    return (
        '🔎 SHOP ORDER DETAILS\n\n'
        f"Order ID: {order['order_id']}\n"
        f"Customer: {order['full_name']}\n"
        f"Telegram User ID: {order['user_id']}\n"
        f"FF UID: {order['ff_uid']}\n"
        f"Package: {shop_package_name(order['likes'])}\n"
        f"Amount: {format_price_minor(order['price_minor'])}\n"
        f"Status: {badge}\n"
        f"Payment: {order['payment_status']}\n"
        f"Created: {order['created_at']}"
    )


@admin_only
async def all_order_info(update, context):
    if len(context.args) != 1:
        return await update.effective_message.reply_text('Usage: /allorderinfo AL-ORDER_ID or SHOP_ORDER_ID')
    raw = context.args[0].upper()
    kind = 'legacy' if raw.startswith('AL-') or raw.isdigit() else 'shop'
    order_id = raw[3:] if raw.startswith('AL-') else raw
    if kind == 'legacy' and not order_id.isdigit():
        return await update.effective_message.reply_text('AutoLike order IDs must be numeric.')
    order = fetch_all_order_detail(kind, order_id)
    if not order:
        return await update.effective_message.reply_text('Order not found.')
    keyboard, _ = all_order_detail_keyboard(kind, order)
    await update.effective_message.reply_text(all_order_detail_text(kind, order), reply_markup=keyboard)


async def handle_all_orders_callback(action, q, context):
    state = context.user_data.get('all_orders_state', {})
    status_filter = state.get('filter', 'all')
    page = state.get('page', 0)
    search_query = state.get('search')
    selected_ref = state.get('selected')

    parts = action.split(':')
    if len(parts)>=2 and parts[1]=='remove':
        visible_serials=state.get('visible_serials',{})
        if not visible_serials:
            return await show_all_orders(
                q.message,context,
                status_filter=status_filter,page=page,
                search_query=search_query,
                alert_text='There are no orders on this page to remove.')
        context.user_data.pop('pending_order_deletion',None)
        context.user_data.pop('awaiting_order_search',None)
        context.user_data['awaiting_order_remove_serial']=True
        return await edit_admin_panel(
            context,
            '🗑️ <b>REMOVE ORDER</b>\n\n'
            'Enter the list number shown before the order on this All Orders page '
            '(for example: <code>2</code>). The bot will show the matching order '
            'and ask you to confirm before deleting it.',
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    '❌ Cancel',callback_data='admin:orders:remove_cancel',
                    style=KeyboardButtonStyle.DANGER)
            ]]))

    if len(parts)>=2 and parts[1]=='remove_cancel':
        context.user_data.pop('awaiting_order_remove_serial',None)
        context.user_data.pop('pending_order_deletion',None)
        return await show_all_orders(
            q.message,context,
            status_filter=status_filter,page=page,
            search_query=search_query,
            selected_ref=None,alert_text='Order removal cancelled.')

    if len(parts)>=2 and parts[1]=='remove_confirm':
        pending=context.user_data.get('pending_order_deletion')
        if not isinstance(pending,dict) or pending.get('kind') not in ('legacy','shop'):
            context.user_data.pop('pending_order_deletion',None)
            return await show_all_orders(
                q.message,context,
                status_filter=status_filter,page=page,
                search_query=search_query,
                selected_ref=None,
                alert_text='Removal confirmation expired. Choose the order again.')
        current=fetch_all_order_detail(pending['kind'],pending['id'])
        if not current:
            context.user_data.pop('pending_order_deletion',None)
            return await show_all_orders(
                q.message,context,
                status_filter=status_filter,page=page,
                search_query=search_query,
                selected_ref=None,
                alert_text='That order no longer exists.')
        try:
            removed=delete_order_record(pending['kind'],pending['id'])
        except sqlite3.Error:
            log.exception('Could not remove order %s',pending.get('ref'))
            return await edit_admin_panel(
                context,
                '❌ The order could not be removed because of a database error. '
                'You can retry or cancel.',
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(
                        '🗑️ Retry removal',
                        callback_data='admin:orders:remove_confirm',
                        style=KeyboardButtonStyle.DANGER)],
                    [InlineKeyboardButton(
                        'Cancel',callback_data='admin:orders:remove_cancel',
                        style=KeyboardButtonStyle.PRIMARY)],
                ]))
        context.user_data.pop('pending_order_deletion',None)
        if not removed:
            return await show_all_orders(
                q.message,context,
                status_filter=status_filter,page=page,
                search_query=search_query,
                selected_ref=None,
                alert_text='That order was already removed.')
        return await show_all_orders(
            q.message,context,
            status_filter=status_filter,page=page,
            search_query=search_query,
            selected_ref=None,
            alert_text=f"✅ Order {pending['ref']} removed.")

    if len(parts) >= 3 and parts[1] == 'filter':
        status_filter = parts[2]
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        return await show_all_orders(q.message, context, status_filter=status_filter, page=page, search_query=search_query, selected_ref=selected_ref)

    if len(parts) >= 3 and parts[1] == 'page':
        page = int(parts[2]) if parts[2].isdigit() else 0
        return await show_all_orders(q.message, context, status_filter=status_filter, page=page, search_query=search_query, selected_ref=selected_ref)

    if len(parts) >= 4 and parts[1] == 'detail':
        kind, order_id = parts[2], parts[3]
        selected_ref = f"AL-{order_id}" if kind == 'legacy' else order_id
        return await show_all_orders(q.message, context, status_filter=status_filter, page=page, search_query=search_query, selected_ref=selected_ref)

    if len(parts) >= 2 and parts[1] == 'close':
        return await show_all_orders(q.message, context, status_filter=status_filter, page=page, search_query=search_query, selected_ref=None)

    if len(parts) >= 2 and parts[1] == 'search':
        context.user_data['awaiting_order_search'] = True
        return await edit_admin_panel(
            context,
            "🔍 <b>SEARCH ALL ORDERS</b>\n\n"
            "Send a search term to find orders by:\n"
            "• <b>Member UID</b> (Telegram ID or Free Fire UID)\n"
            "• <b>Order ID</b> (e.g. <code>1</code>, <code>AL-1</code>, <code>PH-1234ABCD</code>)\n"
            "• <b>Member Name</b> (Customer Name, Username, or Player Name)\n\n"
            "<i>Send your search query as a text message now:</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("❌ Cancel Search", callback_data="admin:orders:close_search", style=KeyboardButtonStyle.DANGER)
            ]])
        )

    if len(parts) >= 2 and parts[1] in ('clear_search', 'close_search'):
        context.user_data.pop('awaiting_order_search', None)
        return await show_all_orders(q.message, context, status_filter=status_filter, page=0, search_query=None, selected_ref=selected_ref)

    if len(parts) >= 4 and parts[1] == 'msg':
        kind, order_id = parts[2], parts[3]
        order = fetch_all_order_detail(kind, order_id)
        if not order:
            await q.answer("Order not found.", show_alert=True)
            return
        ref = f"AL-{order['id']}" if kind == 'legacy' else str(order['order_id'])
        member_name = order.get('full_name') or order.get('player_name') or order.get('username') or f"User {order['user_id']}"
        context.user_data['awaiting_order_custom_msg'] = {
            'kind': kind,
            'order_id': order_id,
            'ref': ref,
            'user_id': order['user_id'],
            'ff_uid': order['ff_uid'],
            'member_name': member_name,
        }
        return await edit_admin_panel(
            context,
            f"💬 <b>SEND CUSTOM MESSAGE TO MEMBER</b>\n\n"
            f"<b>Order ID:</b> <code>{ref}</code>\n"
            f"<b>Recipient:</b> {html.escape(str(member_name))} (ID: <code>{order['user_id']}</code>)\n"
            f"<b>Free Fire UID:</b> <code>{order['ff_uid']}</code>\n\n"
            "<i>Type and send your message below. It will be delivered directly to the member's chat.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("❌ Cancel", callback_data="admin:orders:cancel_msg", style=KeyboardButtonStyle.DANGER)
            ]])
        )

    if len(parts) >= 2 and parts[1] == 'cancel_msg':
        context.user_data.pop('awaiting_order_custom_msg', None)
        return await show_all_orders(q.message, context, status_filter=status_filter, page=page, search_query=search_query, selected_ref=selected_ref)

    if len(parts) >= 5 and parts[1] == 'set':
        kind, order_id, new_status = parts[2], parts[3], parts[4]
        success, msg, updated_order, notify_ok = await update_order_status_unified(
            kind, order_id, new_status, q.from_user, context
        )
        alert_msg = None
        if not success:
            await q.answer(msg, show_alert=True)
        else:
            ref = f"AL-{order_id}" if kind == 'legacy' else order_id
            badge = get_status_badge(new_status)
            deliv = "Delivered to member" if notify_ok else f"Failed ({msg})"
            await q.answer(f"Status changed to {new_status.upper()}!\nDelivery: {deliv}", show_alert=False)
            alert_msg = f"✅ <b>Order {ref} updated to {badge}</b>\n<i>Notification delivery status: {deliv}</i>"

        return await show_all_orders(
            q.message, context,
            status_filter=status_filter, page=page,
            search_query=search_query,
            selected_ref=f"AL-{order_id}" if kind == 'legacy' else order_id,
            alert_text=alert_msg
        )

    await edit_admin_panel(context, 'Invalid order action.', reply_markup=admin_result_keyboard(context))



def order_notify_config_keyboard():
    enabled = order_notify_enabled()
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📢 Set Group/Channel ID", callback_data="admin:cmd:setorderchatid", style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton("🤖 Set Bot Token", callback_data="admin:cmd:setorderbottoken", style=KeyboardButtonStyle.SUCCESS),
        ],
        [
            InlineKeyboardButton(f"🔔 Notifications: {'ON' if enabled else 'OFF'}", callback_data="admin:ordernotify:toggle", style=KeyboardButtonStyle.SUCCESS if enabled else KeyboardButtonStyle.DANGER),
            InlineKeyboardButton("🔄 Reset Token to Default", callback_data="admin:ordernotify:resettoken", style=KeyboardButtonStyle.PRIMARY),
        ],
        [
            InlineKeyboardButton("🧪 Send Test Notification", callback_data="admin:cmd:testordernotify", style=KeyboardButtonStyle.PRIMARY),
        ],
        [
            InlineKeyboardButton("⬅️ Back to Menu", callback_data="admin:menu", style=KeyboardButtonStyle.PRIMARY),
        ]
    ])


async def order_notify_config_menu(update, context):
    cid = order_notify_chat_id()
    token = order_notify_bot_token()
    enabled = order_notify_enabled()

    token_display = f"<code>{mask_secret(token)}</code> (Custom)" if token else "Default Main Bot Token"
    cid_display = f"<code>{cid}</code>" if cid else "<i>Not Configured</i>"

    text = (
        "🤖 <b>TELEGRAM GROUP / CHANNEL ORDER NOTIFICATIONS</b>\n\n"
        f"• <b>Status:</b> {'✅ <b>ACTIVE</b>' if (cid and enabled) else ('⚠️ <b>DISABLED (Toggled Off)</b>' if cid else '❌ <b>NOT CONFIGURED</b>')}\n"
        f"• <b>Group / Channel Chat ID:</b> {cid_display}\n"
        f"• <b>Bot Token:</b> {token_display}\n\n"
        "<b>Workflow:</b>\n"
        "1. When a member places an order, it is posted to the group/channel.\n"
        "2. Admin can tap <b>PROCESSING</b> or <b>COMPLETED</b> buttons.\n"
        "3. Member receives automatic notifications instantly.\n"
        "4. Database and Admin Panel are updated in real time."
    )
    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())


async def set_order_chat_id_prompt(update, context):
    context.user_data['awaiting_order_chat_id'] = True
    text = (
        "📢 <b>CONFIGURE ORDER NOTIFICATION CHAT ID</b>\n\n"
        "Send the Telegram Group or Channel Chat ID (e.g. <code>-1001234567890</code> or <code>@channel_username</code>).\n"
        "Or send <code>clear</code> to reset."
    )
    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text, parse_mode=ParseMode.HTML, reply_markup=admin_cancel_keyboard())
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=admin_cancel_keyboard())


async def set_order_bot_token_prompt(update, context):
    context.user_data['awaiting_order_bot_token'] = True
    text = (
        "🤖 <b>CONFIGURE ORDER NOTIFICATION BOT TOKEN</b>\n\n"
        "Send the Telegram Bot Token to use for sending order notifications.\n"
        "Or send <code>default</code> to use the primary bot token."
    )
    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text, parse_mode=ParseMode.HTML, reply_markup=admin_cancel_keyboard())
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=admin_cancel_keyboard())


async def apply_order_chat_id_setting(cid_text, message, context):
    if cid_text.lower() in ('clear', 'reset', 'remove', 'none'):
        set_setting('order_notify_chat_id', '')
        text = "✅ Order Notification Chat ID cleared."
    else:
        try:
            bot = get_order_notify_bot(context)
            chat = await bot.get_chat(cid_text)
            chat_title = chat.title or chat.username or cid_text
            set_setting('order_notify_chat_id', str(chat.id))
            set_setting('order_notify_enabled', '1')
            text = (
                f"✅ <b>Order Notification Chat Configured!</b>\n\n"
                f"• <b>Title:</b> {html.escape(str(chat_title))}\n"
                f"• <b>Chat ID:</b> <code>{chat.id}</code>\n"
                f"• <b>Type:</b> {chat.type.title()}\n\n"
                "New orders will be posted here automatically!"
            )
        except Exception as e:
            set_setting('order_notify_chat_id', cid_text)
            set_setting('order_notify_enabled', '1')
            text = (
                f"⚠️ <b>Chat ID Saved:</b> <code>{cid_text}</code>\n\n"
                f"Note: Could not verify via API ({html.escape(str(e)[:150])}).\n"
                "Ensure the bot is added as an administrator with posting permissions."
            )

    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())
    else:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())


async def apply_order_bot_token_setting(tok_text, message, context):
    if tok_text.lower() in ('default', 'reset', 'clear', 'none'):
        set_setting('order_notify_bot_token', '')
        text = "✅ Order Notification Bot Token reset to Default Main Bot."
    else:
        try:
            from telegram import Bot
            test_bot = Bot(token=tok_text)
            bot_info = await test_bot.get_me()
            set_setting('order_notify_bot_token', tok_text)
            text = (
                f"✅ <b>Custom Bot Token Saved & Verified!</b>\n\n"
                f"• <b>Bot:</b> @{bot_info.username} ({html.escape(str(bot_info.first_name))})\n"
                f"• <b>Bot ID:</b> <code>{bot_info.id}</code>\n"
                f"• <b>Token:</b> <code>{mask_secret(tok_text)}</code>"
            )
        except Exception as e:
            text = f"❌ <b>Invalid Bot Token!</b>\n\nTelegram rejected this token: {html.escape(str(e)[:150])}"

    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())
    else:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())


@admin_only
async def test_order_notify(update, context):
    chat_id = order_notify_chat_id()
    if not chat_id:
        return await update.effective_message.reply_text(
            "❌ No Group or Channel Chat ID configured.\n"
            "Configure it first using /setorderchat CHAT_ID or via Admin Panel."
        )

    bot = get_order_notify_bot(context)
    test_text = (
        "🔔 <b>TEST ORDER NOTIFICATION</b>\n\n"
        "👤 <b>Member Name:</b> Test Member\n"
        "🆔 <b>Member UID (TG):</b> <code>123456789</code>\n"
        "🎮 <b>Free Fire UID:</b> <code>9876543210</code>\n"
        "🧾 <b>Order ID / Ticket ID:</b> <code>TEST-001</code>\n"
        "📦 <b>Order Details:</b> 1,000 Likes (Test Package)\n"
        "💰 <b>Order Amount:</b> ₹50.00\n"
        "📅 <b>Order Date & Time:</b> <code>2026-11-23 14:55:00</code>\n"
        "📌 <b>Current Order Status:</b> 🆕 <b>NEW</b>\n\n"
        "<i>This is a test notification verifying your Group/Channel integration.</i>"
    )
    test_keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚙️ PROCESSING", callback_data="order_tg:test:proc"),
            InlineKeyboardButton("✅ COMPLETED", callback_data="order_tg:test:comp"),
        ],
        [
            InlineKeyboardButton("👁️ VIEW ORDER", callback_data="order_tg:test:view"),
        ]
    ])
    try:
        await bot.send_message(chat_id=chat_id, text=test_text, parse_mode=ParseMode.HTML, reply_markup=test_keyboard)
        res = f"✅ Test notification sent successfully to chat <code>{chat_id}</code>!"
    except Exception as e:
        res = f"❌ Failed to send test notification to <code>{chat_id}</code>: {html.escape(str(e))}"

    if context.user_data.get('admin_panel_message_id'):
        await edit_admin_panel(context, res, parse_mode=ParseMode.HTML, reply_markup=order_notify_config_keyboard())
    else:
        await update.effective_message.reply_text(res, parse_mode=ParseMode.HTML)


@admin_only
async def set_order_chat_command(update, context):
    if not context.args:
        return await update.effective_message.reply_text("Usage: /setorderchat CHAT_ID (or 'clear')")
    await apply_order_chat_id_setting(' '.join(context.args), update.effective_message, context)


@admin_only
async def set_order_bot_token_command(update, context):
    if not context.args:
        return await update.effective_message.reply_text("Usage: /setorderbottoken BOT_TOKEN (or 'default')")
    await apply_order_bot_token_setting(context.args[0], update.effective_message, context)


async def custom_notify_bot_loop(application):
    offset = 0
    while True:
        try:
            custom_token = setting('order_notify_bot_token', '').strip()
            if not custom_token or custom_token == BOT_TOKEN:
                await asyncio.sleep(5)
                continue

            from telegram import Bot
            bot = Bot(token=custom_token)
            updates = await bot.get_updates(offset=offset, timeout=5, allowed_updates=['callback_query'])
            for u in updates:
                offset = u.update_id + 1
                if u.callback_query:
                    asyncio.create_task(handle_order_tg_callback(u.callback_query, application))
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.debug("Custom notify bot polling: %s", e)
            await asyncio.sleep(5)


@admin_only
async def order_stats(update,context):
    counts={status:0 for status in ALL_ORDER_FILTERS if status!='all'}
    revenue_minor=0
    likes_delivered=0
    with db() as c:
        legacy_rows=c.execute(
            'SELECT status,payment_status,price_minor,manual_likes '
            'FROM autolike_orders').fetchall()
        shop_rows=c.execute(
            'SELECT status,payment_status,price_minor,likes '
            'FROM shop_orders').fetchall()
    for row in legacy_rows:
        counts[normalized_order_status(row['status'],'legacy')]+=1
        if (row['payment_status'] or '').lower() in {'paid','approved'}:
            revenue_minor+=row['price_minor'] or 0
        likes_delivered+=row['manual_likes'] or 0
    for row in shop_rows:
        counts[normalized_order_status(row['status'],'shop')]+=1
        if (row['payment_status'] or '').upper()=='PAID':
            revenue_minor+=row['price_minor'] or 0
        if row['status'].upper()=='COMPLETED':
            likes_delivered+=row['likes'] or 0
    total=len(legacy_rows)+len(shop_rows)
    await update.effective_message.reply_text(
        '📊 ALL-TIME ORDER STATISTICS\n\n'
        f'Total Orders: {total}\n'
        f'Pending Orders: {counts["pending"]}\n'
        f'Processing Orders: {counts["processing"]}\n'
        f'Completed Orders: {counts["completed"]}\n'
        f'Cancelled Orders: {counts["cancelled"]}\n'
        f'Failed Orders: {counts["failed"]}\n'
        f'Total Confirmed Revenue: {format_price_minor(revenue_minor)}\n'
        f'Total Likes Delivered: {likes_delivered:,}')


SHOP_STATUS_TRANSITIONS={
    'WAITING_FOR_SCREENSHOT':{'PENDING','PROCESSING','COMPLETED','CANCELLED'},
    'PAYMENT_PENDING':{'PENDING','PROCESSING','COMPLETED','CANCELLED'},
    'PENDING':{'PENDING','PROCESSING','COMPLETED','CANCELLED'},
    'PROCESSING':{'PENDING','PROCESSING','COMPLETED','CANCELLED'},
    'COMPLETED':{'PENDING','PROCESSING','CANCELLED'},
    'CANCELLED':{'PENDING','PROCESSING'},
}


def shop_status_keyboard(order):
    current = normalized_order_status(order['status'], 'shop')
    statuses = [
        ('PENDING', '⏳ Pending', KeyboardButtonStyle.SUCCESS if current=='pending' else KeyboardButtonStyle.PRIMARY),
        ('PROCESSING', '⚙️ Processing', KeyboardButtonStyle.SUCCESS if current=='processing' else KeyboardButtonStyle.PRIMARY),
        ('COMPLETED', '✅ Completed', KeyboardButtonStyle.SUCCESS if current=='completed' else KeyboardButtonStyle.PRIMARY),
        ('CANCELLED', '❌ Cancelled', KeyboardButtonStyle.DANGER if current=='cancelled' else KeyboardButtonStyle.PRIMARY),
    ]
    buttons = [
        InlineKeyboardButton(
            ('• ' if status.lower() == current else '') + label,
            callback_data=f"shop:status:{order['order_id']}:{status}",
            style=style)
        for status, label, style in statuses
    ]
    rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(
        '⬅️ Back to Admin Panel',callback_data='admin:menu',
        style=KeyboardButtonStyle.PRIMARY)])
    return InlineKeyboardMarkup(rows)


async def shop_order_info(message,order_id):
    with db() as c:
        order=c.execute(
            'SELECT * FROM shop_orders WHERE order_id=?',(order_id,)).fetchone()
    if not order:
        return await message.reply_text('Shop order not found.')
    username=f"@{order['username']}" if order['username'] else 'Not set'
    await message.reply_text(
        '🔎 SHOP ORDER DETAILS\n\n'
        f'Order ID: {order["order_id"]}\nCustomer: {order["full_name"]}\n'
        f'Telegram ID: {order["user_id"]}\nUsername: {username}\n'
        f'FF UID: {order["ff_uid"]}\nPackage: {shop_package_name(order["likes"])}\n'
        f'Amount: {format_price_minor(order["price_minor"])}\n'
        f'Order status: {order["status"]}\nPayment status: {order["payment_status"]}\n'
        f'Screenshot: {"Available" if order["screenshot_file_id"] else "Not submitted"}\n'
        f'Created: {order["created_at"]}\nReviewed: {order["reviewed_at"] or "Not reviewed"}\n'
        f'Reviewer ID: {order["reviewed_by"] or "—"}',
        reply_markup=shop_status_keyboard(order))


@admin_only
async def order_info(update,context):
    if len(context.args)!=1:
        return await update.effective_message.reply_text('Usage: /orderinfo ORDER_ID')
    await shop_order_info(update.effective_message,context.args[0].upper())


async def set_shop_order_status(q,order_id,new_status,bot,context):
    new_status = new_status.upper()
    if new_status not in {'PENDING','PROCESSING','COMPLETED','CANCELLED'}:
        await q.answer('Invalid order status.',show_alert=True)
        return
    with db() as c:
        order=c.execute(
            'SELECT * FROM shop_orders WHERE order_id=?',
            (order_id,)).fetchone()
        if not order:
            result='Shop order not found.'
        else:
            changed=c.execute(
                'UPDATE shop_orders SET status=?,updated_at=?,review_note=? '
                'WHERE order_id=?',
                (new_status,now(),f'Status changed to {new_status} by admin {q.from_user.id}',
                 order_id))
            result='updated' if changed.rowcount==1 else 'Order status changed; refresh and retry.'
    if result!='updated':
        await q.answer(result,show_alert=True)
        return
    notified = await send_order_status_notification(bot, order['user_id'], 'shop', order, new_status)
    notify = 'Customer notified.' if notified else 'Customer notification failed.'
    await q.answer(f'Order updated to {new_status.title()}. {notify}')
    with db() as c:
        updated_order = c.execute('SELECT * FROM shop_orders WHERE order_id=?', (order_id,)).fetchone()
    username = f"@{updated_order['username']}" if updated_order['username'] else 'Not set'
    details_text = (
        f'✅ Order {order_id} status updated to {new_status}. {notify}\n\n'
        '🔎 SHOP ORDER DETAILS\n\n'
        f'Order ID: {updated_order["order_id"]}\nCustomer: {updated_order["full_name"]}\n'
        f'Telegram ID: {updated_order["user_id"]}\nUsername: {username}\n'
        f'FF UID: {updated_order["ff_uid"]}\nPackage: {shop_package_name(updated_order["likes"])}\n'
        f'Amount: {format_price_minor(updated_order["price_minor"])}\n'
        f'Order status: {updated_order["status"]}\nPayment status: {updated_order["payment_status"]}\n'
        f'Screenshot: {"Available" if updated_order["screenshot_file_id"] else "Not submitted"}\n'
        f'Created: {updated_order["created_at"]}\nReviewed: {updated_order["reviewed_at"] or "Not reviewed"}\n'
        f'Reviewer ID: {updated_order["reviewed_by"] or "—"}'
    )
    try:
        await q.edit_message_text(
            details_text,
            reply_markup=shop_status_keyboard(updated_order))
    except TelegramError:
        log.exception('Could not update admin status message for order %s',order_id)


async def set_shop_order_status_from_callback(q,context):
    parts=q.data.split(':')
    if len(parts)!=4:
        await q.answer('Invalid order status action.',show_alert=True)
        return
    await set_shop_order_status(q,parts[2],parts[3],context.bot,context)


@admin_only
async def set_order_status_command(update,context):
    if len(context.args)!=2:
        return await update.effective_message.reply_text(
            'Usage: /setorderstatus ORDER_ID NEW|PROCESSING|COMPLETED|CANCELLED')
    raw_id=context.args[0].upper()
    new_status=context.args[1].upper()
    if new_status not in {'NEW','PENDING','PROCESSING','COMPLETED','CANCELLED'}:
        return await update.effective_message.reply_text(
            'Invalid status. Allowed values: NEW, PROCESSING, COMPLETED, CANCELLED')
    kind = 'legacy' if raw_id.startswith('AL-') or (raw_id.isdigit() and not raw_id.startswith('PH-')) else 'shop'
    order_id = raw_id.removeprefix('AL-')
    success, msg, updated_order, notify_ok = await update_order_status_unified(
        kind, order_id, new_status.lower(), update.effective_user, context
    )
    if not success:
        return await update.effective_message.reply_text(f"⚠️ {msg}")
    deliv = "Customer notified." if notify_ok else f"Customer notification: {msg}"
    badge = get_status_badge(new_status)
    ref = f"AL-{order_id}" if kind == 'legacy' else order_id
    await update.effective_message.reply_text(
        f"✅ Order {ref} updated to {badge}. {deliv}"
    )


PLAYER_PROFILE_FIELDS = {
    'ff_uid': ('Free Fire UID', 'Send the new numeric Free Fire UID (6–20 digits).'),
    'player_name': ('Player name', 'Send the new player name (1–64 characters).'),
    'ff_level': ('Player level', 'Send the new player level (1–1000).'),
    'region': ('Region', 'Send the new region code (no spaces, up to 32 characters).'),
}


def player_profile_edit_keyboard():
    fields = list(PLAYER_PROFILE_FIELDS)
    rows = [
        [
            InlineKeyboardButton(
                PLAYER_PROFILE_FIELDS[field][0],
                callback_data=f'admin:orderedit:field:{field}',
                style=KeyboardButtonStyle.PRIMARY)
            for field in fields[index:index + 2]
        ]
        for index in range(0, len(fields), 2)
    ]
    rows.append([
        InlineKeyboardButton('⬅️ Admin Panel', callback_data='admin:menu')
    ])
    return InlineKeyboardMarkup(rows)


def player_profile_editor_data(uid):
    with db() as c:
        account = c.execute(
            'SELECT * FROM ff_accounts WHERE ff_uid=?', (uid,)).fetchone()
        autolike = c.execute(
            'SELECT * FROM autolike_orders WHERE ff_uid=? ORDER BY id DESC LIMIT 1',
            (uid,)).fetchone()
        shop = c.execute(
            'SELECT * FROM shop_orders WHERE ff_uid=? ORDER BY created_at DESC LIMIT 1',
            (uid,)).fetchone()
        duration = c.execute(
            'SELECT * FROM duration_order_requests WHERE ff_uid=? ORDER BY id DESC LIMIT 1',
            (uid,)).fetchone()
        customer_request = c.execute(
            'SELECT * FROM customer_order_requests WHERE ff_uid=? ORDER BY id DESC LIMIT 1',
            (uid,)).fetchone()
        counts = {
            'AutoLike orders': c.execute(
                'SELECT COUNT(*) FROM autolike_orders WHERE ff_uid=?', (uid,)
            ).fetchone()[0],
            'Duration requests': c.execute(
                'SELECT COUNT(*) FROM duration_order_requests WHERE ff_uid=?', (uid,)
            ).fetchone()[0],
            'Shop orders': c.execute(
                'SELECT COUNT(*) FROM shop_orders WHERE ff_uid=?', (uid,)
            ).fetchone()[0],
            'Customer requests': c.execute(
                'SELECT COUNT(*) FROM customer_order_requests WHERE ff_uid=?', (uid,)
            ).fetchone()[0],
        }

    if not account and not autolike and not shop and not duration and not customer_request:
        return None

    player_name = (
        (account['player_name'] if account else None)
        or (autolike['player_name'] if autolike else None)
        or (shop['player_name'] if shop else None)
        or (duration['player_name'] if duration else None)
        or 'Not set')
    ff_level = (
        (account['ff_level'] if account else None)
        or (autolike['ff_level'] if autolike else None)
        or (shop['ff_level'] if shop else None)
        or (duration['ff_level'] if duration else None)
        or 'Not set')
    region = (
        (account['region'] if account else None)
        or (autolike['region'] if autolike else None)
        or 'Not set')
    user_id = (
        account['user_id'] if account
        else autolike['user_id'] if autolike
        else shop['user_id'] if shop
        else duration['user_id'] if duration
        else customer_request['user_id'])
    records = ', '.join(
        f'{count} {label.lower()}' for label, count in counts.items() if count)
    return (
        f'🪪 PLAYER PROFILE\n\n'
        f'UID: {uid}\n'
        f'Player name: {player_name}\n'
        f'Level: {ff_level}\n'
        f'Region: {region}\n'
        f'Telegram owner ID: {user_id}\n'
        f'Linked records: {records or "Registered profile only"}'
    )


async def show_player_profile_editor(message, context, uid, notice=None):
    text = player_profile_editor_data(uid)
    if text is None:
        context.user_data.pop('order_info_edit_uid', None)
        text = f'No registered player profile or order was found for UID {uid}.'
        if context.user_data.get('admin_panel_message_id'):
            return await edit_admin_panel(context, text)
        return await message.reply_text(text)
    context.user_data['order_info_edit_uid'] = uid
    if notice:
        text = f'{notice}\n\n{text}'
    keyboard = player_profile_edit_keyboard()
    if context.user_data.get('admin_panel_message_id'):
        return await edit_admin_panel(context, text, reply_markup=keyboard)
    await message.reply_text(text, reply_markup=keyboard)


@admin_only
async def edit_order_info(update, context):
    if len(context.args) > 1:
        context.user_data['awaiting_order_info_uid'] = True
        return await update.effective_message.reply_text(
            'Send only the numeric Free Fire UID to continue.')
    if not context.args:
        context.user_data['awaiting_order_info_uid'] = True
        return await update.effective_message.reply_text(
            'Send only the numeric Free Fire UID to open its player information.',
            reply_markup=admin_cancel_keyboard())
    uid = context.args[0].strip()
    if not uid.isascii() or not uid.isdigit() or not 6 <= len(uid) <= 20:
        context.user_data['awaiting_order_info_uid'] = True
        return await update.effective_message.reply_text(
            'UID must contain 6–20 digits. Send only the UID to continue.')
    await show_player_profile_editor(update.effective_message, context, uid)


async def handle_player_profile_edit_callback(action, q, context):
    parts = action.split(':')
    uid = context.user_data.get('order_info_edit_uid')
    if not uid:
        await q.answer('Start again by sending a UID.', show_alert=True)
        return
    if action == 'orderedit:profile':
        await q.answer()
        return await show_player_profile_editor(q.message, context, uid)
    if len(parts) != 3:
        await q.answer('Unknown player information action.', show_alert=True)
        return
    field = parts[2] if parts[1] == 'field' else None
    if field not in PLAYER_PROFILE_FIELDS:
        await q.answer('Unknown player information field.', show_alert=True)
        return
    context.user_data['awaiting_order_info_edit'] = field
    await q.answer()
    await edit_admin_panel(
        context,
        f'UID: {uid}\n{PLAYER_PROFILE_FIELDS[field][1]}',
        reply_markup=admin_cancel_keyboard())


async def handle_player_profile_edit_input(update, context):
    source_message = update.effective_message
    message = (
        AdminPanelMessageProxy(context, source_message)
        if context.user_data.get('admin_panel_message_id') else source_message)
    field = context.user_data.get('awaiting_order_info_edit')
    old_uid = context.user_data.get('order_info_edit_uid')
    if field not in PLAYER_PROFILE_FIELDS or not old_uid:
        context.user_data.pop('awaiting_order_info_edit', None)
        return await message.reply_text(
            'The profile edit session expired. Start again with Edit Order Info.')

    raw = (message.text or '').strip()
    value = raw
    if field == 'ff_uid':
        if not raw.isascii() or not raw.isdigit() or not 6 <= len(raw) <= 20:
            return await message.reply_text(
                'UID must contain 6–20 digits. Send the new UID.',
                reply_markup=admin_cancel_keyboard())
    elif field == 'player_name':
        if not raw or len(raw) > 64 or any(ord(char) < 32 for char in raw):
            return await message.reply_text(
                'Player name must be 1–64 characters. Send the new name.',
                reply_markup=admin_cancel_keyboard())
    elif field == 'ff_level':
        if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 1000:
            return await message.reply_text(
                'Level must be a whole number from 1 to 1000. Send the new level.',
                reply_markup=admin_cancel_keyboard())
        value = int(raw)
    elif field == 'region':
        if not raw or len(raw) > 32 or any(char.isspace() for char in raw):
            return await message.reply_text(
                'Region must be 1–32 characters with no spaces. Send the region code.',
                reply_markup=admin_cancel_keyboard())
        value = raw.upper()

    new_uid = str(value) if field == 'ff_uid' else old_uid
    user_id = update.effective_user.id
    timestamp = now()
    uid_conflict = False
    with db() as c:
        if field == 'ff_uid' and new_uid != old_uid:
            uid_conflict = any(
                c.execute(
                    f'SELECT 1 FROM {table} WHERE ff_uid=? LIMIT 1',
                    (new_uid,)).fetchone()
                for table in (
                    'ff_accounts', 'autolike_orders', 'duration_order_requests',
                    'customer_order_requests', 'shop_orders', 'like_update_reports'))
        if not uid_conflict:
            order_rows = c.execute(
                'SELECT id FROM autolike_orders WHERE ff_uid=?', (old_uid,)
            ).fetchall()
            if field == 'ff_uid':
                for table in (
                        'ff_accounts', 'autolike_orders', 'duration_order_requests',
                        'customer_order_requests', 'shop_orders', 'like_update_reports'):
                    c.execute(
                        f'UPDATE {table} SET ff_uid=? WHERE ff_uid=?',
                        (new_uid, old_uid))
            else:
                c.execute(
                    f'UPDATE ff_accounts SET {field}=? WHERE ff_uid=?',
                    (value, old_uid))
                c.execute(
                    f'UPDATE autolike_orders SET {field}=? WHERE ff_uid=?',
                    (value, old_uid))
                if field in ('player_name', 'ff_level'):
                    c.execute(
                        f'UPDATE duration_order_requests SET {field}=? WHERE ff_uid=?',
                        (value, old_uid))
                    c.execute(
                        f'UPDATE shop_orders SET {field}=? WHERE ff_uid=?',
                        (value, old_uid))
            for row in order_rows:
                c.execute(
                    'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
                    'VALUES(?,?,?,?,?)',
                    (row['id'], 'player_profile_edited',
                     f'{PLAYER_PROFILE_FIELDS[field][0]} changed from {old_uid} to {new_uid}.'
                     if field == 'ff_uid'
                     else f'{PLAYER_PROFILE_FIELDS[field][0]} updated.',
                     user_id, timestamp))

    if uid_conflict:
        return await message.reply_text(
            f'UID {new_uid} is already linked to a profile or order. Choose another UID.',
            reply_markup=admin_cancel_keyboard())

    context.user_data.pop('awaiting_order_info_edit', None)
    await show_player_profile_editor(
        message, context, new_uid,
        notice=f'✅ {PLAYER_PROFILE_FIELDS[field][0]} updated.')


PAYMENT_HISTORY_FILTERS={
    'all':None,
    'pending':"status='PAYMENT_PENDING'",
    'approved':"payment_status='PAID'",
    'rejected':"payment_status='REJECTED'",
}


async def show_shop_payment_history(message,filter_name='all',edit=False):
    if filter_name not in PAYMENT_HISTORY_FILTERS:
        filter_name='all'
    condition=PAYMENT_HISTORY_FILTERS[filter_name]
    query=(
        'SELECT order_id,user_id,username,ff_uid,likes,price_minor,status,payment_status,'
        'screenshot_file_id,created_at,reviewed_at,reviewed_by FROM shop_orders')
    if condition:
        query+=' WHERE '+condition
    query+=' ORDER BY created_at DESC LIMIT 10'
    with db() as c:
        rows=c.execute(query).fetchall()
    if rows:
        entries=[]
        for row in rows:
            entries.append(
                f"{row['order_id']} · TG {row['user_id']} "
                f"(@{row['username'] or '—'}) · UID {row['ff_uid']} · "
                f"{row['likes']:,} likes · {format_price_minor(row['price_minor'])}\n"
                f"Status: {row['status']} / {row['payment_status']} · "
                f"Screenshot: {'Yes' if row['screenshot_file_id'] else 'No'} · "
                f"Created: {row['created_at']} · Reviewed: {row['reviewed_at'] or '—'} "
                f"by {row['reviewed_by'] or '—'}")
        text=f'📊 PAYMENT HISTORY — {filter_name.upper()}\n\n'+'\n\n'.join(entries)
    else:
        text=f'📊 PAYMENT HISTORY — {filter_name.upper()}\n\nNo matching shop payments.'
    keyboard=InlineKeyboardMarkup([
        [InlineKeyboardButton(
            label,callback_data=f'shop:history:{key}',
            style=KeyboardButtonStyle.SUCCESS if key==filter_name
            else KeyboardButtonStyle.PRIMARY)]
        for key,label in (
            ('pending','⏳ Pending'),('approved','✅ Approved'),
            ('rejected','❌ Rejected'),('all','📋 All'))
    ]+[[
        InlineKeyboardButton(
            '⬅️ Back to Admin Panel',callback_data='admin:menu',
            style=KeyboardButtonStyle.PRIMARY)
    ]])
    if edit:
        return await message.edit_text(text,reply_markup=keyboard)
    return await message.reply_text(text,reply_markup=keyboard)


@admin_only
async def payment_history(update,context):
    filter_name=context.args[0].lower() if context.args else 'all'
    if filter_name not in PAYMENT_HISTORY_FILTERS:
        return await update.effective_message.reply_text(
            'Usage: /paymenthistory [pending|approved|rejected|all]')
    await show_shop_payment_history(update.effective_message,filter_name)


@admin_only
async def payment_orders_pending(update,context):
    return await pending_payments(update,context)


@admin_only
async def setupi(update,context):
    if len(context.args)!=1:
        return await update.message.reply_text('Usage: /setupi UPI_ID (example: /setupi phantom@upi)')
    upi_id=context.args[0].strip()
    if (
        len(upi_id)>127
        or not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9._-]{0,62}@[A-Za-z0-9][A-Za-z0-9.-]{1,62}',
            upi_id)
    ):
        return await update.message.reply_text(
            'Invalid UPI ID. Use a valid handle such as phantom@upi.')
    set_setting('upi_id',upi_id)
    await update.message.reply_text(
        f'✅ <b>UPI ID saved:</b> <code>{html.escape(upi_id)}</code>\n\n'
        'Future checkouts will show this UPI ID (with one-tap copy button) and automatically display the payment QR code.\n\n'
        '💡 <b>Permanent Railway Persistence:</b>\n'
        'This UPI ID is saved in database and persistent backup. To make it 100% permanent across all Railway redeploys, '
        'you can also set it in <b>Railway Dashboard → Variables</b>:\n'
        f'<code>UPI_ID = {html.escape(upi_id)}</code>',
        parse_mode=ParseMode.HTML)


@admin_only
async def showupi(update,context):
    upi_id=setting('upi_id').strip()
    source = "Database"
    env_upi = os.getenv('UPI_ID', '').strip() or os.getenv('DEFAULT_UPI_ID', '').strip()
    if env_upi and env_upi == upi_id:
        source = "Railway Variables / Environment"
    elif os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'persistent_settings.json')):
        source = "Database & Persistent Backup"
    if upi_id:
        await update.message.reply_text(
            f'🏦 <b>Configured UPI ID:</b> <code>{html.escape(upi_id)}</code>\n'
            f'<i>(Source: {source} · Tap to copy)</i>',
            parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text(
            'No UPI ID is configured.\n'
            'Use <code>/setupi UPI_ID</code> in bot OR set <code>UPI_ID=your_id@upi</code> in Railway Variables.',
            parse_mode=ParseMode.HTML)


@admin_only
async def removeupi(update,context):
    with db() as c:
        cur=c.execute("DELETE FROM settings WHERE key='upi_id'")
    save_setting_to_backup('upi_id', '')
    await update.message.reply_text(
        '✅ UPI ID removed. New orders cannot check out until one is configured.'
        if cur.rowcount else 'No UPI ID is configured.')


@admin_only
async def setscanner(update,context):
    message=update.effective_message
    source=getattr(message,'reply_to_message',None)
    file_id=payment_qr_file_id_from_message(source) if source else None
    if not file_id:
        context.user_data['awaiting_payment_qr_upload']=True
        return await message.reply_text(
            '📸 Please upload the new payment QR as a photo or image file. '
            'The existing QR will stay active until a valid image is received. '
            'You can also reply to an existing QR image with /setscanner.')
    set_setting('payment_qr_file_id',file_id)
    await message.reply_text(
        '✅ Payment QR saved. Future orders will use the new QR; existing orders keep their saved QR.')


@admin_only
async def showscanner(update,context):
    file_id=setting('payment_qr_file_id').strip()
    upi_id=setting('upi_id').strip()
    if file_id:
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=file_id,
                caption='Configured Payment QR (Custom Scanner)')
            return await update.message.reply_text('✅ Current payment QR sent above.')
        except TelegramError:
            try:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=file_id,
                    caption='Configured Payment QR (Custom Scanner Document)')
                return await update.message.reply_text('✅ Current payment QR sent above.')
            except TelegramError:
                log.exception('Could not preview the configured payment QR.')
    if upi_id:
        pay_url=upi_payment_url(upi_id, 10000, 'SAMPLE')
        qr_data=generate_upi_qr_bytes(pay_url)
        if qr_data:
            try:
                await context.bot.send_photo(
                    chat_id=update.effective_chat.id,
                    photo=InputFile(io.BytesIO(qr_data), filename='auto_upi_qr.png'),
                    caption=f'ℹ️ Custom scanner image is not uploaded.\nAuto-generated dynamic QR is active for: {upi_id}')
                return await update.message.reply_text('✅ Dynamic UPI QR sent above.')
            except TelegramError:
                pass
    if not file_id and not upi_id:
        await update.message.reply_text('No payment QR or UPI ID is configured. Use /setupi to set your UPI ID.')
    else:
        await update.message.reply_text('❌ Could not preview QR code. Use /setupi or /setscanner to reconfigure.')


@admin_only
async def removescanner(update,context):
    with db() as c:
        cur=c.execute("DELETE FROM settings WHERE key='payment_qr_file_id'")
    save_setting_to_backup('payment_qr_file_id', '')
    await update.message.reply_text(
        '✅ Payment QR removed. New orders cannot check out until a QR is configured; '
        'existing orders keep their saved QR.'
        if cur.rowcount else 'No payment QR is configured.')


@admin_only
async def price_list_admin(update,context):
    await update.message.reply_text(price_list_text())


async def public_price_list(update,context):
    await update.effective_message.reply_text(price_list_text())


@admin_only
async def pending_order_requests(update,context):
    with db() as c:
        legacy_rows=c.execute(
            "SELECT id,user_id,ff_uid,target_likes,price_minor,created_at "
            "FROM customer_order_requests WHERE status='pending' ORDER BY id LIMIT 20").fetchall()
        duration_rows=c.execute(
            "SELECT id,user_id,ff_uid,duration_days,likes_per_day,target_likes,price_minor "
            "FROM duration_order_requests WHERE status='pending' ORDER BY id LIMIT 20").fetchall()
    if not legacy_rows and not duration_rows:
        return await update.message.reply_text('There are no pending customer order requests.')
    lines=['🧾 PENDING CUSTOMER ORDER REQUESTS']
    buttons=[]
    for row in duration_rows:
        lines.append(
            f"AutoLike #{row['id']} · User {row['user_id']} · UID {row['ff_uid']} · "
            f"{row['duration_days']} days · {row['target_likes']:,} target likes · "
            f"{format_price_minor(row['price_minor'])}")
        buttons.append([
            InlineKeyboardButton(
                f"✅ Accept #{row['id']}",
                callback_data=f"durationreq:accept:{row['id']}",
                style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton(
                f"❌ Reject #{row['id']}",
                callback_data=f"durationreq:reject:{row['id']}",
                style=KeyboardButtonStyle.DANGER),
        ])
    for row in legacy_rows:
        lines.append(
            f"Legacy #{row['id']} · User {row['user_id']} · UID {row['ff_uid']} · "
            f"{row['target_likes']:,} likes · {format_price_minor(row['price_minor'])}")
        buttons.append([
            InlineKeyboardButton(
                f"Confirm legacy #{row['id']}",
                callback_data=f"orderreq:confirm:{row['id']}",
                style=KeyboardButtonStyle.SUCCESS),
            InlineKeyboardButton(
                f"Reject legacy #{row['id']}",
                callback_data=f"orderreq:reject:{row['id']}",
                style=KeyboardButtonStyle.DANGER),
        ])
    lines.append('Verify payment manually before accepting a request.')
    await update.message.reply_text(
        '\n'.join(lines),reply_markup=InlineKeyboardMarkup(buttons))


@admin_only
async def set_autolike(update,context):
    a=context.args
    if len(a)<4: return await update.message.reply_text('Usage: /setautolike FF_UID LIKES USER_TG_ID PLAYER_NAME')
    uid=a[0]
    if not uid.isdigit(): return await update.message.reply_text('FF_UID must be numeric.')
    try: likes=int(a[1]); target=int(a[2])
    except ValueError: return await update.message.reply_text('LIKES and USER_TG_ID must be numbers.')
    if likes <= 0 or target <= 0: return await update.message.reply_text('LIKES and USER_TG_ID must be positive.')
    name=' '.join(a[3:])
    with db() as c:
        c.execute('INSERT INTO ff_accounts(ff_uid,user_id,player_name,created_at) VALUES(?,?,?,?) ON CONFLICT(ff_uid) DO UPDATE SET user_id=excluded.user_id,player_name=excluded.player_name',(uid,target,name,now()))
        cur=c.execute('INSERT INTO autolike_orders(ff_uid,user_id,player_name,target_likes,created_at) VALUES(?,?,?,?,?)',(uid,target,name,likes,now()))
        c.execute('INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',(cur.lastrowid,'registered',f'Target: {likes}',update.effective_user.id,now()))
    note=(f'🥂 PHANTOM AUTOLIKE ORDER\n\nPlayer: {name}\nFF UID: {uid}\n'
          f'Target likes: {likes:,}\nStatus: Order registered\n'
          'Likes are not automatically delivered by this bot.')
    try: await context.bot.send_message(target,note)
    except Exception as e: return await update.message.reply_text(f'Order saved, but buyer DM failed: {e}')
    await update.message.reply_text('✅ Order registered and buyer notified. No likes have been delivered by the bot.')


@admin_only
async def update_likes(update, context):
    if len(context.args)!=2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        return await update.message.reply_text('Usage: /updatelikes FF_UID MANUALLY_REPORTED_LIKES')
    uid,likes=context.args[0],int(context.args[1])
    with db() as c:
        order=c.execute("SELECT * FROM autolike_orders WHERE ff_uid=? AND status IN ('pending','in_progress') ORDER BY id DESC LIMIT 1",(uid,)).fetchone()
        if not order: return await update.message.reply_text('No active order found for this UID.')
        if likes < order['manual_likes'] or likes > order['target_likes']:
            return await update.message.reply_text(f"Reported likes must be between {order['manual_likes']} and {order['target_likes']}.")
        c.execute("UPDATE autolike_orders SET manual_likes=?,status='in_progress' WHERE id=?",(likes,order['id']))
        c.execute('INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',(order['id'],'manual_progress',f'Reported {likes} of {order["target_likes"]}',update.effective_user.id,now()))
    notice=(f'📈 Order progress update for FF UID {uid}: admin-reported {likes:,} of '
            f'{order["target_likes"]:,} likes. Please verify in-game. The bot does not deliver or verify likes.')
    try: await context.bot.send_message(order['user_id'],notice)
    except Exception as e: log.warning('Progress notice failed for order %s: %s',order['id'],e)
    await update.message.reply_text('✅ Manual progress recorded. Buyer notice attempted; this bot does not deliver likes.')


@admin_only
async def automatic_uid_update(update,context):
    if not command_enabled('automatic_uid_update'):
        await update.effective_message.reply_text(
            '⚠️ Automatic UID Update is OFF. Turn it on in Admin Panel > '
            'AUTOMATION & DELIVERY.')
        return
    context.user_data['awaiting_like_success_report']=True
    await update.effective_message.reply_text(
        '⚡ AUTOMATIC UID UPDATE\n\n'
        'Send the Like Update details in any order, with these labels:\n'
        'Player: Example\n'
        'UID: 1234567890\n'
        'Region: IND\n'
        'Before Likes: 1,500\n'
        'After Likes: 2,500\n'
        'Likes Given: +1,000\n\n'
        'The report preview will be generated automatically. Use Cancel in the '
        'admin panel to leave this workflow.')


SMALL_CAPS_MAP = {
    'ᴀ': 'a', 'ʙ': 'b', 'ᴄ': 'c', 'ᴅ': 'd', 'ᴇ': 'e', 'ꜰ': 'f', 'ɢ': 'g',
    'ʜ': 'h', 'ɪ': 'i', 'ᴊ': 'j', 'ᴋ': 'k', 'ʟ': 'l', 'ᴍ': 'm', 'ɴ': 'n',
    'ᴏ': 'o', 'ᴘ': 'p', 'ǫ': 'q', 'ʀ': 'r', 'ꜱ': 's', 'ᴛ': 't', 'ᴜ': 'u',
    'ᴠ': 'v', 'ᴡ': 'w', 'x': 'x', 'ʏ': 'y', 'ᴢ': 'z',
}


class SignedInt(int):
    def __new__(cls, val):
        if isinstance(val, str):
            clean = val.strip().replace(',', '')
            return super().__new__(cls, int(clean))
        return super().__new__(cls, val)

    def __str__(self):
        return f"+{int(self)}" if self >= 0 else str(int(self))

    def __repr__(self):
        return f"+{int(self)}" if self >= 0 else str(int(self))

    def __eq__(self, other):
        if isinstance(other, str):
            return str(self) == other or str(int(self)) == other
        return super().__eq__(other)

    def __format__(self, spec):
        return int(self).__format__(spec)


class ParsedLikeUpdate(dict):
    _ALIASES = {
        'player': 'player_name',
        'player_name': 'player_name',
        'uid': 'ff_uid',
        'ff_uid': 'ff_uid',
        'region': 'region',
        'server': 'region',
        'before': 'before_likes',
        'before_likes': 'before_likes',
        'after': 'after_likes',
        'after_likes': 'after_likes',
        'gained': 'likes_given',
        'likes_given': 'likes_given',
    }

    def __getitem__(self, key):
        c = self._normalize_key(key)
        if super().__contains__(c):
            return super().__getitem__(c)
        return super().__getitem__(key)

    def get(self, key, default=None):
        c = self._normalize_key(key)
        if super().__contains__(c):
            return super().get(c, default)
        return super().get(key, default)

    def __contains__(self, key):
        c = self._normalize_key(key)
        return super().__contains__(c) or super().__contains__(key)

    @staticmethod
    def _normalize_key(key):
        if not isinstance(key, str):
            return key
        k = key.lower().strip().replace(' ', '_').replace('-', '_')
        return ParsedLikeUpdate._ALIASES.get(k, key)


def normalize_like_update_text_for_labels(text):
    t = unicodedata.normalize('NFKC', text)
    return ''.join(SMALL_CAPS_MAP.get(c, c) for c in t)


LIKE_UPDATE_FIELD_DEFINITIONS = [
    ('player_name', 'Player', [r'player\s*name', r'players?', r'name']),
    ('ff_uid', 'UID', [r'free\s*fire\s*uid', r'ff\s*uid', r'ffuid', r'uid']),
    ('region', 'Region', [r'server\s*/\s*region', r'server', r'region']),
    ('before_likes', 'Before Likes', [r'before\s*likes?', r'before']),
    ('after_likes', 'After Likes', [r'after\s*likes?', r'after']),
    ('likes_given', 'Likes Given', [
        r'likes?\s*given', r'likes?\s*gained', r'gained\s*likes?',
        r'given\s*likes?', r'likes?\s*added', r'added\s*likes?',
        r'likes?\s*sent', r'sent\s*likes?', r'gained', r'given', r'added'
    ]),
]


def parse_like_update_details(text):
    if not text or not str(text).strip():
        return None, ['Player', 'UID', 'Region', 'Before Likes', 'After Likes', 'Likes Given'], 'Empty update message.'

    lines = [l.strip() for l in re.split(r'[\r\n|]+', str(text)) if l.strip()]
    raw_found = {}

    for raw_line in lines:
        norm = normalize_like_update_text_for_labels(raw_line)
        for key, label, patterns in LIKE_UPDATE_FIELD_DEFINITIONS:
            if key in raw_found:
                continue
            matched = False
            for pat in patterns:
                m = re.search(rf'^[^\w]*\b({pat})\b[\s:;=\|~✦★»►▶➤『』亗【】\[\]\(\)*_#]*(.*)$', norm, re.IGNORECASE)
                if m:
                    val_start = m.start(2)
                    raw_val = raw_line[val_start:].strip()
                    clean_val = re.sub(r'^[\s:;=\|~✦★»►▶➤『』亗【】\[\]\(\)*_#]+', '', raw_val).strip()
                    raw_found[key] = clean_val
                    matched = True
                    break
            if matched:
                break

    missing = []
    for key, label, _ in LIKE_UPDATE_FIELD_DEFINITIONS:
        if key not in raw_found or not raw_found[key]:
            missing.append(label)

    if missing:
        missing_str = ', '.join(missing)
        return None, missing, f'Missing required field(s): {missing_str}'

    # Process Player
    player = re.sub(r'[\s~✦★»►▶➤『』亗【】\[\]\(\)*_#]+$', '', raw_found['player_name']).strip()
    if not player or len(player) > 64:
        return None, ['Player'], 'Invalid Player Name.'

    # Process UID
    uid_norm = unicodedata.normalize('NFKC', raw_found['ff_uid'])
    uid_m = re.search(r'\d{6,20}', uid_norm)
    if not uid_m:
        return None, ['UID'], 'Invalid UID. UID must be 6 to 20 digits.'
    uid = uid_m.group(0)

    # Process Region
    reg_norm = unicodedata.normalize('NFKC', raw_found['region'])
    reg = re.sub(r'(?i)\b(?:region|server|servers)\b', '', reg_norm)
    reg = re.sub(r'^[\s:;=\-|~✦★•»►▶➤『』亗【】\[\]\(\)*_#]+', '', reg)
    reg = re.sub(r'[\s:;=\-|~✦★•»►▶➤『』亗【】\[\]\(\)*_#]+$', '', reg).strip()
    if not reg or len(reg) > 32:
        return None, ['Region'], 'Invalid Region.'

    # Process Before Likes
    b_norm = unicodedata.normalize('NFKC', raw_found['before_likes'])
    b_m = re.search(r'\d[\d,]*', b_norm)
    if not b_m:
        return None, ['Before Likes'], 'Invalid Before Likes number.'
    before_likes = int(b_m.group(0).replace(',', ''))

    # Process After Likes
    a_norm = unicodedata.normalize('NFKC', raw_found['after_likes'])
    a_m = re.search(r'\d[\d,]*', a_norm)
    if not a_m:
        return None, ['After Likes'], 'Invalid After Likes number.'
    after_likes = int(a_m.group(0).replace(',', ''))

    # Process Likes Given
    g_norm = unicodedata.normalize('NFKC', raw_found['likes_given'])
    g_m = re.search(r'([+-]?\s*\d[\d,]*)', g_norm)
    if not g_m:
        return None, ['Likes Given'], 'Invalid Likes Given number.'
    likes_given_raw = g_m.group(1).replace(' ', '')
    likes_given = SignedInt(likes_given_raw)

    if before_likes < 0:
        return None, ['Before Likes'], 'Before Likes cannot be negative.'
    if after_likes < before_likes:
        return None, ['After Likes'], 'After Likes cannot be less than Before Likes.'
    if int(likes_given) <= 0:
        return None, ['Likes Given'], 'Likes Given must be greater than 0.'

    result = ParsedLikeUpdate({
        'player_name': player,
        'ff_uid': uid,
        'region': reg,
        'before_likes': before_likes,
        'after_likes': after_likes,
        'likes_given': likes_given,
    })
    return result, [], None


def parse_like_update_source(text):
    res, _, _ = parse_like_update_details(text)
    return res


def like_update_identifier(update,message):
    update_id=getattr(update,'update_id',None)
    if update_id is not None:
        return f'tg-update:{update_id}'
    chat_id=getattr(message,'chat_id',None)
    message_id=getattr(message,'message_id',None)
    if chat_id is not None and message_id is not None:
        return f'tg-message:{chat_id}:{message_id}'
    raise ValueError('Telegram update has no stable identifier.')


async def handle_like_success_report(update,context,preparsed_source=None):
    message=update.effective_message
    source=preparsed_source or parse_like_update_source(message.text or message.caption or '')
    if not source:
        return False
    result_message=None
    with db() as c:
        account=c.execute(
            'SELECT * FROM ff_accounts WHERE ff_uid=?',(source['ff_uid'],)).fetchone()
        if not account:
            result_message=(
                f"⚠️ UID {source['ff_uid']} is not registered. No report was created.")
        if not result_message:
            order=c.execute(
                "SELECT * FROM autolike_orders WHERE ff_uid=? "
                "AND status IN ('pending','in_progress') ORDER BY id DESC LIMIT 1",
                (source['ff_uid'],)).fetchone()
            if not order or not order['target_likes'] or int(order['target_likes'])<=0:
                result_message=(
                    f"⚠️ No active AutoLike order exists for UID {source['ff_uid']}.")
        if not result_message:
            update_id=like_update_identifier(update,message)
            duplicate=c.execute(
                'SELECT report_id FROM processed_like_updates WHERE update_id=?',
                (update_id,)).fetchone()
            if duplicate:
                result_message=(
                    f"ℹ️ This Telegram update was already processed "
                    f"(report {duplicate['report_id']}); progress was not counted again.")
        if not result_message:
            target=int(order['target_likes'])
            previous_delivered=order['manual_likes']
            likes_given_val=int(source['likes_given'])
            total_delivered=min(target,previous_delivered+likes_given_val)
            remaining=max(target-total_delivered,0)
            progress=round(total_delivered*100/target,1)
            target_completed=total_delivered>=target
            player_name=account['player_name'] or source['player_name']
            region=source['region'] or account['region'] or '—'
            ff_level=account['ff_level'] or order['ff_level'] or '—'
            report_template=setting(
                'like_update_template_active',DEFAULT_LIKE_UPDATE_TEMPLATE)
            report=render_template(report_template,{
                'player_name':player_name,
                'ff_uid':source['ff_uid'],
                'region':region,
                'ff_level':str(ff_level),
                'before_likes':f"{int(source['before_likes']):,}",
                'after_likes':f"{int(source['after_likes']):,}",
                'likes_given':f"{likes_given_val:,}",
                'total_likes_given':f"{total_delivered:,}",
                'target_likes':f'{target:,}',
                'progress':f'{progress:g}',
                'remaining':f'{remaining:,}',
            })
            if target_completed:
                report += '\n\n🎯 TARGET REACHED'
            report_id=uuid.uuid4().hex[:12].upper()
            source_chat_id=getattr(message,'chat_id',None)
            source_message_id=getattr(message,'message_id',None)
            inserted=c.execute(
                'INSERT OR IGNORE INTO processed_like_updates('
                'update_id,source_chat_id,source_message_id,order_id,report_id,processed_at) '
                'VALUES(?,?,?,?,?,?)',
                (update_id,source_chat_id,source_message_id,order['id'],report_id,now()))
            if not inserted.rowcount:
                previous=c.execute(
                    'SELECT report_id FROM processed_like_updates WHERE update_id=?',
                    (update_id,)).fetchone()
                result_message=(
                    f"ℹ️ This Telegram update was already processed "
                    f"(report {previous['report_id']}); progress was not counted again.")
            else:
                updated=c.execute(
                    "UPDATE autolike_orders SET manual_likes=?,status='in_progress' "
                    "WHERE id=? AND status IN ('pending','in_progress')",
                    (total_delivered,order['id']))
                if not updated.rowcount:
                    c.execute(
                        'DELETE FROM processed_like_updates WHERE update_id=?',
                        (update_id,))
                    result_message='⚠️ The order is no longer active. No progress was recorded.'
                else:
                    c.execute(
                        'INSERT INTO order_events(order_id,event_type,details,created_by,created_at) '
                        'VALUES(?,?,?,?,?)',
                        (order['id'],'automatic_like_update',
                         f"Source reported +{likes_given_val}; previous "
                         f"{previous_delivered}/{target}; total {total_delivered}/{target}; "
                         f"remaining {remaining}; target_completed={int(target_completed)}",
                         update.effective_user.id,now()))
                    c.execute(
                        'INSERT INTO like_update_reports('
                        'report_id,order_id,ff_uid,admin_id,user_id,report_text,'
                        'previous_delivered,total_delivered,remaining,progress_percent,'
                        'target_completed,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                        (report_id,order['id'],source['ff_uid'],
                         update.effective_user.id,account['user_id'],report,
                         previous_delivered,total_delivered,remaining,progress,
                         int(target_completed),now()))
    if result_message:
        await message.reply_text(result_message)
        return True
    keyboard=InlineKeyboardMarkup([
        [InlineKeyboardButton(
            '👤 Send to Customer',
            callback_data=f'like_report:customer:{report_id}',
            style=KeyboardButtonStyle.SUCCESS)],
        [InlineKeyboardButton(
            '📢 Forward to Group',
            callback_data=f'like_report:group:{report_id}',
            style=KeyboardButtonStyle.PRIMARY)],
        [InlineKeyboardButton(
            '🚀 Send to Both',
            callback_data=f'like_report:both:{report_id}',
            style=KeyboardButtonStyle.SUCCESS)],
    ])
    await message.reply_text(report,reply_markup=keyboard)
    return True


def claim_like_update_delivery(report_id,destination):
    with db() as c:
        row=c.execute(
            'SELECT * FROM like_update_deliveries '
            'WHERE report_id=? AND destination=?',(report_id,destination)).fetchone()
        if row and row['status'] in {'sent','sending','unknown'}:
            return row['status']
        if row:
            updated=c.execute(
                "UPDATE like_update_deliveries SET status='sending',attempts=attempts+1,"
                'last_error=NULL,started_at=? WHERE id=? AND status=?',
                (now(),row['id'],row['status']))
            if not updated.rowcount:
                return 'sending'
        else:
            inserted=c.execute(
                "INSERT OR IGNORE INTO like_update_deliveries("
                "report_id,destination,status,attempts,started_at) "
                "VALUES(?,?,'sending',1,?)",
                (report_id,destination,now()))
            if not inserted.rowcount:
                concurrent=c.execute(
                    'SELECT status FROM like_update_deliveries '
                    'WHERE report_id=? AND destination=?',
                    (report_id,destination)).fetchone()
                return concurrent['status'] if concurrent else 'sending'
    return 'claimed'


def finish_like_update_delivery(report_id,destination,status,error=None,message_id=None):
    with db() as c:
        c.execute(
            'UPDATE like_update_deliveries SET status=?,last_error=?,'
            'delivered_at=?,telegram_message_id=? '
            "WHERE report_id=? AND destination=? AND status='sending'",
            (status,error[:500] if error else None,
             now() if status=='sent' else None,message_id,report_id,destination))
        if status=='sent':
            sent_column='customer_sent' if destination=='customer' else 'group_sent'
            c.execute(
                f'UPDATE like_update_reports SET {sent_column}=1 WHERE report_id=?',
                (report_id,))


async def deliver_like_update_report(q,context):
    parts=q.data.split(':')
    if len(parts)!=3 or parts[1] not in {'customer','group','both'}:
        return await q.answer('Invalid report delivery action.',show_alert=True)
    with db() as c:
        report=c.execute(
            'SELECT * FROM like_update_reports WHERE report_id=?',
            (parts[2],)).fetchone()
    if not report:
        return await q.answer('Report not found.',show_alert=True)
    action=parts[1]
    sent=[]
    failures=[]
    destinations=[]
    if action in {'customer','both'}:
        destinations.append(('customer',report['user_id']))
    if action in {'group','both'}:
        destinations.append(('channel',channel_id()))
    for destination,target in destinations:
        label='customer' if destination=='customer' else 'channel'
        if destination=='channel' and not target:
            failures.append('group/channel is not configured')
            continue
        claim=claim_like_update_delivery(parts[2],destination)
        if claim!='claimed':
            sent.append(
                f'{label} delivery already {claim}; no duplicate was sent')
            continue
        try:
            delivered=await context.bot.send_message(
                target,report['report_text'])
        except TelegramError as exc:
            log.warning(
                'Like-update delivery failed for report %s to %s (%s)',
                parts[2],label,type(exc).__name__)
            delivery_status='unknown' if isinstance(exc,NetworkError) else 'failed'
            finish_like_update_delivery(
                parts[2],destination,delivery_status,
                f'{type(exc).__name__}: {exc}')
            failures.append(
                f'{label} delivery outcome uncertain'
                if delivery_status=='unknown'
                else f'{label} delivery failed')
        else:
            finish_like_update_delivery(
                parts[2],destination,'sent',
                message_id=getattr(delivered,'message_id',None))
            sent.append(f'{label} notified')
    result='; '.join(sent+failures) or 'Nothing was sent.'
    await q.answer(
        result[:190],
        show_alert=bool(failures and not sent))


@admin_only
async def complete_autolike(update, context):
    if len(context.args)!=1 or not context.args[0].isdigit():
        return await update.message.reply_text('Usage: /completeautolike FF_UID')
    uid=context.args[0]
    with db() as c:
        order=c.execute("SELECT * FROM autolike_orders WHERE ff_uid=? AND status IN ('pending','in_progress') ORDER BY id DESC LIMIT 1",(uid,)).fetchone()
        if not order: return await update.message.reply_text('No active order found for this UID.')
        c.execute("UPDATE autolike_orders SET status='completed' WHERE id=?",(order['id'],))
        c.execute('INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',(order['id'],'manually_completed','Admin marked order complete',update.effective_user.id,now()))
    notified = await send_order_status_notification(context.bot, order['user_id'], 'legacy', order, 'completed')
    notify_result = 'Buyer notified.' if notified else 'Buyer notification failed.'
    await update.message.reply_text(
        f'✅ Order marked complete manually. {notify_result}')

@admin_only
async def stop_autolike(update,context):
    if len(context.args)!=1 or not context.args[0].isdigit(): return await update.message.reply_text('Usage: /stopautolike FF_UID')
    with db() as c:
        r=c.execute("SELECT id,user_id FROM autolike_orders WHERE ff_uid=? AND status IN ('pending','in_progress') ORDER BY id DESC LIMIT 1",(context.args[0],)).fetchone()
        if r:
            c.execute("UPDATE autolike_orders SET status='stopped' WHERE id=?",(r['id'],))
            c.execute('INSERT INTO order_events(order_id,event_type,details,created_by,created_at) VALUES(?,?,?,?,?)',(r['id'],'stopped','Order stopped by admin',update.effective_user.id,now()))
    if not r: return await update.message.reply_text('No pending order found for this UID.')
    try:
        await context.bot.send_message(r['user_id'],f'⚠️ Your PHANTOM AUTOLIKE order for UID {context.args[0]} was manually stopped by an admin. This does not control any external likes service.')
        notify_result='Buyer notified.'
    except Exception as e:
        log.warning('Stop notice failed: %s',e)
        notify_result=f'Buyer notification failed: {e}'
    await update.message.reply_text(
        f'✅ Active order marked stopped. This does not stop an external likes service. {notify_result}')


@admin_only
async def order_status(update, context):
    if len(context.args)!=1 or not context.args[0].isdigit():
        return await update.message.reply_text('Usage: /orderstatus FF_UID')
    with db() as c:
        order=c.execute('SELECT * FROM autolike_orders WHERE ff_uid=? ORDER BY id DESC LIMIT 1',(context.args[0],)).fetchone()
    if not order: return await update.message.reply_text('No order found for this UID.')
    await update.message.reply_text(
        f"Order {order['id']} | UID {order['ff_uid']}\n"
        f"Status: {order['status']}\n"
        f"Payment: {order['payment_status']}\n"
        f"Package: {order['duration_days'] or 'Manual'}"
        f"{' days · ' + format_price_minor(order['price_minor']) if order['price_minor'] is not None else ''}\n"
        f"Admin-reported progress: {order['manual_likes']}/{order['target_likes']}\n"
        'The bot does not independently verify or deliver likes.')


async def send_my_orders(message, user_id):
    with db() as c:
        rows=c.execute(
            'SELECT id,ff_uid,player_name,target_likes,manual_likes,status,created_at,duration_days,price_minor,payment_status '
            'FROM autolike_orders WHERE user_id=? ORDER BY id DESC LIMIT 10',
            (user_id,)).fetchall()
        requests=c.execute(
            'SELECT id,ff_uid,target_likes,price_minor,status,order_id '
            'FROM customer_order_requests WHERE user_id=? ORDER BY id DESC LIMIT 10',
            (user_id,)).fetchall()
        duration_requests=c.execute(
            'SELECT id,ff_uid,player_name,ff_level,duration_days,likes_per_day,target_likes,price_minor,status,order_id,payment_status '
            'FROM duration_order_requests WHERE user_id=? ORDER BY id DESC LIMIT 10',
            (user_id,)).fetchall()
        shop_rows=c.execute(
            'SELECT order_id,ff_uid,player_name,ff_level,likes,price_minor,status,payment_status,screenshot_file_id '
            'FROM shop_orders WHERE user_id=? ORDER BY created_at DESC LIMIT 10',
            (user_id,)).fetchall()
    if not rows and not requests and not duration_requests and not shop_rows:
        return await message.reply_text('No orders or requests are linked to your Telegram account yet.')
    lines=['📋 YOUR RECENT ORDERS']
    if requests or duration_requests:
        lines.append('\n🧾 Order requests')
        request_status={
            'pending':'Awaiting admin review',
            'confirmed':'Legacy request registered',
            'awaiting_payment':'Awaiting payment',
            'payment_review':'Screenshot submitted; awaiting admin approval',
            'accepted':'Accepted / payment approved',
            'rejected':'Declined by admin',
        }
        lines.extend(
            f"Request #{row['id']} · UID {row['ff_uid']} · {row['target_likes']:,} likes · "
            f"{format_price_minor(row['price_minor'])} · "
            f"{request_status.get(row['status'],row['status'])}"
            for row in requests)
        lines.extend(
            f"Order #{row['order_id'] or row['id']} · UID {row['ff_uid']} · "
            f"{row['player_name'] or '—'} (Lv. {row['ff_level'] or '—'}) · "
            f"{row['duration_days']} days · {row['target_likes']:,} target likes · "
            f"{format_price_minor(row['price_minor'])} · "
            f"{request_status.get(row['status'],row['status'])} "
            f"({row['payment_status']})"
            for row in duration_requests)
    if rows:
        lines.append('\n💎 Registered orders')
        lines.extend(
            f"Order #{row['id']} · UID {row['ff_uid']} · {row['status']} · "
            f"payment {row['payment_status']} · "
            f"{(str(row['duration_days']) + ' days · ') if row['duration_days'] else ''}"
            f"admin-reported {row['manual_likes']}/{row['target_likes']} likes"
            for row in rows)
    if shop_rows:
        lines.append('\n🛒 AutoLike shop orders')
        lines.extend(
            f"Order {row['order_id']} · UID {row['ff_uid']} · "
            f"{row['player_name'] or '—'} (Lv. {row['ff_level'] or '—'}) · "
            f"{shop_package_name(row['likes'])} · {format_price_minor(row['price_minor'])} · "
            f"{row['status']} ({row['payment_status']})"
            for row in shop_rows)
    lines.append('Likes are manually managed; the bot does not deliver or verify them.')
    upload_buttons=[
        [InlineKeyboardButton(
            f'📸 Upload proof for {row["order_id"]}',
            callback_data=f'shop:upload:{row["order_id"]}',
            style=KeyboardButtonStyle.SUCCESS)]
        for row in shop_rows
        if row['status']=='WAITING_FOR_SCREENSHOT' and row['payment_status']=='UNPAID'
    ]
    await message.reply_text(
        '\n'.join(lines),
        reply_markup=InlineKeyboardMarkup(upload_buttons) if upload_buttons else None)


async def my_orders(update, context):
    await send_my_orders(update.effective_message,update.effective_user.id)

@admin_only
async def add_emoji_pack(update,context):
    if len(context.args)!=1: return await update.message.reply_text('Usage: /addemojipack https://t.me/addemoji/PackShortName')
    link=context.args[0].strip()
    match=re.fullmatch(r'(?:https?://)?t\.me/addemoji/([A-Za-z0-9_]+)/?',link)
    if not match: return await update.message.reply_text('Please provide a Telegram emoji-pack link like https://t.me/addemoji/PackName')
    short=match.group(1)
    try:
        pack=await context.bot.get_sticker_set(short)
        import json
        mapping={}
        for s in pack.stickers:
            if getattr(s,'emoji',None) and getattr(s,'custom_emoji_id',None): mapping[s.emoji]=s.custom_emoji_id
        if not mapping:
            return await update.message.reply_text(
                '❌ Telegram returned no usable emoji-to-custom-emoji IDs for this pack. '
                'It was not saved; check that it is an accessible custom emoji pack.')
        with db() as c: c.execute('INSERT INTO emoji_packs(pack_link,pack_name,emoji_map,added_at) VALUES(?,?,?,?) ON CONFLICT(pack_link) DO UPDATE SET pack_name=excluded.pack_name,emoji_map=excluded.emoji_map,added_at=excluded.added_at',(link,short,json.dumps(mapping,ensure_ascii=False),now()))
        await update.message.reply_text(f'✅ Emoji pack saved. {len(mapping)} emoji mapping(s) found.')
    except Exception as e: await update.message.reply_text(f'❌ Could not read this pack through Telegram Bot API: {e}\nCheck that this is a custom emoji pack link and that your bot API/library supports getStickerSet for it.')

@admin_only
async def list_emoji_packs(update,context):
    with db() as c: rows=c.execute('SELECT pack_link FROM emoji_packs ORDER BY id DESC').fetchall()
    await update.message.reply_text('Saved emoji packs:\n'+'\n'.join(r['pack_link'] for r in rows) if rows else 'No emoji packs saved.')

@admin_only
async def set_message(update,context):
    context.user_data['awaiting_template']=True
    await update.message.reply_text('Now send the complete message (normal emojis are okay). It will be saved as the reusable message template. You may attach a photo/video/document with a caption.')

async def custom_emoji_entities(content, preserved_entities=()):
    """Map pack-backed Unicode emoji to custom emoji entities without overlap."""
    import json
    with db() as c: rows=c.execute('SELECT emoji_map FROM emoji_packs ORDER BY id DESC').fetchall()
    mapping={}
    for row in rows:
        pack_mapping=json.loads(row['emoji_map'] or '{}')
        for emoji,emoji_id in pack_mapping.items():
            if emoji and emoji_id:
                mapping.setdefault(emoji,emoji_id)
    keys=sorted(mapping,key=len,reverse=True)
    protected=[
        (entity.offset, entity.offset + entity.length,
         entity.type in (MessageEntity.CODE, MessageEntity.PRE, MessageEntity.CUSTOM_EMOJI))
        for entity in preserved_entities
    ]
    def grapheme_extension(character):
        codepoint=ord(character)
        return (
            character == '\u200d'
            or unicodedata.category(character).startswith('M')
            or 0xFE00 <= codepoint <= 0xFE0F
            or 0xE0100 <= codepoint <= 0xE01EF
            or 0x1F3FB <= codepoint <= 0x1F3FF
        )

    def at_grapheme_boundaries(start, end):
        return (
            (start == 0 or not grapheme_extension(content[start-1]))
            and (end == len(content) or not grapheme_extension(content[end]))
        )

    out=[]; entities=[]; i=0; utf16=0
    while i<len(content):
        found=next((k for k in keys if content.startswith(k,i)),None)
        found_length=len(found.encode('utf-16-le'))//2 if found else 0
        boundary_ok=found and at_grapheme_boundaries(i,i+len(found))
        conflicts=found and any(
            utf16 < end and utf16 + found_length > start
            and (utf16 < start or utf16 + found_length > end or blocks_nested)
            for start,end,blocks_nested in protected)
        if found and boundary_ok and not conflicts:
            out.append(found); entities.append(MessageEntity(type=MessageEntity.CUSTOM_EMOJI,offset=utf16,length=len(found.encode('utf-16-le'))//2,custom_emoji_id=mapping[found]))
            utf16 += len(found.encode('utf-16-le'))//2; i+=len(found)
        else:
            ch=content[i]; out.append(ch); utf16+=len(ch.encode('utf-16-le'))//2; i+=1
    return ''.join(out),entities


def restore_template_entities(raw_entities):
    import json
    entities=[]
    for data in json.loads(raw_entities or '[]'):
        entity_type=data.get('type')
        if not entity_type:
            continue
        kwargs={
            'type':entity_type,
            'offset':data['offset'],
            'length':data['length'],
        }
        for key in ('url','language','custom_emoji_id'):
            if data.get(key) is not None:
                kwargs[key]=data[key]
        if entity_type == MessageEntity.TEXT_MENTION:
            if not data.get('user'):
                continue
            kwargs['user']=User.de_json(data['user'],None)
        entities.append(MessageEntity(**kwargs))
    return entities


def get_saved_emoji_pack_count():
    try:
        with db() as c:
            row = c.execute('SELECT COUNT(*) FROM saved_emojis').fetchone()
            return row[0] if row else 0
    except Exception:
        return 0


def save_custom_emojis_to_pack(extracted_dict):
    """
    extracted_dict: {custom_emoji_id_str: emoji_char}
    Saves to saved_emojis table, skipping duplicates.
    Also syncs to emoji_packs for global compatibility.
    Returns (added_count, total_count).
    """
    added = 0
    with db() as c:
        for emoji_id, char in extracted_dict.items():
            cur = c.execute(
                'INSERT OR IGNORE INTO saved_emojis(custom_emoji_id, emoji_char, added_at) VALUES(?,?,?)',
                (str(emoji_id), char, now())
            )
            if cur.rowcount > 0:
                added += 1
        total = c.execute('SELECT COUNT(*) FROM saved_emojis').fetchone()[0]

        all_rows = c.execute('SELECT emoji_char, custom_emoji_id FROM saved_emojis').fetchall()
        full_map = {r['emoji_char']: r['custom_emoji_id'] for r in all_rows}
        import json
        c.execute(
            'INSERT INTO emoji_packs(pack_link, pack_name, emoji_map, added_at) VALUES(?,?,?,?) '
            'ON CONFLICT(pack_link) DO UPDATE SET emoji_map=excluded.emoji_map, added_at=excluded.added_at',
            ('saved_emoji_pack', 'Saved Premium Emojis', json.dumps(full_map, ensure_ascii=False), now())
        )
    return added, total


def extract_custom_emojis_from_message(m):
    """
    Extracts all Telegram custom emojis from message text, caption, or stickers.
    Returns: dict of {custom_emoji_id: emoji_char}
    """
    extracted = {}
    text = m.text or m.caption or ''
    entities = list(m.entities or ()) + list(m.caption_entities or ())
    if text and entities:
        encoded = text.encode('utf-16-le')
        for e in entities:
            e_type = getattr(e, 'type', None)
            if (e_type == MessageEntity.CUSTOM_EMOJI or e_type == 'custom_emoji') and getattr(e, 'custom_emoji_id', None):
                start = e.offset * 2
                end = (e.offset + e.length) * 2
                char = encoded[start:end].decode('utf-16-le', errors='ignore')
                extracted[str(e.custom_emoji_id)] = char or '✨'
    if getattr(m, 'sticker', None) and getattr(m.sticker, 'custom_emoji_id', None):
        extracted[str(m.sticker.custom_emoji_id)] = m.sticker.emoji or '✨'

    return extracted


async def chat_automation_apply_emojis(content, preserved_entities=()):
    """
    Chat Automation Integration:
    - Accesses the saved Emoji Pack.
    - Selects suitable Premium Emojis from the pack.
    - Inserts those emojis into the configured automatic reply message.
    - Preserves Telegram custom emoji IDs and entities.
    - Supports normal Unicode emojis too.
    - Do not use random or unrelated emojis.
    - If no suitable premium emoji exists, uses the normal emoji or configured fallback.
    """
    if not content:
        return content, list(preserved_entities or ())
    return await custom_emoji_entities(content, preserved_entities=preserved_entities)


async def send_chat_automation_reply(bot, chat_id, text, **kwargs):
    """
    Dedicated helper for Chat Automation automatic replies with saved emoji pack integration.
    """
    base_ents = kwargs.pop('entities', None) or kwargs.pop('caption_entities', None) or ()
    text, entities = await chat_automation_apply_emojis(text, preserved_entities=base_ents)
    if entities:
        kwargs['entities'] = entities
    return await bot.send_message(chat_id, text, **kwargs)


@admin_only
async def save_emoji_pack_command(update, context):
    context.user_data['awaiting_emoji_pack_forward'] = True
    total = get_saved_emoji_pack_count()
    text = (
        '💎 *SAVE EMOJI PACK*\n\n'
        'Please forward any Telegram message containing Premium / Custom Emojis here (or send messages with custom emojis).\n\n'
        f'• Current saved emojis: *{total}*\n'
        '• You can forward multiple messages in a row.\n'
        '• Duplicates will be skipped automatically.\n'
        '• Previously saved emojis will never be deleted.\n\n'
        'Tap *✅ Done* below when you are finished.'
    )
    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton('✅ Done', callback_data='admin:emoji_pack:done', style=KeyboardButtonStyle.SUCCESS)],
            [InlineKeyboardButton('⬅️ Main menu', callback_data='admin:menu', style=KeyboardButtonStyle.PRIMARY)],
        ])
    )


@admin_only
async def send_uid(update,context):
    if len(context.args)!=1: return await update.message.reply_text('Usage: /senduid FF_UID')
    uid=context.args[0]
    if not uid.isdigit():
        return await update.message.reply_text('FF_UID must be numeric.')
    r=registered_user(uid)
    if not r: return await update.message.reply_text('❌ This FF UID is not registered to a Telegram user.')
    with db() as c: t=c.execute('SELECT * FROM message_templates WHERE id=1').fetchone()
    if not t: return await update.message.reply_text('No saved message. Use /setmessage first.')
    try:
        original=restore_template_entities(t['entities'])
        content,custom=await custom_emoji_entities(t['content'] or '',original)
        entities=sorted(original+custom,key=lambda entity: (entity.offset,-entity.length))[:1000]
        await send_content(
            context.bot,r['user_id'],content,t['media_type'],t['media_id'],entities)
    except Exception as e:
        log.exception('UID template delivery failed for UID %s',uid)
        return await update.message.reply_text(
            f"❌ Could not send the saved template to UID {uid}'s owner "
            f"({r['user_id']}): {str(e)[:350]}")
    await update.message.reply_text(f"✅ Prepared message sent to UID {r['ff_uid']} owner ({r['user_id']}).")


@admin_only
async def forward_uid(update,context):
    if len(context.args)!=1: return await update.message.reply_text('Usage: /forwarduid FF_UID')
    uid=context.args[0]
    if not uid.isdigit():
        return await update.message.reply_text('FF_UID must be numeric.')
    r=registered_user(uid)
    if not r: return await update.message.reply_text('❌ This FF UID is not registered to a Telegram user.')
    cid=channel_id()
    if not cid:
        return await update.message.reply_text(
            '❌ No channel ID is configured. Configure a public channel link or CHANNEL_ID plus invite link first.')
    with db() as c: t=c.execute('SELECT * FROM message_templates WHERE id=1').fetchone()
    if not t: return await update.message.reply_text('No saved message. Use /setmessage first.')
    try:
        original=restore_template_entities(t['entities'])
        content,custom=await custom_emoji_entities(t['content'] or '',original)
        entities=sorted(original+custom,key=lambda entity: (entity.offset,-entity.length))[:1000]
        sent=await send_content(
            context.bot,r['user_id'],content,t['media_type'],t['media_id'],entities)
    except Exception as e:
        log.exception('UID template delivery failed for forwarding, UID %s',uid)
        return await update.message.reply_text(
            f"❌ Could not send the saved template to UID {uid}'s owner "
            f"({r['user_id']}): {str(e)[:350]}")
    try:
        await context.bot.forward_message(
            chat_id=cid,from_chat_id=sent.chat_id,message_id=sent.message_id)
    except Exception as e:
        log.exception('UID template sent, but channel forward failed for UID %s',uid)
        return await update.message.reply_text(
            f"⚠️ The direct message was sent to UID {uid}'s owner ({r['user_id']}), "
            f"but forwarding it to the channel failed: {str(e)[:350]}")
    await update.message.reply_text(
        f"✅ The saved template was sent to UID {uid}'s owner and the exact Telegram message was forwarded to the channel.")


@admin_only
async def set_channel(update,context):
    a=context.args
    if len(a)==1:
        link=a[0]
        public=re.fullmatch(r'(?:https?://)?t\.me/([A-Za-z0-9_]{5,})/?',link)
        invite=re.fullmatch(
            r'(?:https?://)?t\.me/(?:\+[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+)',
            link)
        if public:
            try:
                chat=await context.bot.get_chat('@'+public.group(1))
                if chat.type!='channel':
                    return await update.message.reply_text('That link does not resolve to a Telegram channel.')
                member=await context.bot.get_chat_member(chat.id,context.bot.id)
                if not bot_can_post(member):
                    return await update.message.reply_text(
                        'The channel was found, but the bot is not an administrator with posting permission.')
                set_setting('channel_id',chat.id); set_setting('channel_link',link if link.startswith('http') else 'https://t.me/'+public.group(1))
                return await update.message.reply_text(
                    f'✅ Channel saved: {chat.title}\nThe bot has posting permission and the join link is saved.')
            except Exception as e:
                return await update.message.reply_text(
                    f'Could not resolve or verify this public channel. Add the bot as a channel administrator and try again. Details: {str(e)[:350]}')
        if not invite:
            return await update.message.reply_text(
                'Use a public link such as https://t.me/MyChannel or a private invite link such as https://t.me/+InviteCode.')
        if channel_id():
            try:
                chat=await context.bot.get_chat(channel_id())
                member=await context.bot.get_chat_member(chat.id,context.bot.id)
                if not bot_can_post(member):
                    return await update.message.reply_text(
                        'The saved channel ID is reachable, but the bot lacks administrator posting permission. Use /setchannel CHANNEL_ID INVITE_LINK after fixing permissions.')
                set_setting('channel_link',link)
                return await update.message.reply_text(
                    '✅ Private join link saved. The existing channel ID and bot posting permission were verified.')
            except Exception as e:
                return await update.message.reply_text(
                    f'Could not verify the saved channel ID. Provide it with the invite link using /setchannel CHANNEL_ID INVITE_LINK. Details: {str(e)[:350]}')
        set_setting('channel_link',link)
        return await update.message.reply_text(
            '✅ Join link saved. Telegram cannot derive a private channel ID from an invite link; use /setchannel CHANNEL_ID INVITE_LINK to enable posting and membership checks.')
    if len(a)==2:
        cid,link=a
        if not re.fullmatch(
                r'(?:https?://)?t\.me/(?:[A-Za-z0-9_]{5,}/?|\+[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+)',
                link):
            return await update.message.reply_text('Provide a valid public channel link or private Telegram invite link.')
        try:
            chat=await context.bot.get_chat(cid)
            if chat.type!='channel':
                return await update.message.reply_text('The configured chat is not a Telegram channel.')
            member=await context.bot.get_chat_member(chat.id,context.bot.id)
            if not bot_can_post(member):
                return await update.message.reply_text(
                    'Make the bot a channel administrator with permission to post messages, then try again.')
            set_setting('channel_id',chat.id); set_setting('channel_link',link)
            return await update.message.reply_text(
                f'✅ Channel configured: {chat.title}\nThe bot has posting permission and the join link is saved.')
        except Exception as e:
            return await update.message.reply_text(f'❌ Could not configure channel: {str(e)[:350]}')
    await update.message.reply_text('Usage:\n/setchannel https://t.me/PublicChannel\nOR\n/setchannel -1001234567890 https://t.me/+InviteLink')


def bot_can_post(member):
    if member.status=='creator':
        return True
    return member.status=='administrator' and getattr(member,'can_post_messages',False) is not False


def _normalize_tme_link(raw):
    text = (raw or '').strip()
    if text.startswith('@') and re.fullmatch(r'@[A-Za-z0-9_]{5,}', text):
        return f'https://t.me/{text[1:]}', text[1:]
    public = re.fullmatch(r'(?:https?://)?t\.me/([A-Za-z0-9_]{5,})/?', text)
    if public:
        return f'https://t.me/{public.group(1)}', public.group(1)
    invite = re.fullmatch(r'(?:https?://)?t\.me/(?:\+[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+)', text)
    if invite:
        return (text if text.startswith('http') else f'https://{text}'), None
    return None, None


async def _add_force_join_target(update, context, expected_type):
    cmd = f'/add{expected_type}'
    label = 'channel' if expected_type == 'channel' else 'group'
    example_name = 'PublicChannel' if expected_type == 'channel' else 'PublicGroup'
    usage = (
        f'Usage:\n'
        f'{cmd} https://t.me/{example_name}\n'
        f'OR\n'
        f'{cmd} @{example_name}\n'
        f'OR\n'
        f'{cmd} -1001234567890 https://t.me/+InviteLink'
    )
    a = context.args
    if len(a) == 1:
        link, username = _normalize_tme_link(a[0])
        if not link or not username:
            return await update.message.reply_text(
                f'For a public {label}, pass a t.me link or @username.\n'
                f'For a private {label}, pass both CHAT_ID and INVITE_LINK:\n{cmd} -1001234567890 https://t.me/+InviteLink'
            )
        target_chat_ref = '@' + username
    elif len(a) == 2:
        target_chat_ref = a[0].strip()
        link, _ = _normalize_tme_link(a[1])
        if not link:
            return await update.message.reply_text(
                f'Provide a valid public link or private Telegram invite link.\n\n{usage}'
            )
    else:
        return await update.message.reply_text(usage)

    try:
        chat = await context.bot.get_chat(target_chat_ref)
        valid_types = ('channel',) if expected_type == 'channel' else ('group', 'supergroup')
        if chat.type not in valid_types:
            return await update.message.reply_text(
                f'That chat is type "{chat.type}", not a Telegram {label}.'
            )
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if expected_type == 'channel':
            if member.status not in ('administrator', 'creator'):
                return await update.message.reply_text(
                    'Add the bot as a channel administrator first so it can verify membership.'
                )
        elif member.status not in ('member', 'administrator', 'creator'):
            return await update.message.reply_text(
                'Add the bot to the group first so it can verify membership.'
            )
        add_force_join_chat(
            chat.id,
            expected_type,
            chat.title or str(chat.id),
            link,
            update.effective_user.id,
        )
        return await update.message.reply_text(
            f'✅ Force-join {label} added: {chat.title or chat.id}\n'
            f'Chat ID: `{chat.id}`\n'
            f'Link: {link}',
            parse_mode=ParseMode.MARKDOWN,
        )
    except Exception as e:
        return await update.message.reply_text(
            f'❌ Could not add {label}. Make sure the bot is in the {label} '
            f'{"as an admin " if expected_type == "channel" else ""}and try again.\nDetails: {str(e)[:300]}'
        )


async def _list_force_join_targets(update, chat_type):
    label = 'channels' if chat_type == 'channel' else 'groups'
    items = list_force_join_chats(chat_type)
    if not items:
        return await update.message.reply_text(f'No force-join {label} added yet.')
    lines = [f'📋 Force-join {label} ({len(items)}):']
    for i, item in enumerate(items, 1):
        title = item.get('title') or item['chat_id']
        lines.append(f"{i}. {title}\n   ID: `{item['chat_id']}`\n   Link: {item['invite_link']}")
    await update.message.reply_text('\n'.join(lines), parse_mode=ParseMode.MARKDOWN)


async def _remove_force_join_target(update, context, chat_type):
    cmd = f'/remove{chat_type}'
    list_cmd = f'/list{chat_type}s'
    label = 'channel' if chat_type == 'channel' else 'group'
    if len(context.args) != 1:
        return await update.message.reply_text(
            f'Usage: {cmd} CHAT_ID (or number from {list_cmd})'
        )
    removed = remove_force_join_chat(chat_type, context.args[0])
    if not removed:
        return await update.message.reply_text(
            f'❌ Force-join {label} not found. Use {list_cmd} to view added {label}s.'
        )
    await update.message.reply_text(
        f"✅ Removed force-join {label}: {removed.get('title') or removed['chat_id']} (`{removed['chat_id']}`)",
        parse_mode=ParseMode.MARKDOWN,
    )


@admin_only
async def add_channel(update, context):
    await _add_force_join_target(update, context, 'channel')


@admin_only
async def add_group(update, context):
    await _add_force_join_target(update, context, 'group')


@admin_only
async def list_channels(update, context):
    await _list_force_join_targets(update, 'channel')


@admin_only
async def list_groups(update, context):
    await _list_force_join_targets(update, 'group')


@admin_only
async def remove_channel(update, context):
    await _remove_force_join_target(update, context, 'channel')


@admin_only
async def remove_group(update, context):
    await _remove_force_join_target(update, context, 'group')


@admin_only
async def channel_info(update,context):
    cid=channel_id()
    link=channel_link()
    if not cid:
        return await update.message.reply_text(
            f"Channel ID: Not set\nJoin link: {link or 'Not set'}")
    try:
        chat=await context.bot.get_chat(cid)
        member=await context.bot.get_chat_member(chat.id,context.bot.id)
        status='administrator' if bot_can_post(member) else member.status
        await update.message.reply_text(
            f'Channel: {chat.title}\nChannel ID: {chat.id}\n'
            f'Join link: {link or "Not set"}\nBot status: {status}\n'
            f'Can post: {"yes" if bot_can_post(member) else "no"}')
    except Exception as e:
        await update.message.reply_text(
            f'Channel ID: {cid}\nJoin link: {link or "Not set"}\n'
            f'Could not verify channel access: {str(e)[:350]}')

@admin_only
async def test_channel(update,context):
    cid=channel_id()
    if not cid: return await update.message.reply_text('No channel ID configured. For private channels use /setchannel CHANNEL_ID JOIN_LINK.')
    try:
        chat=await context.bot.get_chat(cid)
        member=await context.bot.get_chat_member(chat.id,context.bot.id)
        if not bot_can_post(member):
            return await update.message.reply_text(
                '❌ The bot is not an administrator with channel posting permission.')
        await context.bot.send_message(cid,'✅ PHANTOM AUTOLIKE channel connection test.')
        await update.message.reply_text(f'✅ Posting works in {chat.title}.')
    except Exception as e: await update.message.reply_text(f'❌ Channel test failed: {e}')

async def send_content(bot,target,content,media_type='text',media_id=None,entities=None):
    if media_type=='photo': return await bot.send_photo(target,media_id,caption=content,caption_entities=entities or [])
    if media_type=='video': return await bot.send_video(target,media_id,caption=content,caption_entities=entities or [])
    if media_type=='document': return await bot.send_document(target,media_id,caption=content,caption_entities=entities or [])
    return await bot.send_message(target,content,entities=entities or [])


async def deliver_to_target(bot,target,content):
    content,entities=await custom_emoji_entities(content)
    ok=0
    failed=0
    if target in ('channel','both'):
        cid=channel_id()
        if not cid:
            failed+=1
            log.error('Channel delivery requested without a configured channel ID')
        else:
            try:
                await bot.send_message(cid,content,entities=entities[:1000])
                ok+=1
            except Exception:
                failed+=1
                log.exception('Message delivery failed for configured channel')
    if target in ('subscribers','both','all','users'):
        with db() as c:
            if target in ('all','users'):
                ids=[row['user_id'] for row in c.execute(
                    'SELECT user_id FROM users WHERE is_blocked=0').fetchall()]
            else:
                ids=[row['user_id'] for row in c.execute(
                    'SELECT user_id FROM subscribers').fetchall()]
        for user_id in ids:
            try:
                await bot.send_message(user_id,content,entities=entities[:1000])
                ok+=1
            except Exception:
                failed+=1
                log.exception('Message delivery failed for subscriber %s',user_id)
    return ok,failed


async def deliver_message_to_target(bot,target,from_chat_id,message_id):
    ok=0
    failed=0
    if target in ('channel','both'):
        cid=channel_id()
        if not cid:
            failed+=1
            log.error('Channel copy requested without a configured channel ID')
        else:
            try:
                await bot.copy_message(
                    chat_id=cid,from_chat_id=from_chat_id,message_id=message_id)
                ok+=1
            except Exception:
                failed+=1
                log.exception('Message copy failed for configured channel')
    if target in ('subscribers','both','all'):
        with db() as c:
            if target=='all':
                ids=[row['user_id'] for row in c.execute(
                    'SELECT user_id FROM users WHERE is_blocked=0').fetchall()]
            else:
                ids=[row['user_id'] for row in c.execute(
                    'SELECT user_id FROM subscribers').fetchall()]
        for user_id in ids:
            try:
                await bot.copy_message(
                    chat_id=user_id,from_chat_id=from_chat_id,message_id=message_id)
                ok+=1
            except Exception:
                failed+=1
                log.exception('Message copy failed for broadcast recipient %s',user_id)
    return ok,failed


@admin_only
async def schedule_message(update,context):
    args=context.args
    if len(args)<3 or args[0] not in ('subscribers','channel','both'):
        return await update.message.reply_text(
            'Usage: /schedule subscribers|channel|both YYYY-MM-DDTHH:MM MESSAGE')
    try:
        send_at=datetime.datetime.fromisoformat(args[1])
        if send_at.tzinfo is None:
            send_at=send_at.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        send_at=send_at.astimezone(datetime.timezone.utc)
    except ValueError:
        return await update.message.reply_text('Use a valid date/time such as 2026-12-31T18:30.')
    if send_at <= datetime.datetime.now(datetime.timezone.utc):
        return await update.message.reply_text('Scheduled time must be in the future.')
    if args[0] in ('channel','both') and not channel_id():
        return await update.message.reply_text('Configure a channel before scheduling a channel message.')
    content=' '.join(args[2:])
    with db() as c:
        cur=c.execute(
            'INSERT INTO scheduled_messages(target,content,send_at,created_by,created_at) VALUES(?,?,?,?,?)',
            (args[0],content,send_at.isoformat(timespec='seconds'),update.effective_user.id,now()))
    await update.message.reply_text(
        f'⏰ Scheduled message #{cur.lastrowid} for {send_at.astimezone().isoformat(timespec="minutes")}.')


@admin_only
async def list_scheduled(update,context):
    with db() as c:
        rows=c.execute(
            "SELECT id,target,send_at,status,error FROM scheduled_messages WHERE status IN ('pending','sending','failed') ORDER BY send_at DESC LIMIT 20"
        ).fetchall()
    if not rows:
        return await update.message.reply_text('No pending scheduled messages.')
    lines=['🗓️ SCHEDULED MESSAGES']
    lines.extend(
        f"#{row['id']} | {row['target']} | {row['send_at']} UTC | {row['status']}"
        + (f" | {row['error']}" if row['error'] else '')
        for row in rows)
    await update.message.reply_text('\n'.join(lines))


@admin_only
async def cancel_scheduled(update,context):
    if len(context.args)!=1 or not context.args[0].isdigit():
        return await update.message.reply_text('Usage: /cancelschedule MESSAGE_ID')
    with db() as c:
        cur=c.execute(
            "UPDATE scheduled_messages SET status='cancelled' WHERE id=? AND status='pending'",
            (int(context.args[0]),))
    await update.message.reply_text('✅ Scheduled message cancelled.' if cur.rowcount else 'Pending scheduled message not found.')


async def scheduled_message_loop(application):
    while True:
        due_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
        with db() as c:
            rows=c.execute(
                "SELECT id,target,content FROM scheduled_messages WHERE status='pending' AND send_at<=? ORDER BY send_at",
                (due_at,)).fetchall()
        for row in rows:
            with db() as c:
                claimed=c.execute(
                    "UPDATE scheduled_messages SET status='sending' WHERE id=? AND status='pending'",
                    (row['id'],))
            if not claimed.rowcount:
                continue
            try:
                ok,failed=await deliver_to_target(application.bot,row['target'],row['content'])
                if failed:
                    status='failed'; error=f'{failed} recipient(s) could not be reached; {ok} delivered.'
                else:
                    status='sent'; error=None
                with db() as c:
                    c.execute(
                        'UPDATE scheduled_messages SET status=?,sent_at=?,error=? WHERE id=?',
                        (status,now() if status=='sent' else None,error,row['id']))
                if status=='sent':
                    with db() as c:
                        c.execute(
                            'INSERT INTO broadcast_history(broadcast_type,content,success_count,failed_count,sent_at) VALUES(?,?,?,?,?)',
                            (row['target'],row['content'][:200],ok,failed,now()))
                else:
                    log.error('Scheduled message %s completed with errors: %s',row['id'],error)
            except Exception as e:
                with db() as c:
                    c.execute(
                        "UPDATE scheduled_messages SET status='failed',error=? WHERE id=?",
                        (str(e)[:500],row['id']))
                log.exception('Scheduled message %s failed',row['id'])
        await asyncio.sleep(10)


async def post_init(application):
    application.bot_data['scheduled_message_task']=asyncio.create_task(
        scheduled_message_loop(application))
    application.bot_data['custom_notify_bot_task']=asyncio.create_task(
        custom_notify_bot_loop(application))
    try:
        await application.bot.set_my_commands([
            BotCommand('start', 'Start'),
            BotCommand('buy', 'Buy AutoLike'),
        ])
    except Exception as e:
        log.warning('Could not set bot menu commands: %s', e)


async def post_stop(application):
    for task_key in ('scheduled_message_task', 'custom_notify_bot_task'):
        task=application.bot_data.pop(task_key,None)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


@admin_only
async def broadcast(update,context):
    a=context.args
    target=None
    content_args=[]
    if len(a)>=2:
        target=normalize_broadcast_target(' '.join(a[:2]))
    if target:
        content_args=a[2:]
    elif a:
        target=normalize_broadcast_target(a[0])
        content_args=a[1:]
    if target is None:
        context.user_data['awaiting_broadcast_target']=True
        return await update.message.reply_text(
            'Choose who should receive the next message:',
            reply_markup=broadcast_target_keyboard())
    if not content_args:
        context.user_data['broadcast_target']=target
        context.user_data['awaiting_broadcast_message']=True
        return await update.message.reply_text(
            f'Now send any text, photo, video, document, sticker, or other Telegram message to broadcast to {target}.',
            reply_markup=admin_cancel_keyboard())
    content=' '.join(content_args)
    try: ok,bad=await deliver_to_target(context.bot,target,content)
    except Exception as e: return await update.message.reply_text(f'❌ Broadcast could not be sent: {e}')
    with db() as c: c.execute('INSERT INTO broadcast_history(broadcast_type,content,success_count,failed_count,sent_at) VALUES(?,?,?,?,?)',(target,content[:200],ok,bad,now()))
    await update.message.reply_text(f'📢 Broadcast finished.\nSuccess: {ok}\nFailed: {bad}')

@admin_only
async def send_user(update,context):
    if len(context.args)<2: return await update.message.reply_text('Usage: /send USER_TG_ID MESSAGE')
    try: await context.bot.send_message(int(context.args[0]),' '.join(context.args[1:])); await update.message.reply_text('✅ Sent.')
    except Exception as e: await update.message.reply_text(f'❌ {e}')

@admin_only
async def stats(update,context):
    with db() as c:
        vals=[
            c.execute('SELECT COUNT(*) FROM users').fetchone()[0],
            c.execute('SELECT COUNT(*) FROM subscribers').fetchone()[0],
            c.execute("SELECT COUNT(*) FROM tickets WHERE status='open'").fetchone()[0],
            c.execute('SELECT COUNT(*) FROM broadcast_history').fetchone()[0],
            c.execute('SELECT COUNT(*) FROM ff_accounts').fetchone()[0],
            c.execute('SELECT COUNT(*) FROM autolike_orders').fetchone()[0],
            c.execute("SELECT COUNT(*) FROM autolike_orders WHERE status IN ('pending','in_progress','awaiting_payment','payment_review')").fetchone()[0],
            c.execute("SELECT COUNT(*) FROM scheduled_messages WHERE status='pending'").fetchone()[0],
        ]
    await update.message.reply_text(
        f'📊 PHANTOM STATS\nUsers: {vals[0]}\nSubscribers: {vals[1]}\nOpen tickets: {vals[2]}\n'
        f'Broadcasts: {vals[3]}\nRegistered FF UIDs: {vals[4]}\nOrders: {vals[5]} ({vals[6]} active)\n'
        f'Scheduled messages: {vals[7]}')

@admin_only
async def users(update,context):
    with db() as c: rows=c.execute('SELECT user_id,username,full_name FROM users ORDER BY last_active DESC LIMIT 30').fetchall()
    await update.message.reply_text('👥 Recent users\n'+'\n'.join(f"{r['user_id']} | @{r['username'] or '-'} | {r['full_name']}" for r in rows))

@admin_only
async def tickets(update,context):
    with db() as c: rows=c.execute('SELECT ticket_id,user_id,status,subject FROM tickets ORDER BY created_at DESC LIMIT 20').fetchall()
    await update.message.reply_text('🎫 Recent tickets\n'+'\n'.join(f"{r['ticket_id']} | {r['user_id']} | {r['status']} | {r['subject']}" for r in rows))

@admin_only
async def history(update,context):
    with db() as c: rows=c.execute('SELECT * FROM broadcast_history ORDER BY id DESC LIMIT 10').fetchall()
    await update.message.reply_text('📜 *Broadcast history*\n'+'\n'.join(f"{r['sent_at']} | {r['broadcast_type']} | ✓{r['success_count']} ✗{r['failed_count']}" for r in rows),parse_mode=ParseMode.MARKDOWN)

def create_source_backup_zip(dest_zip_path, root_dir=None):
    if root_dir is None:
        root_dir = Path(__file__).resolve().parent
    root_dir = Path(root_dir).resolve()

    exclude_dirs = {
        '.git', '__pycache__', '.pytest_cache', '.mypy_cache',
        'venv', '.venv', 'env', '.idea', '.vscode'
    }
    exclude_exts = {
        '.db', '.db-shm', '.db-wal', '.sqlite', '.sqlite3',
        '.log', '.pyc', '.pyo', '.pyd',
        '.zip', '.tar', '.gz', '.tgz', '.rar', '.7z',
        '.key', '.pem', '.crt', '.pfx', '.p12', '.pkcs12'
    }

    with zipfile.ZipFile(dest_zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        file_count = 0
        for p in root_dir.rglob('*'):
            if not p.is_file():
                continue
            rel = p.relative_to(root_dir)
            parts = rel.parts
            if any(part in exclude_dirs for part in parts):
                continue
            name_lower = rel.name.lower()
            if name_lower.startswith('.env') and name_lower != '.env.example':
                continue
            if any(name_lower.endswith(ext) for ext in exclude_exts):
                continue
            if name_lower.startswith(('phantom_backup_', 'phantom_source_', 'source_backup_')):
                continue
            zf.write(p, arcname=str(rel))
            file_count += 1
        if file_count == 0:
            raise RuntimeError("No source files found to backup.")
    return file_count


@admin_only
async def backup(update, context):
    if not Path(DB_NAME).exists():
        return await update.message.reply_text('Database not found yet.')

    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    dest_db = f'phantom_backup_{timestamp}.db'
    dest_zip = f'phantom_source_code_{timestamp}.zip'
    temp_files = []

    db_ok = False
    zip_ok = False
    source = None
    target = None

    try:
        # 1. Database backup (.db)
        try:
            temp_files.append(dest_db)
            source = sqlite3.connect(DB_NAME)
            target = sqlite3.connect(dest_db)
            source.backup(target)
            target.close()
            source.close()
            target = None
            source = None

            with open(dest_db, 'rb') as f:
                await update.message.reply_document(
                    f,
                    filename=dest_db,
                    caption=f'💾 PHANTOM database backup (.db)\n📅 {timestamp}'
                )
            db_ok = True
        except Exception as e:
            log.exception('Database backup failed')
            await update.message.reply_text(f'❌ Database backup failed: {str(e)[:350]}')

        # 2. Complete source code backup (.zip)
        try:
            temp_files.append(dest_zip)
            create_source_backup_zip(dest_zip)
            with open(dest_zip, 'rb') as f:
                await update.message.reply_document(
                    f,
                    filename=dest_zip,
                    caption=f'📦 PHANTOM complete source code backup (.zip)\n📅 {timestamp}'
                )
            zip_ok = True
        except Exception as e:
            log.exception('Source code backup failed')
            await update.message.reply_text(f'❌ Source code backup failed: {str(e)[:350]}')

        # 3. Success message only after both are successfully generated and delivered
        if db_ok and zip_ok:
            await update.message.reply_text(
                '✅ Complete backup delivered successfully!\n'
                f'• 💾 Database: {dest_db}\n'
                f'• 📦 Source code: {dest_zip}'
            )
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:
                pass
        if target is not None:
            try:
                target.close()
            except Exception:
                pass
        for temp_path in temp_files:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except Exception:
                pass


def database_restore_menu_text():
    return (
        '📥 DATABASE RESTORE & RESET\n\n'
        '• View / download sends a copy of the current SQLite database to your private bot chat.\n'
        '• Restore a backup by sending a .db/.sqlite file with /restoredb, or reply to the file with /restoredb.\n'
        '• Reset permanently removes current records and initializes a fresh database.')


async def send_database_copy(q,context):
    import tempfile
    with tempfile.NamedTemporaryFile(delete=False,suffix='.db') as temp:
        temp_path=temp.name
    source=None
    target=None
    try:
        source=sqlite3.connect(DB_NAME)
        target=sqlite3.connect(temp_path)
        source.backup(target)
        target.close()
        target=None
        source.close()
        source=None
        timestamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        with open(temp_path,'rb') as database_file:
            await context.bot.send_document(
                chat_id=q.from_user.id,
                document=database_file,
                filename=f'phantom_database_{timestamp}.db',
                caption='💾 Current PHANTOM SQLite database. Open with a SQLite viewer.')
    finally:
        if source is not None:
            source.close()
        if target is not None:
            target.close()
        if os.path.exists(temp_path):
            os.remove(temp_path)


def recreate_database():
    global DB_NAME
    import tempfile

    database_path=os.path.abspath(DB_NAME)
    database_dir=os.path.dirname(database_path)
    os.makedirs(database_dir,exist_ok=True)
    descriptor,temp_path=tempfile.mkstemp(
        prefix='phantom_new_database_',suffix='.db',dir=database_dir)
    os.close(descriptor)
    original_db_name=DB_NAME
    try:
        DB_NAME=temp_path
        init_db()
        with db() as connection:
            result=connection.execute('PRAGMA integrity_check').fetchone()[0]
        if result!='ok':
            raise RuntimeError(f'New database integrity check failed: {result}')
        DB_NAME=original_db_name
        os.replace(temp_path,database_path)
    finally:
        DB_NAME=original_db_name
        for path in (temp_path,temp_path+'-wal',temp_path+'-shm'):
            if os.path.exists(path):
                os.remove(path)


@owner_only
async def restore_database(update,context):
    message=update.effective_message
    reply=getattr(message,'reply_to_message',None)
    doc=getattr(message,'document',None)
    if not doc and reply:
        doc=getattr(reply,'document',None)
    if not doc or not str(doc.file_name or '').lower().endswith(('.db','.sqlite')):
        return await message.reply_text(
            database_restore_menu_text(),
            reply_markup=database_restore_keyboard())
    try:
        tg_file=await doc.get_file()
        backup_bytes=await tg_file.download_as_bytearray()
        import tempfile, shutil
        with tempfile.NamedTemporaryFile(delete=False,suffix='.db') as tmp:
            tmp.write(backup_bytes)
            tmp_path=tmp.name
        test_con=sqlite3.connect(tmp_path)
        tables=test_con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        test_con.close()
        if not tables:
            os.remove(tmp_path)
            return await message.reply_text('❌ The uploaded file is not a valid SQLite database.')
        shutil.copyfile(tmp_path,DB_NAME)
        os.remove(tmp_path)
        init_db()
        await message.reply_text('✅ Database restored successfully! All tables, orders, settings, and admins reloaded.')
    except Exception as e:
        log.exception('Database restore failed')
        await message.reply_text(f'❌ Database restore failed: {str(e)[:350]}')

@admin_only
async def forward_channel(update,context):
    if not is_admin(update.effective_user.id): return
    if not update.message.reply_to_message:
        return await update.message.reply_text('Reply to the source message with /forward to forward it to the configured channel.')
    if not channel_id(): return await update.message.reply_text('Configure a channel first with /setchannel.')
    try:
        await context.bot.forward_message(chat_id=channel_id(),from_chat_id=update.message.reply_to_message.chat_id,message_id=update.message.reply_to_message.message_id)
        await update.message.reply_text('✅ Forwarded to channel with Telegram attribution.')
    except Exception as e: await update.message.reply_text(f'❌ Forward failed: {e}')


ADMIN_COMMAND_HANDLERS = {
    'admin': admin_dashboard, 'adminhelp': admin_help,
    'registeruid': register_uid, 'unregisteruid': unregister_uid, 'uidinfo': uid_info,
    'addadmin': add_admin, 'removeadmin': remove_admin, 'listadmins': list_admins,
    'setprice': set_price, 'removeprice': remove_price,
    'pricelist': price_list_admin, 'pendingorders': pending_order_requests,
    'setlikeprice': set_like_price, 'addpackage': add_package,
    'delpackage': delete_package, 'shopprices': shop_prices,
    'allorders': all_orders, 'allorderinfo': all_order_info,
    'editorderinfo': edit_order_info,
    'orders': shop_orders, 'pending': payment_orders_pending,
    'orderstats': order_stats, 'orderinfo': order_info,
    'setorderstatus': set_order_status_command,
    'ordernotifyconfig': order_notify_config_menu,
    'testordernotify': test_order_notify,
    'setorderchatid': set_order_chat_id_prompt,
    'setorderbottoken': set_order_bot_token_prompt,
    'setorderchat': set_order_chat_command,
    'setorderbot': set_order_bot_token_command,
    'paymenthistory': payment_history, 'paymentsettings': payment_settings,
    'setupi': setupi, 'showupi': showupi, 'removeupi': removeupi,
    'setscanner': setscanner, 'showscanner': showscanner,
    'removescanner': removescanner, 'pendingpayments': pending_payments,
    'setautolike': set_autolike, 'updatelikes': update_likes,
    'completeautolike': complete_autolike, 'stopautolike': stop_autolike,
    'orderstatus': order_status,
    'addemojipack': add_emoji_pack, 'listemojipacks': list_emoji_packs,
    'setmessage': set_message, 'senduid': send_uid, 'forwarduid': forward_uid,
    'registrationtemplate': registration_template_menu,
    'likeupdatetemplate': like_update_template_menu,
    'automaticuidupdate': automatic_uid_update, 'saveemojipack': save_emoji_pack_command,
    'setchannel': set_channel, 'channelinfo': channel_info, 'testchannel': test_channel,
    'addchannel': add_channel, 'addgroup': add_group,
    'listchannels': list_channels, 'listgroups': list_groups,
    'removechannel': remove_channel, 'removegroup': remove_group,
    'broadcast': broadcast, 'send': send_user, 'stats': stats, 'users': users,
    'tickets': tickets, 'history': history, 'backup': backup, 'restoredb': restore_database, 'restore': restore_database, 'forward': forward_channel,
    'schedule': schedule_message, 'scheduled': list_scheduled, 'cancelschedule': cancel_scheduled,
}


def main():
    if not BOT_TOKEN or ADMIN_ID <= 0:
        raise SystemExit('Set BOT_TOKEN and the original owner ADMIN_ID in .env before starting.')
    init_db()
    if not all_admin_ids(): raise SystemExit('Set at least one admin ID in .env or the bot database.')
    app=Application.builder().token(BOT_TOKEN).post_init(post_init).post_stop(post_stop).build()
    for cmd,fn in {'start':start,'help':help_user,'buy':buy,'prices':public_price_list,'subscribe':subscribe,'unsubscribe':unsubscribe,'myid':myid,'myorders':my_orders,**ADMIN_COMMAND_HANDLERS}.items():
        app.add_handler(CommandHandler(cmd,fn))
    app.add_handler(CallbackQueryHandler(
        admin_panel_callbacks,pattern=r'^admin:'))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler((filters.TEXT|filters.PHOTO|filters.VIDEO|filters.Document.ALL) & ~filters.COMMAND,handle_message))
    app.add_handler(MessageHandler(
        filters.ALL & ~filters.COMMAND,handle_any_admin_broadcast_message),group=1)
    app.add_handler(MessageHandler(
        filters.ALL & ~filters.COMMAND,handle_admin_auto_delete),group=2)
    log.info('PHANTOM AUTOLIKE bot starting')
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__=='__main__': main()
