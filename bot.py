import asyncio
import logging
import os
from datetime import datetime, timezone
from telethon import TelegramClient, errors, functions, types, utils
from telethon.sessions import StringSession
from telethon.extensions import html

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('monolit')
CATALOG = 'https://t.me/+H5E_lkfVzCAxZDUy'
RULES = 'https://t.me/c/3998804935/1'
PACKS = ('tovarka_mereja', 'FinanceEmoji', 'MickeyMouseEmoji')
WELCOME = f'''🔥 <b>Вітаємо</b> у <b>MONOLIT STORE</b> 🔥
Ваше звернення отримано — скидайте в чат що обрали.

🚀 Весь актуальний асортимент зібрано у нашому основному каталозі:

👉 <a href="{CATALOG}"><b>ЖМАКАЙ</b></a> 👈

Ми працюємо у форматі індивідуального байєр-викупу напряму з фабрик. Щоб ознайомитися з правилами оплати та термінами доставки, переходьте сюди:

👉 <a href="{RULES}"><b>НАТИСКАЙ</b></a> 👈

Кидайте сюди скріншот або фото речі, яка вас зацікавила, та ваші заміри! І напишіть, будь ласка, де саме ви про нас дізналися:

<b>Instagram / TikTok / OLX</b>? 📩'''

async def emoji_map(client, premium):
    result = {}
    if os.getenv('CUSTOM_EMOJI', '1') == '0':
        return result
    for pack in PACKS:
        try:
            stickers = await client(functions.messages.GetStickerSetRequest(types.InputStickerSetShortName(pack), hash=0))
        except errors.FloodWaitError:
            raise
        except errors.RPCError as exc:
            log.warning('Emoji pack %s: %s', pack, type(exc).__name__)
            continue
        for doc in getattr(stickers, 'documents', []):
            if getattr(doc, 'mime_type', '') not in ('application/x-tgsticker', 'video/webm'):
                continue
            for attr in getattr(doc, 'attributes', []):
                if isinstance(attr, types.DocumentAttributeCustomEmoji) and attr.alt in '🔥🚀👉👈📩' and (premium or attr.free):
                    result.setdefault(attr.alt, doc.id)
    log.info('Animated emoji types available: %s/5', len(result))
    return result

def message(emoji):
    text, entities = html.parse(WELCOME)
    offset = 0
    for ch in text:
        size = len(ch.encode('utf-16-le')) // 2
        if ch in emoji:
            entities.append(types.MessageEntityCustomEmoji(offset=offset, length=size, document_id=emoji[ch]))
        offset += size
    entities.sort(key=lambda e: (e.offset, -e.length))
    return text, entities

async def pending(client, peer):
    return await client(functions.messages.GetChatInviteImportersRequest(peer=peer, requested=True, offset_date=None, offset_user=types.InputUserEmpty(), limit=100))

async def run(client):
    me = await client.get_me()
    if me.bot:
        raise RuntimeError('Use a manager account, not a bot token')
    chat_id = int(os.getenv('CHAT_ID', '-1003654905949'))
    delay = max(10, int(os.getenv('JOIN_DELAY_SECONDS', '10')))
    peer = None
    async for dialog in client.iter_dialogs():
        if dialog.id == chat_id:
            peer = dialog.input_entity
            break
    if peer is None:
        raise RuntimeError('Channel not found in manager dialogs; check CHAT_ID')
    await pending(client, peer)  # verify admin access before starting
    emoji = await emoji_map(client, bool(getattr(me, 'premium', False)))
    text, entities = message(emoji)
    _, fallback = message({})
    cutoff = datetime.now(timezone.utc).replace(microsecond=0)
    processed = set()
    log.info('READY: channel %s; delay %ss; only requests arriving after startup', chat_id, delay)
    while True:
        try:
            data = await pending(client, peer)
            users = {u.id: u for u in data.users}
            queue = sorted((r for r in data.importers if r.date >= cutoff and (r.user_id, r.date) not in processed), key=lambda r: r.date)
            if not queue:
                await asyncio.sleep(15)
                continue
            for request in queue:
                key = (request.user_id, request.date)
                if request.user_id not in users:
                    processed.add(key)
                    continue
                await asyncio.sleep(delay)
                # Confirm the person still has a pending request before contacting them.
                fresh = await pending(client, peer)
                if not any(r.user_id == request.user_id and r.date == request.date for r in fresh.importers):
                    processed.add(key)
                    continue
                user = next((u for u in fresh.users if u.id == request.user_id), None)
                if user is None or getattr(user, 'bot', False) or getattr(user, 'deleted', False):
                    processed.add(key)
                    continue
                processed.add(key)
                try:
                    try:
                        await client.send_message(user, text, formatting_entities=entities, link_preview=True)
                    except errors.RPCError as exc:
                        if emoji and type(exc).__name__ in ('EntityBoundsInvalidError', 'PremiumAccountRequiredError', 'DocumentInvalidError', 'CustomEmojiInvalidError'):
                            await client.send_message(user, text, formatting_entities=fallback, link_preview=True)
                        else:
                            raise
                    await client(functions.messages.HideChatJoinRequestRequest(peer=peer, user_id=utils.get_input_user(user), approved=True))
                    log.info('Welcome sent; join request approved')
                except (errors.FloodWaitError, errors.PeerFloodError):
                    raise
                except errors.RPCError as exc:
                    log.warning('Request left for manual review if still pending: %s', type(exc).__name__)
        except errors.FloodWaitError as exc:
            log.warning('Telegram requires a pause of %ss. Interrupted request requires manual review.', exc.seconds)
            await asyncio.sleep(exc.seconds + 1)
        except errors.PeerFloodError:
            log.error('Telegram restricted messaging. Automation paused; stop service and review account status.')
            await asyncio.Event().wait()

async def main():
    required = ('API_ID', 'API_HASH', 'TG_SESSION')
    if any(not os.getenv(k) for k in required):
        raise SystemExit('Set API_ID, API_HASH and TG_SESSION in Railway Variables')
    client = TelegramClient(StringSession(os.environ['TG_SESSION']), int(os.environ['API_ID']), os.environ['API_HASH'], flood_sleep_threshold=0, request_retries=0)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise SystemExit('Session invalid or revoked; run login.py locally again')
        await run(client)
    finally:
        await client.disconnect()

if __name__ == '__main__':
    asyncio.run(main())
