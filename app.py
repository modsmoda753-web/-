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
        sent=0
        async def sender():
            nonlocal sent
            while True:
                await asyncio.sleep(1)
                try:
                    data=open('call.raw','rb').read()
                except Exception:
                    continue
                p=subprocess.run(['ffmpeg','-v','error','-i','pipe:0','-f','s16le','-ar','16000','-ac','1','pipe:1'],input=data,capture_output=True)
                pcm=p.stdout
                if len(pcm)<=sent: continue
                chunk=pcm[sent:]; sent=len(pcm)
                await session.send_realtime_input(audio=types.Blob(data=chunk,mime_type='audio/pcm;rate=16000'))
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


# --- Telegram bot relay (permanent, on Railway) ---
import urllib.request as _u, json as _j, threading as _t
_relay={'msgs':[],'offset':0}
def _api(method,payload=None):
    tok=os.environ.get('BOT_TOKEN','')
    req=_u.Request(f'https://api.telegram.org/bot{tok}/{method}',data=_j.dumps(payload or {}).encode(),headers={'Content-Type':'application/json'})
    return _j.load(_u.urlopen(req,timeout=40))
def _relay_loop():
    while True:
        try:
            d=_api('getUpdates',{'offset':_relay['offset'],'timeout':30,'allowed_updates':['message','business_message']})
            for up in d.get('result',[]):
                _relay['offset']=up['update_id']+1
                m=up.get('business_message') or up.get('message') or {}
                if not m: continue
                rec={'update_id':up['update_id'],'message_id':m.get('message_id'),'chat_id':(m.get('chat') or {}).get('id'),'business_connection_id':m.get('business_connection_id'),'from':(m.get('from') or {}).get('id'),'text':m.get('text'),'voice':bool(m.get('voice')),'voice_file_id':(m.get('voice') or {}).get('file_id'),'sticker':(m.get('sticker') or {}).get('file_id'),'caption':m.get('caption'),'photo':((m.get('photo') or [{}])[-1].get('file_id')),'video':(m.get('video') or {}).get('file_id'),'document':(m.get('document') or {}).get('file_id'),'animation':(m.get('animation') or {}).get('file_id'),'video_note':(m.get('video_note') or {}).get('file_id'),'audio':(m.get('audio') or {}).get('file_id')}
                _relay['msgs'].append(rec)
                if rec['business_connection_id']:
                    try: _api('readBusinessMessage',{'business_connection_id':rec['business_connection_id'],'chat_id':rec['chat_id'],'message_id':rec['message_id']})
                    except Exception: pass
                    try: _api('sendChatAction',{'business_connection_id':rec['business_connection_id'],'chat_id':rec['chat_id'],'action':'record_voice' if rec['voice'] else 'typing'})
                    except Exception: pass
        except Exception as e:
            state['relay_error']=str(e)[:200]
            import time; time.sleep(5)
_t.Thread(target=_relay_loop,daemon=True).start()
@app.get('/inbox')
def inbox():
    after=request.args.get('after',0,type=int)
    return jsonify([m for m in _relay['msgs'] if m['update_id']>after])
@app.post('/send')
def send():
    d=request.get_json(force=True)
    payload={'chat_id':d['chat_id']}
    if d.get('business_connection_id'): payload['business_connection_id']=d['business_connection_id']
    if d.get('text'):
        payload['text']=d['text']; return jsonify(_api('sendMessage',payload))
    if d.get('sticker'):
        payload['sticker']=d['sticker']; return jsonify(_api('sendSticker',payload))
    if d.get('reaction'):
        payload['message_id']=d['message_id']; payload['reaction']=[{'type':'emoji','emoji':d['reaction']}]
        return jsonify(_api('setMessageReaction',payload))
    return jsonify(error='nothing'),400
@app.post('/sendvoice')
def sendvoice():
    import urllib.request as u, uuid
    f=request.files['audio']; data=f.read()
    tok=os.environ.get('BOT_TOKEN','')
    boundary=uuid.uuid4().hex
    parts=[]
    for k in ('chat_id','business_connection_id'):
        if request.form.get(k): parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{request.form[k]}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="voice"; filename="reply.ogg"\r\nContent-Type: audio/ogg\r\n\r\n'.encode()+data+f'\r\n--{boundary}--\r\n'.encode())
    req=u.Request(f'https://api.telegram.org/bot{tok}/sendVoice',data=b''.join(parts),headers={'Content-Type':f'multipart/form-data; boundary={boundary}'})
    return jsonify(_j.load(u.urlopen(req,timeout=60)))


@app.get('/file/<fid>')
def getfile(fid):
    from flask import Response
    d=_api('getFile',{'file_id':fid})
    path=d['result']['file_path']
    tok=os.environ.get('BOT_TOKEN','')
    data=_u.urlopen(f'https://api.telegram.org/file/bot{tok}/{path}',timeout=120).read()
    return Response(data,mimetype='application/octet-stream')

if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.environ.get('PORT','10000')))
