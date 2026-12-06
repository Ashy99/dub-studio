"""Rebuild Night Relay from original words, Windows SAPI voices and generated instruments."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
RATE = 24000
LENGTH = 14.0
FPS = 24
# Character, start, end, sentence, melody notes (MIDI).
LINES = [
    ("Mara", 1.00, 4.65, "Send a little light across the valley.", [66, 69, 71, 69]),
    ("Kit", 2.75, 4.40, "I see it now.", [57, 61, 64]),
    ("Mara", 5.00, 8.75, "Hold that signal till the morning.", [66, 69, 73, 71]),
    ("Kit", 6.50, 9.40, "I can hear you coming through.", [54, 57, 61, 59]),
    ("Kit", 9.75, 12.00, "Ringing in the wires.", [59, 61, 64]),
    ("Mara", 10.75, 13.25, "Carry us home.", [71, 69, 66]),
]

def key(label):
    return uuid.uuid5(uuid.NAMESPACE_URL, "urn:dub-studio:original:night-relay:" + label).hex

def wav(path, data):
    pcm = (np.clip(data, -1, 1) * 32767).round().astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setparams((1 if pcm.ndim == 1 else pcm.shape[1], 2, RATE, len(pcm), "NONE", ""))
        f.writeframes(pcm.tobytes())

def read_wav(path):
    with wave.open(str(path), "rb") as f:
        assert f.getframerate() == RATE and f.getnchannels() == 1
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(float)/32768

def peaks(data, bins):
    return [round(float(np.max(np.abs(p))) if len(p) else 0., 4) for p in np.array_split(data,bins)]

def note(midi):
    return 440*2**((midi-69)/12)

def rhythm():
    n = int(LENGTH * RATE)
    mix = np.zeros((n, 2), float)
    rng = np.random.default_rng(54)

    def lay(t, mono, pan=0.):
        a = round(t*RATE)
        count = min(len(mono), n-a)
        if count > 0:
            mix[a:a+count] += mono[:count,None] * np.sqrt([(1-pan)/2,(1+pan)/2])

    chords = [(54,57,61,64), (50,54,57,61), (57,61,64,68), (52,56,59,62)]
    for beat in range(28):
        t = beat/2
        chord = chords[(beat//4)%4]
        if beat % 4 == 0:
            x = np.arange(int(RATE*2.1)) / RATE
            env = np.minimum(x/.23, 1)*np.minimum((2.1-x)/.5, 1)
            for i,m in enumerate(chord):
                f = note(m+12)
                lay(t, .014*env*(np.sin(2*np.pi*f*x)+.55*np.sin(2*np.pi*(f+.9)*x)),
                    -.62+i*.39)
        # A short kick with a falling pitch, and a soft bass playing against it.
        x = np.arange(int(.36*RATE))/RATE
        kick = np.sin(2*np.pi*(49*x + 3.4*(1-np.exp(-30*x))))*np.exp(-15*x)
        lay(t, .28*kick*np.minimum(x/.004,1))
        f=note(chord[0]-12+(7 if beat % 4 == 3 else 0))
        lay(t+.04,.14*np.sin(2*np.pi*f*x)*np.exp(-8*x)*np.minimum(x/.014,1))
        if beat % 2:
            x=np.arange(int(.13*RATE))/RATE
            noise=rng.normal(0,1,len(x))
            lay(t,.050*(noise+.4*np.sin(2*np.pi*170*x))*np.exp(-25*x),.10)
        for sub in (0, .25):
            x=np.arange(int(.10*RATE))/RATE
            noise=np.diff(rng.normal(0,1,len(x)+1))
            lay(t+sub,.018*noise*np.exp(-56*x), -.40 if sub else .40)
        x=np.arange(int(.42*RATE))/RATE
        f=note(chord[(beat+1)%4]+12)
        pluck=(np.sin(2*np.pi*f*x)+.3*np.sin(2*np.pi*f*2*x))*np.exp(-10*x)
        pluck*=np.minimum(x/.01,1)
        lay(t+.25,.066*pluck,-.40)
        lay(t+.46,.021*pluck,.60)
    # Tail fades without trimming the last sung line.
    mix[-RATE:] *= np.linspace(1,0,RATE)[:,None]
    return mix

def prepared_voice(tool, source, seconds, notes, *, air):
    raw = read_wav(source)
    voiced = np.flatnonzero(np.abs(raw) > .006)
    if not len(voiced): raise RuntimeError("SAPI returned an empty phrase.")
    raw = raw[max(0, voiced[0]-300):min(len(raw), voiced[-1]+801)]
    wanted = max(.3, seconds-.12)
    # Tempo modification preserves consonants whilst aligning the entry and exit to a beat.
    tempo = len(raw)/(RATE*wanted)
    stages = max(1, math.ceil(abs(math.log2(tempo))))
    tempo_filter = ",".join([f"atempo={tempo**(1/stages):.6f}"] * stages)
    proc = subprocess.run([tool, "-v","error","-f","f32le","-ar",str(RATE),"-ac","1","-i","pipe:0",
                           "-af",tempo_filter, "-f","f32le","pipe:1"],
                          input=raw.astype("<f4").tobytes(),stdout=subprocess.PIPE,check=True)
    voice = np.frombuffer(proc.stdout,dtype="<f4").astype(float)
    n = round(seconds*RATE)
    mono = np.zeros(n)
    samples = min(n-600, len(voice))
    mono[240:240+samples] = voice[:samples]
    # A clocked, pitched resonator gives the voices the sound of the observatory's radio.
    # Each band follows the speaker's energy, retaining the original consonants.
    windowsize = 512
    hop = 128
    win = np.hanning(windowsize)
    grid = np.fft.rfftfreq(windowsize, d=1/RATE)
    edges = [55,150,300,510,800,1150,1600,2200,3100,4400,6200,8200]
    clock=np.arange(n)/RATE
    sounding=np.linspace(0,len(notes),n,endpoint=False).astype(int)
    freqs=np.asarray([note(m) for m in notes])[sounding]
    phase=2*np.pi*np.cumsum(freqs)/RATE
    carrier = sum(np.sin(h*phase)/h**.62 for h in range(1,27))
    radio=np.zeros(n)
    for begin in range(0,n-windowsize,hop):
        sl=slice(begin,begin+windowsize)
        spectrum=np.fft.rfft(mono[sl]*win)
        carrier_spec=np.fft.rfft(carrier[sl]*win)
        for lo,hi in zip(edges[:-1],edges[1:]):
            band=(grid>=lo)&(grid<hi)
            source_energy=np.linalg.norm(spectrum[band])
            synth_energy=np.linalg.norm(carrier_spec[band])
            carrier_spec[band] *= source_energy / max(synth_energy,.18)
        carrier_spec[(grid<edges[0]) | (grid>=edges[-1])] = 0
        radio[sl] += np.fft.irfft(carrier_spec)*win/1.5
    mono = mono*.71 + radio*(.49 if air else .65)
    mono /= max(np.max(np.abs(mono)),.02)
    fixed = mono*.53
    if air:
        delay=round(.092*RATE)
        fixed[delay:] += .055*mono[:-delay]
    return fixed

def visual_frame(t, assets):
    W,H=896,504
    backdrop,stars,fonts=assets
    im=backdrop.copy()
    d=ImageDraw.Draw(im)
    for x,y,r in stars:
        shade = .78+.22*math.cos(x+t*2)
        color=tuple(round(v*shade) for v in (181,201,205))
        d.ellipse((x-r/2,y-r/2,x+r/2,y+r/2),fill=color)
    # A drifting satellite passes over the relay's two dishes.
    satx, saty=136+t*13, 114-t*2
    d.line((satx-8,saty+2,satx-2,saty+1), fill="#a7afaf",width=1)
    d.ellipse((satx,saty,satx+2,saty+2),fill="#ffe5bb")
    sx,sy,rad = 644,143+t*.26,82
    d.ellipse((sx-rad,sy-rad,sx+rad,sy+rad), fill="#f0b274")
    # Fine horizontal atmospheric stripes follow the edge of the rising disk.
    for i in range(14):
        yy=sy-21+i*7.6
        half=math.sqrt(max(0,rad*rad-(yy-sy)**2))
        d.line((sx-half+1,yy,sx+half-1,yy),fill="#dc986c",width=1+(i>7))
    def mountain(base, amp, phases, speed, colour):
        pts=[(0,H)]
        for x in range(-4,W+5,4):
            y=base+sum(a*amp*math.sin((x+speed*t)*f+p) for a,f,p in phases)
            pts.append((x,round(y)))
        pts += [(W,H)]
        d.polygon(pts,fill=colour)
        return pts[1:-1]
    far=mountain(304,28,[(.74,.007,0),(.55,.019,.7),(.2,.052,1)],.36,"#926272")
    d.line(far,fill="#c69588",width=2)
    mid=mountain(338,30,[(.7,.009,3),(.42,.022,.8),(.1,.069,2)],.7,"#765267")
    mountain(361,18,[(.7,.014,.5),(.4,.024,.9),(.28,.041,1)],1.25,"#4d425b")
    # Wind farm / settlement lights – shaped by the distant canyon.
    for j in range(52):
        x=(j*71)%W
        y=380+int(10*math.sin(.014*x)+6*math.sin(.024*x))
        d.line((x,y,x+2+(j%3),y),fill="#cda88e",width=1)
    mountain(415,12,[(1,.011,2),(.32,.032,1),(.3,.059,.7)],2,"#293544")
    def station(cx,base,size,phase):
        # Parabola profiled in local coordinates, rotated to face the crossing satellite.
        theta=(-21+math.sin(t*.25+phase)*1.85)*math.pi/180
        def point(u,v):
            return (cx+size*(math.cos(theta)*u-math.sin(theta)*v),
                    base-115*size+size*(math.sin(theta)*u+math.cos(theta)*v))
        dark="#192735"
        light="#c2a098"
        # Mast and bracing.
        for width in (1,.52):
            d.line((cx-31*size*width,base,cx,base-99*size,cx+31*size*width,base), fill=dark,width=max(2,round(size*5)))
        d.line((cx-16*size,base-43*size,cx+19*size,base-22*size),fill=dark,width=max(1,round(size*3)))
        d.line((cx+16*size,base-43*size,cx-19*size,base-22*size),fill=dark,width=max(1,round(size*3)))
        # The bowl, light rim, and the suspended receiver crossing it.
        rim=[point(u,-13-.04*(u/5)**2) for u in range(-97,98,2)]
        bottom=[point(u,16-.0035*u*u) for u in range(97,-98,-2)]
        d.polygon(rim+bottom,fill=dark)
        d.line(rim,fill=light,width=max(1,round(size*3)))
        for pos in (-.66,-.28,.16,.56):
            u=int(pos*97)
            d.line([point(u,-13-.0016*u*u),point(u*.66,10-.0035*(u*.66)**2)], fill="#675d69",width=max(1,round(size*1.5)))
        d.line([point(-87,-26),point(5,-77),point(84,-23)],fill=dark,width=max(1,round(3.5*size)))
        d.line([point(-3,-77),point(13,-77)],fill="#efd3a6",width=max(2,round(5*size)))
        d.rectangle((cx-42*size,base-4*size,cx+42*size,base+3*size),fill=dark)
    station(771-t*.35,418,.52,3)
    station(549-t*.45,440,1.05,0)
    mountain(468,13,[(.92,.0087,2),(.57,.029,0),(.2,.066,2)],2.4,"#142531")
    # The picture's own typography uses a condensed, two-line sleeve design.
    # It lives in the source art; there are no app controls embedded in this clip.
    text_alpha=max(0,min(1,4-t))
    if text_alpha:
        lettering=Image.new("RGBA",(W,H))
        draw=ImageDraw.Draw(lettering)
        cream=(246,225,192,round(255*text_alpha))
        draw.text((56,115),"Night",font=fonts[0],fill=cream,stroke_width=0)
        draw.text((56,178),"Relay",font=fonts[0],fill=cream,stroke_width=0)
        draw.line((60,278,106,278), fill=cream,width=2)
        draw.text((59,293),"MARA  /  KIT",font=fonts[1],fill=cream)
        im=Image.alpha_composite(im.convert("RGBA"),lettering).convert("RGB")
    return im

def create_video(tool, wav_mix, target):
    W,H=896,504
    # Gradient pigment with fixed grain, rather than noisy frames that inflate the video.
    rng=np.random.default_rng(53)
    stops=np.array([[24,37,55],[64,53,76],[170,102,108],[230,154,113],[219,150,120]])
    ys=np.array([0,.4,.65,.82,1.])*H
    field=np.stack([np.interp(np.arange(H),ys,stops[:,i]) for i in range(3)],axis=1)
    field=np.clip(field[:,None,:]+rng.normal(0,1.9,(H,W,1)),0,255).astype("uint8")
    asset = (Image.fromarray(field),[(int(rng.integers(0,W)),int(rng.integers(0,230)),int(rng.choice([1,1,2]))) for _ in range(82)],
             [ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf",77),
              ImageFont.truetype("C:/Windows/Fonts/consolab.ttf",13)])
    args=[tool,"-y","-v","error","-f","rawvideo","-pixel_format","rgb24","-video_size",f"{W}x{H}",
          "-framerate",str(FPS),"-i","pipe:0","-i", str(wav_mix), "-c:v","libx264","-preset","fast",
          "-crf","23","-pix_fmt","yuv420p","-c:a","aac","-b:a","128k","-movflags","+faststart",str(target)]
    with subprocess.Popen(args,stdin=subprocess.PIPE) as process:
        for f in range(round(FPS*LENGTH)):
            process.stdin.write(visual_frame(f/FPS,asset).tobytes())
        process.stdin.close()
        if process.wait(): raise RuntimeError("FFmpeg could not build the example film.")

def main(ffmpeg):
    tool = shutil.which(ffmpeg) or ffmpeg
    backing = rhythm()
    guides = np.zeros((int(LENGTH*RATE),2))
    roles = [dict(id=key(c),name=c,gain=1.,mute=False,solo=False) for c in ("Mara","Kit")]
    cues=[]
    with tempfile.TemporaryDirectory(prefix="night-relay-") as tmp:
        temp=Path(tmp)
        subprocess.run(["powershell.exe","-NoProfile","-File",str(HERE/"make-voices.ps1"),str(temp)],check=True)
        for i,(c,start,end,words,melody) in enumerate(LINES):
            duration=end-start
            guide=prepared_voice(tool,temp/f"{i}-guide.wav",duration,melody,air=True)
            guide*=.79
            # The source vocals lean left and right. Both takes can be centered or rebalanced during a dub.
            guides[round(start*RATE):round(end*RATE)]+=guide[:,None]*(np.array([1,.55]) if c=="Mara" else np.array([.55,1]))
            rec=prepared_voice(tool,temp/f"{i}-take.wav",duration,melody,air=False)
            name="take-"+key(f"{i}-take")+".wav"
            wav(HERE/name, rec)
            takes=[dict(file=name,label="Radio take",offset=0,peaks=peaks(rec,64))]
            if i==0:
                other="take-"+key("alternate")+".wav"
                wav(HERE/other,guide)
                takes.append(dict(file=other,label="Soft take",offset=0,peaks=peaks(guide,64)))
            cues.append(dict(id=key("cue"+str(i)),start=start,end=end,text=words,role=key(c),review=False,takes=takes,active=name))
        wav(HERE/"guide.wav",guides)
        wav(HERE/"backing.wav",backing)
        wav(temp/"source.wav",guides+backing)
        create_video(tool,temp/"source.wav",HERE/"clip.mp4")
    project=dict(id=key("project"),title="Night Relay",ageRating="all",duration=LENGTH,roles=roles,cues=cues,
                 peaks=dict(guide=peaks(guides,360),backing=peaks(backing,360)),guide=0,backing=1,
                 notes=["Original demo. Loop 2.75–4.40 s to hear Mara and Kit overlap."],separated=True)
    (HERE/"project.json").write_text(json.dumps(project,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"Built {project['title']} ({LENGTH:g} seconds; {len(cues)} cues).")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg",help="FFmpeg executable (needs libx264).")
    main(parser.parse_args().ffmpeg)
