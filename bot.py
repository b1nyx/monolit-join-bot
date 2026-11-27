import html
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('monolit')
CATALOG = 'https://t.me/+H5E_lkfVzCAxZDUy'
RULES = 'https://t.me/c/3998804935/1'
PACKS = ('tovarka_mereja', 'FinanceEmoji', 'MickeyMouseEmoji')
EMOJIS = {'FIRE': '🔥', 'ROCKET': '🚀', 'RIGHT': '👉', 'LEFT': '👈', 'MAIL': '📩'}


def load_env():
    path = Path(__file__).with_name('.env')
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip() or line.lstrip().startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class APIError(Exception):
    def __init__(self, method, code, description, retry_after=0):
        super().__init__(f'{method}: {code} {description}')
        self.code = code
        self.retry_after = retry_after


def api(token, method, **params):
    req = Request(f'https://api.telegram.org/bot{token}/{method}',
                  data=json.dumps(params).encode('utf-8'),
                  headers={'Content-Type': 'application/json'})
    while True:
        try:
            with urlopen(req, timeout=50) as response:
                result = json.load(response)
        except HTTPError as exc:
            try:
                result = json.load(exc)
            except (ValueError, OSError):
                result = {'error_code': exc.code, 'description': 'HTTP error'}
            result.setdefault('error_code', exc.code)
        except (URLError, TimeoutError, OSError, ValueError):
            raise APIError(method, 0, 'network or response error') from None
        if result.get('ok'):
            return result['result']
        err = APIError(method, result.get('error_code', 0), result.get('description', 'unknown error'),
                       result.get('parameters', {}).get('retry_after', 0))
        if err.code == 429:
            delay = max(1, int(err.retry_after or 30))
            log.warning('Telegram rate limit: pause %s seconds (%s)', delay, method)
            time.sleep(delay + 1)
            # Do not retry an expired unsolicited join-request message blindly:
            # Telegram itself checks whether the temporary chat is still accessible.
            continue
        raise err


def emoji_map(call):
    result = {}
    if os.getenv('CUSTOM_EMOJI', '1') == '0':
        return result
    for pack in PACKS:
        try:
            stickers = call('getStickerSet', name=pack)['stickers']
        except (APIError, KeyError) as exc:
            log.warning('Emoji pack %s unavailable: %s', pack, exc)
            continue
        for s in stickers:
            base = s.get('emoji', '').replace('\ufe0f', '')
            if not (s.get('is_animated') or s.get('is_video')) or not s.get('custom_emoji_id'):
                continue
            for key, val in EMOJIS.items():
                if base == val:
                    result.setdefault(key, (s['custom_emoji_id'], s['emoji']))
    for key, base in EMOJIS.items():
        override = os.getenv('EMOJI_' + key, '').strip()
        if override:
            if re.fullmatch(r'\d+', override):
                result[key] = (override, base)
            else:
                log.warning('Invalid EMOJI_%s; automatic selection retained', key)
        if key in result:
            log.info('Emoji %s selected: %s', key, result[key][0])
        else:
            log.info('Emoji %s: standard fallback', key)
    return result


def welcome(catalog=CATALOG, rules=RULES, custom=None):
    custom = custom or {}
    def e(key):
        if key in custom:
            ident, alt = custom[key]
            return f'<tg-emoji emoji-id="{html.escape(str(ident), quote=True)}">{html.escape(alt)}</tg-emoji>'
        return EMOJIS[key]
    return (
        f'{e("FIRE")} <b>Вітаємо</b> у <b>MONOLIT STORE</b> {e("FIRE")}\n'
        'Ваше звернення отримано — скидайте в чат що обрали.\n\n'
        f'{e("ROCKET")} Весь актуальний асортимент зібрано у нашому основному каталозі:\n\n'
        f'{e("RIGHT")} <a href="{html.escape(catalog, quote=True)}"><b>ЖМАКАЙ</b></a> {e("LEFT")}\n\n'
        'Ми працюємо у форматі індивідуального байєр-викупу напряму з фабрик. '
        'Щоб ознайомитися з правилами оплати та термінами доставки, переходьте сюди:\n\n'
        f'{e("RIGHT")} <a href="{html.escape(rules, quote=True)}"><b>НАТИСКАЙ</b></a> {e("LEFT")}\n\n'
        'Кидайте сюди скріншот або фото речі, яка вас зацікавила, та ваші заміри! '
        'І напишіть, будь ласка, де саме ви про нас дізналися:\n\n'
        f'<b>Instagram / TikTok / OLX</b>? {e("MAIL")}'
    )


def send_welcome(call, chat_id, catalog, rules, custom, manager=''):
    params = dict(chat_id=chat_id, parse_mode='HTML',
                  link_preview_options={'url': catalog, 'is_disabled': False})
    if manager:
        params['reply_markup'] = {'inline_keyboard': [[{'text': 'Написати менеджеру', 'url': manager}]]}
    try:
        result = call('sendMessage', text=welcome(catalog, rules, custom), **params)
    except APIError as exc:
        # Retry only a definite bad-request failure, not ambiguous network failures.
        if not custom or exc.code != 400:
            raise
        log.warning('Custom emoji message rejected; sending standard emoji version: %s', exc)
        result = call('sendMessage', text=welcome(catalog, rules), **params)
    if custom and not any(e.get('type') == 'custom_emoji' for e in result.get('entities', [])):
        log.info('Telegram returned no custom emoji entities; check Premium or bot eligibility')
    return result


def process(update, call, target, catalog, rules, custom, delay, manager='', manager_chat=0, sleep=time.sleep):
    join = update.get('chat_join_request')
    if join:
        chat = join['chat']
        if chat['id'] != target:
            log.info('Заявка в другом чате: %s; CHAT_ID=%s; пропущена', chat.get('title'), chat['id'])
            return
        try:
            if time.time() - join['date'] < 285:
                send_welcome(call, join['user_chat_id'], catalog, rules, custom, manager)
                log.info('Приветствие отправлено')
            else:
                log.warning('Заявка старше окна отправки приветствия; только одобрение')
        except APIError as exc:
            log.warning('Приветствие не отправлено: %s', exc)
        log.info('Пауза перед одобрением: %s сек.', delay)
        sleep(delay)
        try:
            call('approveChatJoinRequest', chat_id=chat['id'], user_id=join['from']['id'])
            log.info('Заявка одобрена')
        except APIError as exc:
            log.warning('Заявка не одобрена: %s', exc)
        return
    member = update.get('my_chat_member')
    if member:
        chat = member['chat']
        log.info('Чат: %s; CHAT_ID=%s; статус бота: %s', chat.get('title'), chat['id'], member['new_chat_member']['status'])
        return
    incoming = update.get('message', {})
    if incoming.get('chat', {}).get('type') != 'private':
        return
    cid = incoming['chat']['id']
    txt = incoming.get('text', '')
    try:
        if txt == '/id':
            call('sendMessage', chat_id=cid, text=f'Ваш ID: {cid}')
        elif txt.startswith('/emojiids'):
            entities = [e for e in incoming.get('entities', []) if e.get('type') == 'custom_emoji']
            if entities:
                call('sendMessage', chat_id=cid, text='\n'.join(e['custom_emoji_id'] for e in entities))
            else:
                call('sendMessage', chat_id=cid, text='Надішліть /emojiids та потрібні кастомні емодзі одним повідомленням.')
        elif txt.split(maxsplit=1)[0:1] == ['/start']:
            send_welcome(call, cid, catalog, rules, custom, manager)
        elif manager_chat and cid != manager_chat:
            call('forwardMessage', chat_id=manager_chat, from_chat_id=cid, message_id=incoming['message_id'])
        elif manager_chat and cid == manager_chat and incoming.get('reply_to_message'):
            original = incoming['reply_to_message'].get('forward_origin', {})
            recipient = original.get('sender_user', {}).get('id') if original.get('type') == 'user' else None
            if recipient and recipient != manager_chat:
                call('copyMessage', chat_id=recipient, from_chat_id=cid, message_id=incoming['message_id'])
    except APIError as exc:
        log.warning('Ошибка обработки личного сообщения: %s', exc)


def main():
    load_env()
    token = os.environ.get('BOT_TOKEN', '').strip()
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]+', token):
        raise SystemExit('Укажите BOT_TOKEN в Railway → сервис → Variables и нажмите Deploy.')
    try:
        target = int(os.environ.get('CHAT_ID', '0'))
        delay = int(os.environ.get('JOIN_DELAY_SECONDS', '10'))
        manager_chat = int(os.environ.get('MANAGER_CHAT_ID', '0'))
        if not 1 <= delay <= 120:
            raise ValueError
    except ValueError:
        raise SystemExit('CHAT_ID и MANAGER_CHAT_ID — целые числа; JOIN_DELAY_SECONDS — от 1 до 120.') from None
    catalog = os.getenv('CATALOG_URL', CATALOG).strip() or CATALOG
    rules = os.getenv('RULES_URL', RULES).strip() or RULES
    manager = os.getenv('MANAGER_URL', '').strip()
    if 'REPLACE' in manager or manager == 'https://t.me/МЕНЕДЖЕР':
        manager = ''
    if not all(u.startswith('https://') for u in (catalog, rules)) or (manager and not manager.startswith('https://')):
        raise SystemExit('Ссылки должны начинаться с https://')
    call = lambda method, **kw: api(token, method, **kw)
    try:
        me = call('getMe')
        if call('getWebhookInfo').get('url'):
            raise SystemExit('У бота уже есть webhook. Используйте отдельный токен или отключите старый webhook вручную.')
        if target:
            member = call('getChatMember', chat_id=target, user_id=me['id'])
            if member['status'] != 'creator' and not (member['status'] == 'administrator' and member.get('can_invite_users')):
                raise SystemExit('Бот должен быть администратором целевого чата с правом приглашать пользователей.')
    except APIError as exc:
        raise SystemExit(str(exc)) from None
    custom = emoji_map(call)
    log.info('Бот @%s запущен; CHAT_ID=%s; пауза=%s сек.', me['username'], target, delay)
    if not target:
        log.info('Режим настройки: заявки не одобряются. Добавьте бота в чат или измените его права, чтобы увидеть CHAT_ID в логах.')
    offset = None
    while True:
        try:
            params = {'timeout': 30, 'allowed_updates': ['chat_join_request', 'my_chat_member', 'message']}
            if offset is not None:
                params['offset'] = offset
            for update in call('getUpdates', **params):
                try:
                    process(update, call, target, catalog, rules, custom, delay, manager, manager_chat)
                except (KeyError, TypeError) as exc:
                    log.warning('Некорректное обновление: %s', type(exc).__name__)
                offset = update['update_id'] + 1
        except APIError as exc:
            log.warning('%s; повтор через 5 секунд', exc)
            time.sleep(5)
        except KeyboardInterrupt:
            break


if __name__ == '__main__':
    main()
