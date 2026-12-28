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


# --- Gemini Live bridge ---
async def live_bridge(chat_id):
    import subprocess, wave
    from google import genai
    from google.genai import types
    from pytgcalls.types import MediaStream
    client_g=genai.Client(api_key=os.environ.get('GEMINI_API_KEY',''),http_options={'api_version':'v1alpha'})
    config=types.LiveConnectConfig(
        response_modalities=['AUDIO'],
        system_instruction='انت YOYO، رفيق Bb. احچي عربي بلهجة عراقية قصيرة وخشنة ومضحكة. رد بسرعة بجملة او جملتين. لا ترد ابدا وهو يحچي، انتظر لحد ما يخلص كلامه ويبقى صامت، يلا رد. اذا استمر باللغو قاطعه وگله بس خل اكل خرا واحچي عدل. لا تگول برو.',
    )
    state['live']='connecting'
    async with client_g.aio.live.connect(model='gemini-2.5-flash-native-audio-preview-12-2025',config=config) as session:
        state['live']='connected'
        pos=0
        async def sender():
            nonlocal pos
            while True:
                await asyncio.sleep(1)
                try:
                    data=open('call.raw','rb').read()
                except Exception:
                    continue
                if len(data)<=pos: continue
                chunk=data[pos:]; pos=len(data)
                # decode mp3 chunk to pcm16k mono via ffmpeg
                p=subprocess.run(['ffmpeg','-v','error','-i','pipe:0','-f','s16le','-ar','16000','-ac','1','pipe:1'],input=chunk,capture_output=True)
                if p.stdout:
                    await session.send_realtime_input(audio=types.Blob(data=p.stdout,mime_type='audio/pcm;rate=16000'))
        async def receiver():
            n=0
            async for resp in session.receive():
                if resp.data:
                    n+=1
                    fn=f'live-reply-{n}.wav'
                    with wave.open(fn,'wb') as w:
                        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(resp.data)
                    await calls.play(chat_id, MediaStream(fn))
        await asyncio.gather(sender(),receiver())

@app.post('/livecall')
def livecall():
    from pytgcalls.types import MediaStream, RecordStream
    async def f():
        await calls.play(1640776815, MediaStream('greeting.mp3'))
        await calls.record(1640776815, RecordStream('call.raw'))
        async def guarded():
            try: await live_bridge(1640776815)
            except Exception as e: state['live_error']=type(e).__name__+': '+str(e)[:300]
        asyncio.ensure_future(guarded())
        return {'calling':1640776815,'live':True}
    try: return jsonify(coro(f()))
    except Exception as e: return jsonify(error=type(e).__name__,detail=str(e)),500

if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.environ.get('PORT','10000')))
