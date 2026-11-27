from getpass import getpass
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input('API_ID: ').strip())
api_hash = getpass('API_HASH (hidden): ').strip()
phone = input('Phone (+380...): ').strip()
with TelegramClient(StringSession(), api_id, api_hash).start(phone=phone, password=lambda: getpass('2FA password: ')) as client:
    print('\nTG_SESSION (secret! Copy only into Railway Variables):\n')
    print(client.session.save())
    print('\nDo not share this string or commit it to GitHub.')
