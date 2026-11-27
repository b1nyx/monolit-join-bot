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


def load_env():
    path = Path(__file__).with_name('.env')
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip() or line.lstrip().startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class APIError(Exception):
    pass


def api(token, method, **params):
    req = Request(f'https://api.telegram.org/bot{token}/{method}',
                  data=json.dumps(params).encode('utf-8'),
                  headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=50) as response:
            result = json.load(response)
    except HTTPError as e:
        try:
            description = json.load(e).get('description', 'HTTP error')
        except (ValueError, OSError):
            description = 'HTTP error'
        raise APIError(f'{method}: {e.code} {description}') from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise APIError(f'{method}: network or response error') from None
    if not result.get('ok'):
        raise APIError(f'{method}: {result.get("description", "unknown error")}')
    return result['result']


def welcome(catalog, rules, manager):
    return (
        '♠️ <b>Вітаємо у MONOLIT STORE</b> ♠️\n'
        'Ваше звернення отримано — обирайте, що вам до вподоби.\n\n'
        '🌐 Весь актуальний асортимент зібрано у нашому основному каталозі:\n\n'
        f'☞ <a href="{html.escape(catalog, quote=True)}"><b>ЖМАКАЙ</b></a> ☜\n\n'
        'Ми працюємо у форматі індивідуального байєр-викупу напряму з фабрик. '
        'Щоб ознайомитися з правилами оплати та термінами доставки, переходьте сюди:\n\n'
        f'☞ <a href="{html.escape(rules, quote=True)}"><b>НАТИСКАЙ</b></a> ☜\n\n'
        'Кидайте менеджеру скріншот або фото речі, яка вас зацікавила, та ваші заміри! '
        'І напишіть, будь ласка, де саме ви про нас дізналися:\n\n'
        '<b>Instagram / TikTok / OLX?</b> ✉️\n\n'
        f'<a href="{html.escape(manager, quote=True)}"><b>Написати менеджеру</b></a>'
    )


def process(update, call, target, message, manager):
    join = update.get('chat_join_request')
    if join:
        chat = join['chat']
        if chat['id'] != target:
            log.info('Заявка в другом чате: %s (%s); пропущена', chat.get('title'), chat['id'])
            return
        try:
            call('sendMessage', chat_id=join['user_chat_id'], text=message,
                 parse_mode='HTML', link_preview_options={'is_disabled': True},
                 reply_markup={'inline_keyboard': [[{'text': 'Написати менеджеру', 'url': manager}]]})
            log.info('Приветствие отправлено')
        except APIError as exc:
            log.warning('Приветствие не отправлено: %s', exc)
        # Even if the private message failed, admit the applicant.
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
    if incoming.get('chat', {}).get('type') == 'private' and incoming.get('text', '').startswith('/start'):
        try:
            call('sendMessage', chat_id=incoming['chat']['id'], text=message, parse_mode='HTML',
                 link_preview_options={'is_disabled': True},
                 reply_markup={'inline_keyboard': [[{'text': 'Написати менеджеру', 'url': manager}]]})
        except APIError as exc:
            log.warning('Ответ /start не отправлен: %s', exc)


def main():
    load_env()
    token = os.environ.get('BOT_TOKEN', '')
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]+', token):
        raise SystemExit('Укажите BOT_TOKEN в .env или переменных хостинга.')
    try:
        target = int(os.environ.get('CHAT_ID', '0'))
    except ValueError:
        raise SystemExit('CHAT_ID должен быть целым числом.') from None
    links = [os.environ.get(k, '') for k in ('CATALOG_URL', 'RULES_URL', 'MANAGER_URL')]
    if any(not u.startswith('https://') or 'example.' in u or 'REPLACE' in u for u in links):
        raise SystemExit('Укажите реальные HTTPS-ссылки CATALOG_URL, RULES_URL и MANAGER_URL.')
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
    log.info('Бот @%s запущен; CHAT_ID=%s', me['username'], target)
    if not target:
        log.info('Режим настройки: заявки не одобряются. Добавьте бота в чат или измените его права, чтобы увидеть CHAT_ID в логах.')
    offset = None
    message = welcome(*links)
    while True:
        try:
            params = {'timeout': 30, 'allowed_updates': ['chat_join_request', 'my_chat_member', 'message']}
            if offset is not None:
                params['offset'] = offset
            for update in call('getUpdates', **params):
                try:
                    process(update, call, target, message, links[2])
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
