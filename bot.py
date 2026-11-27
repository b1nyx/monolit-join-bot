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

def pointer_from_saved(msg):
    raw = msg.raw_text or ''
    encoded = raw.encode('utf-16-le')
    # Either a forwarded original welcome or an explicitly marked single emoji.
    if raw.startswith('MONOLIT_POINTER '):
        start = len('MONOLIT_POINTER '.encode('utf-16-le')) // 2
        candidates = [e for e in (msg.entities or []) if isinstance(e, types.MessageEntityCustomEmoji) and e.offset == start]
    elif 'MONOLIT STORE' in raw and 'ЖМАКАЙ' in raw and 'НАТИСКАЙ' in raw:
        end = len(raw[:raw.index('ЖМАКАЙ')].encode('utf-16-le')) // 2
        candidates = [e for e in (msg.entities or []) if isinstance(e, types.MessageEntityCustomEmoji) and e.offset + e.length <= end and not encoded[(e.offset + e.length)*2:end*2].decode('utf-16-le').strip()]
    else:
        return None
    if len(candidates) != 1:
        return None
    e = candidates[0]
    alt = encoded[e.offset*2:(e.offset+e.length)*2].decode('utf-16-le')
    return alt, e.document_id

async def saved_pointer(client):
    async for msg in client.iter_messages('me', limit=30):
        pointer = pointer_from_saved(msg)
        if pointer:
            log.info('Original pointer loaded from Saved Messages')
            return pointer
    raise RuntimeError('Original pointer missing: forward the original welcome to manager Saved Messages, then redeploy (see README)')

def message(emoji, pointer=None):
    markup = WELCOME.replace('👉', pointer[0]) if pointer else WELCOME
    text, entities = html.parse(markup)
    # Locate the two leading pointers independently of their underlying Unicode emoji.
    special = set()
    if pointer:
        for label in ('ЖМАКАЙ', 'НАТИСКАЙ'):
            i = text.index(pointer[0] + ' ' + label)
            special.add(i)
    offset = 0
    i = 0
    while i < len(text):
        if i in special:
            size = len(pointer[0].encode('utf-16-le')) // 2
            entities.append(types.MessageEntityCustomEmoji(offset=offset, length=size, document_id=pointer[1]))
            offset += size
            i += len(pointer[0])
            continue
        ch = text[i]
        size = len(ch.encode('utf-16-le')) // 2
        if ch in emoji:
            entities.append(types.MessageEntityCustomEmoji(offset=offset, length=size, document_id=emoji[ch]))
        offset += size
        i += 1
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
    pointer = await saved_pointer(client) if os.getenv('CUSTOM_EMOJI', '1') != '0' else None
    text, entities = message(emoji, pointer)
    canonical_text, fallback = message({})
    cutoff = datetime.now(timezone.utc).replace(microsecond=0)
    process_old = os.getenv('PROCESS_OLD_REQUESTS', '0').strip().lower() in ('1', 'true', 'yes')
    processed = set()
    log.info('READY: channel %s; delay %ss; pending backlog %s', chat_id, delay, 'enabled' if process_old else 'disabled (new requests only)')
    while True:
        try:
            data = await pending(client, peer)
            users = {u.id: u for u in data.users}
            queue = sorted((r for r in data.importers if (process_old or r.date >= cutoff) and (r.user_id, r.date) not in processed), key=lambda r: r.date)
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
                    already_sent = False
                    if request.date < cutoff:
                        async for previous in client.iter_messages(user, limit=30):
                            if previous.date < request.date:
                                break
                            if previous.out and previous.raw_text in (text, canonical_text):
                                already_sent = True
                                break
                    if not already_sent:
                        try:
                            await client.send_message(user, text, formatting_entities=entities, link_preview=True)
                        except errors.RPCError as exc:
                            if not pointer and emoji and type(exc).__name__ in ('EntityBoundsInvalidError', 'PremiumAccountRequiredError', 'DocumentInvalidError', 'CustomEmojiInvalidError'):
                                await client.send_message(user, text, formatting_entities=fallback, link_preview=True)
                            else:
                                raise
                    else:
                        log.info('Matching welcome found in recent history; not sending twice')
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
