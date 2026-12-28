import os, asyncio, threading
from flask import Flask, request, jsonify, send_file
from telethon import TelegramClient
from telethon.sessions import StringSession

app=Flask(__name__)
API_ID=int(os.environ.get('TG_API_ID','0'))
API_HASH=os.environ.get('TG_API_HASH','')
PHONE=os.environ.get('TG_PHONE','')
state={'status':'starting','me':None}
loop=asyncio.new_event_loop()
client=None
phone_code_hash=None

def run_loop():
    asyncio.set_event_loop(loop)
    loop.run_forever()
threading.Thread(target=run_loop,daemon=True).start()

def coro(c):
    return asyncio.run_coroutine_threadsafe(c,loop).result(timeout=60)

# --- calls ---
calls=None
async def start_calls():
    global calls
    if calls: return
    from pytgcalls import PyTgCalls, filters
    from pytgcalls.types import ChatUpdate, MediaStream, RecordStream
    calls=PyTgCalls(client)
    @calls.on_update(filters.chat_update(ChatUpdate.Status.INCOMING_CALL))
    async def incoming(_,update):
        state['call']=update.chat_id
        await calls.play(update.chat_id, MediaStream('greeting.mp3'))
        await calls.record(update.chat_id, RecordStream('call.raw'))
    await calls.start()
    state['calls']='ready'

async def init():
    global client
    sess=os.environ.get('TG_SESSION','')
    client=TelegramClient(StringSession(sess) if sess else StringSession(),API_ID,API_HASH,device_model='HONOR X8c',system_version='Android 14',app_version='11.0.0',lang_code='ar',system_lang_code='ar')
    await client.connect()
    if await client.is_user_authorized():
        me=await client.get_me()
        state.update(status='authorized',me=me.username)
        await start_calls()
    else:
        state.update(status='needs_login')
coro(init())

@app.get('/')
def home():
    return jsonify(state)

@app.post('/login')
def login():
    global phone_code_hash
    async def f():
        global phone_code_hash
        r=await client.send_code_request(PHONE)
        phone_code_hash=r.phone_code_hash
        return {'type':type(r.type).__name__,'next':type(r.next_type).__name__ if r.next_type else None,'timeout':r.timeout}
    try:
        return jsonify(result=coro(f()))
    except Exception as e:
        return jsonify(error=type(e).__name__,detail=str(e)),500

@app.post('/code')
def code():
    data=request.get_json(force=True)
    async def f():
        await client.sign_in(PHONE,data['code'],phone_code_hash=phone_code_hash)
        me=await client.get_me()
        state.update(status='authorized',me=me.username)
        await start_calls()
        return {'me':me.username,'session':client.session.save()}
    return jsonify(coro(f()))


@app.post('/call')
def call():
    from pytgcalls.types import MediaStream, RecordStream
    async def f():
        await calls.play(1640776815, MediaStream('greeting.mp3'))
        await calls.record(1640776815, RecordStream('call.raw'))
        return {'calling':1640776815}
    try: return jsonify(coro(f()))
    except Exception as e: return jsonify(error=type(e).__name__,detail=str(e)),500

@app.post('/voicechat')
def voicechat():
    from telethon.tl.functions.channels import CreateChannelRequest, InviteToChannelRequest
    from telethon.tl.functions.phone import CreateGroupCallRequest
    from pytgcalls.types import MediaStream, RecordStream
    async def f():
        if not state.get('group'):
            r=await client(CreateChannelRequest(title='YOYO',about='مكالمة يويو',megagroup=True))
            g=r.chats[0]; state['group']=g.id
            try: await client(InviteToChannelRequest(g,[1640776815]))
            except Exception as e: state['invite']=str(e)
            await client.send_message(g,'ادخل المحادثة الصوتية')
        gid=-1000000000000-state['group'] if state['group']<1000000000000 else -state['group']
        await calls.play(gid, MediaStream('greeting.mp3'))
        await calls.record(gid, RecordStream('call.raw'))
        return {'group':state['group'],'gid':gid}
    try: return jsonify(coro(f()))
    except Exception as e: return jsonify(error=type(e).__name__,detail=str(e)),500


@app.post('/play')
def play():
    from pytgcalls.types import MediaStream
    f=request.files.get('audio')
    if not f: return jsonify(error='no audio'),400
    f.save('reply.mp3')
    chat=int(request.form.get('chat','1640776815'))
    async def g():
        await calls.play(chat, MediaStream('reply.mp3'))
        return {'playing':chat}
    try: return jsonify(coro(g()))
    except Exception as e: return jsonify(error=type(e).__name__,detail=str(e)),500

@app.get('/recorded')
def recorded():
    import os
    if not os.path.exists('call.raw'): return jsonify(error='none'),404
    return send_file('call.raw',mimetype='application/octet-stream')

if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.environ.get('PORT','10000')))
