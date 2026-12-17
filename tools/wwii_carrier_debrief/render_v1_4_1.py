"""WWII classic debrief. Run with flight.json output.png [pilot] [land_time]."""
from __future__ import annotations
import argparse, json, math, sys, os
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent / 'wwii_classic_15'
sys.path.insert(0,str(ROOT))
import analysis_v0_1 as analysis
sys.path.pop(0)
GOLD,WHITE,CYAN,MINT,BG,GRID='#ffbf36','#fff8e8','#58f7f6','#5df9c3','#001622','#0b3949'
S=2
def scale(pair):
    return tuple(round(i*S) for i in pair)

@lru_cache(None)
def font(size,face):
    folder=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    for name in (face,'arialbd' if face.endswith('b') else 'arial','segoeui'):
        try: return ImageFont.truetype(str(folder/(name+'.ttf')),size*S)
        except OSError: pass
    return ImageFont.truetype('DejaVuSans.ttf',size*S)

def deck_point(fore_m, lateral_ft):
    pixels_per_m = 405 / (analysis.BOW_M - analysis.STERN_M)
    return (1235 + (fore_m - analysis.STERN_M)*pixels_per_m,
            681 + lateral_ft/analysis.FT*pixels_per_m)

def nice(span):
    base=10**math.floor(math.log10(max(.00001,span)))
    return next(k*base for k in (1,2,2.5,5,10) if k*base>=span)

def ticks(lo,hi,count):
    step=nice((hi-lo)/count)
    return [j*step for j in range(math.ceil(lo/step),math.floor(hi/step)+1)]

def render(data,destination,pilot_override=None,land_time=None,touch_time=None,photo=None):
    pts=analysis.measured_points(data)
    t=[p['time_s'] for p in pts]
    def event(name,override):
        if override is not None: return override
        raw=data.get('event_times_s')
        v=analysis.finite_number(raw.get(name)) if isinstance(raw,dict) else None
        return v if v is not None and t[0]<=v<=t[-1] else None
    touch=event('RUNWAY_TOUCH',touch_time)
    land=event('LAND',land_time)
    report=analysis.assess(data,touch,land)
    contact=report['contact_at_touch']
    rms={w['window_s']:w['lineup']['rms_offset_ft'] for w in report.get('pre_contact_windows',[])
         if w['lineup'] and w['samples']>=2 and touch-t[0]>=w['window_s']}
    with Image.open(ROOT/'frame.png') as frame:
        base=frame.convert('RGB')
    if photo:
        with Image.open(photo) as pic:
            crop=ImageOps.fit(pic.convert('RGB'),(525,245))
        mask=Image.new('L',crop.size)
        ImageDraw.Draw(mask).polygon([(0,0),(467,0),(480,7),(522,92),(524,110),(519,131),(471,228),(461,240),(446,242),(0,244)],fill=255)
        base.paste(crop,(10,11),mask)
    layer=Image.new('RGBA',scale(base.size))
    d=ImageDraw.Draw(layer)
    def text(x,y,val,size=18,color=WHITE,align='m',limit=300,face='calibrib'):
        val=' '.join(str(val).split())[:250]
        while size>12 and d.textlength(val,font=font(size,face))>limit*S: size-=1
        f=font(size,face)
        if d.textlength(val,font=f)>limit*S:
            while val and d.textlength(val+'…',font=f)>limit*S: val=val[:-1]
            val+='…'
        d.text(scale((x,y)),val,font=f,fill=color,anchor=align+'m')
    def line(p,q,color=GRID,width=1):
        d.line([scale(p),scale(q)],fill=color,width=round(width*S))
    def dot(x,y,r=7):
        d.ellipse(scale((x-r,y-r,x+r,y+r)),fill=GOLD,outline='#000911',width=2*S)
    def dash(x,a,b):
        for i in range(int(a),int(b),15): line((x,i),(x,min(b,i+9)),GOLD,2)
    def tag(x,y,w,title,val):
        d.rounded_rectangle(scale((x-w/2,y-24,x+w/2,y+24)),radius=6*S,fill=BG,outline=GOLD,width=S)
        text(x,y-10,title,18,GOLD,limit=w-8,face='arialnb')
        text(x,y+10,val,20,GOLD,limit=w-8)
    pilot=pilot_override or data.get('pilot') or 'Unknown pilot'
    plane=str(data.get('aircraft_type') or 'Unknown').upper()
    if plane=='F4U-1D': plane+=' CORSAIR'
    ship=str(data.get('carrier_name') or 'Unknown').strip().upper()
    wasp=ship in ('WASP','USS WASP','WASP (CV-18)','USS WASP (CV-18)','CV-18')
    if wasp: ship='WASP (CV-18)'
    result={'land_event_unverified':'DCS LAND','deck_touch_unverified':'DECK TOUCH',
            'deck_stopped_unverified':'DECK STOP'}.get(data.get('result'),'UNCLASSIFIED')
    text(1030,117,f'{plane}     •     {ship}     •     MEASURED DCS FLIGHT PATH',21,limit=835,face='arialn')
    for y,v,size in [(348,pilot,23),(410,plane,34),(475,ship,34),(545,result,46)]:
        text(36,y,v,size,('#82f52a' if result=='DCS LAND' else GOLD) if y==545 else WHITE,'l',286)
    text(934,551,'GROOVE HEIGHT (DECK REF.)',21,'#08141d',limit=278,face='arialnb')
    off=contact['lateral_ft'] if contact else None
    fore=contact['fore_m'] if contact else None
    pos=f'{fore:+.1f} m' if contact else '—'
    side=' (R)' if off and off>0 else ' (L)' if off else ''
    values=[f'{off:+.2f} ft{side}' if contact else '—',pos]+[f'{rms[n]:.2f} ft' if n in rms else '—' for n in (15,5,3)]
    for i,v in enumerate(values):
        text(1638,213+26.5*i,v,20,MINT if i==4 and 3 in rms else WHITE,'r',96)
    for y in (225,252,279,305,332,434,461,488):
        line((1540 if y<400 else 1530,y),(1644,y),'#25414d')
    def seconds(v): return f'{v:.3f} s' if v is not None else '—'
    for i,v in enumerate((seconds(touch),seconds(land),f'{t[-1]-t[0]:.1f} s',len(t))):
        text(1640,422+26.6*i,v,20,WHITE,'r',109)
    start=max(t[0],t[-1]-35)
    final=[analysis.at_time(pts,start)]+[p for p in pts if p['time_s']>start]
    lat='lateral_ft'
    height='height_above_provisional_reference_ft'
    def axes(box,xrange,yrange,nx,ny,fs):
        left,top,right,bottom=box
        a,b=xrange
        lo,hi=yrange
        X=lambda v:left+(right-left)*(v-a)/(b-a)
        Y=lambda v:bottom-(bottom-top)*(v-lo)/(hi-lo)
        for v in ticks(a,b,nx):
            x=X(v)
            line((x,top),(x,bottom))
            text(x,(501 if left==477 else bottom+fs*.96),f'{v:g}',fs,limit=min(64,(right-left)/nx-1),face='calibri')
        for v in ticks(lo,hi,ny):
            y=Y(v)
            line((left,y),(right,y))
            text(left-9,y,f'{v:g}',fs,WHITE,'r',left-(405 if left==477 else 809 if left==856 else 387),'calibri')
        line((left,top),(left,bottom),'#c4c9c9')
        line((left,bottom),(right,bottom),'#c4c9c9')
        return X,Y
    def path(seq,color,width):
        d.line([scale(z) for z in seq],fill=color,width=S*width,joint='curve')
    peak=max(100,max(abs(p[lat]) for p in final)*1.08)
    peak=math.ceil(peak/50)*50
    heights=[p[height] for p in final]
    for mode,box in [('main',(477,282,1315,402)),('height',(856,577,1192,642)),('lineup',(856,748,1192,811))]:
        main=mode=='main'
        key=height if mode=='height' else lat
        bounds=(min(0,min(heights)-3),max(25,max(heights)*1.08)) if key==height else (-peak,peak)
        left,top,right,bottom=box
        X,Y=axes(box,(start,t[-1]),bounds,8 if main else 7,4 if main else 3,19 if main else 16)
        if main:
            for x in range(left,right,16): line((x,Y(0)),(min(right,x+10),Y(0)),GOLD,1.5)
        path([(X(p['time_s']),Y(p[key])) for p in final],WHITE if mode=='lineup' else CYAN,6 if main else 4)
        if not main:
            if touch is not None and start<=touch:
                dash(X(touch),top,bottom)
                dot(X(touch),Y(analysis.at_time(pts,touch)[key]),4)
            continue
        for n,cx in [(15,788),(5,1010),(3,1210)]:
            if n in rms and start<=touch-n:
                p=analysis.at_time(pts,touch-n)
                line((cx,269),(X(touch-n),Y(p[key])),GOLD,1.5)
                tag(cx,245,137,f'FINAL {n} s',f'RMS {rms[n]:.2f} ft')
        if touch is None:
            text(900,245,'RUNWAY_TOUCH time unavailable  •  Pre-touch RMS unavailable',19,GOLD,limit=720)
        group=[(e,label) for e,label in [(touch,'RUNWAY_TOUCH'),(land,'LAND')] if e is not None and start<=e]
        for i,(e,label) in enumerate(sorted(group)):
            x=X(e)
            y=Y(analysis.at_time(pts,e)[key])
            cx=max(561,min(1230,x))
            if len(group)==2:
                mid=max(651,min(1146,(X(touch)+X(land))/2))
                cx=mid+(-84 if i==0 else 84)
            dash(x,top,bottom)
            line((cx,437),(x,bottom),GOLD,1.5)
            dot(x,y,8)
            tag(cx,461,152 if label=='RUNWAY_TOUCH' else 125,label,seconds(e))
    text(1024,733,'PRE-TOUCH RMS   '+'  |  '.join(f'{n} s {rms[n]:.2f} ft' if n in rms else f'{n} s —' for n in (15,5,3)),15,GOLD,limit=344,face='arialnb')
    def xy(p): return p['fore_m'],p[lat]/analysis.FT
    track=[xy(p) for p in pts]
    def limits(vs):
        a,b=min(0,min(vs)),max(0,max(vs))
        pad=max(5,(b-a)*.07)
        return a-pad,b+pad
    X,Y=axes((448,583,733,756),limits([v[0] for v in track]),limits([v[1] for v in track]),4,5,16)
    def mapped(p):
        u,v=xy(p)
        return X(u),Y(v)
    path(list(map(mapped,pts)),WHITE,4)
    path(list(map(mapped,final)),MINT,7)
    for f in (.16,.35,.55,.72):
        j=int((len(pts)-1)*f)
        x,y=mapped(pts[j])
        u,v=mapped(pts[j+1])
        angle=math.atan2(v-y,u-x)
        d.polygon([scale((x+8*math.cos(angle+k),y+8*math.sin(angle+k))) for k in (0,2.45,-2.45)],fill=GOLD)
    if contact:
        x,y=mapped(contact)
        for color,w in [('#000000',9),('#ff9f12',5)]:
            for s in (-1,1): line((x-6,y-6*s),(x+6,y+6*s),color,w)
    for x,y,c,label in [(437,790,WHITE,'Recorded flight path'),(594,790,MINT,'Final 35 seconds')]:
        line((x,y),(x+22,y),c,5)
        text(x+29,y,label,16,WHITE,'l',125,'arialn')
    text(580,813,'×  Touchdown / DCS event' if contact else 'No timed touchdown',16,GOLD)
    if wasp:
        # A plan view facing right. DCS forward is +x, starboard is +screen y.
        # Maintain a common scale on both axes, using the existing model envelope.
        d.rectangle(scale((1225,570,1654,841)),fill=BG)
        def poly(points,fill,edge=None):
            d.polygon([scale(p) for p in points],fill=fill,outline=edge,width=S)
        def panel(box,fill,edge,r=2):
            d.rounded_rectangle(scale(box),radius=S*r,fill=fill,outline=edge,width=S)
        trim='#d2d6cc'
        steel='#808f95'
        deep='#2f424f'
        # Hull outline, the port deck-edge lift and the straight axial deck.
        poly([(1235,669),(1241,660),(1290,655),(1510,655),(1575,660),
              (1610,667),(1633,676),(1640,681),(1633,686),(1610,695),
              (1575,702),(1510,707),(1290,707),(1241,702),(1235,693)],deep,trim)
        for a,b in ((1282,1320),(1354,1372),(1533,1560),(1571,1586)):
            for y0 in (651,702):
                panel((a,y0,b,y0+9),steel,trim)
        poly([(1376,660),(1376,641),(1380,637),(1450,637),(1454,641),
              (1454,660)],'#526571',trim)
        panel((1382,641,1448,656),'#485d68',steel)
        for i in range(1388,1449,9):
            line((i,641),(i,655),steel,.5)
        poly([(1249,663),(1257,655),(1545,655),(1604,658),(1617,664),
              (1617,698),(1604,704),(1545,707),(1257,707),(1249,699)],'#495d69',WHITE)
        for x0 in range(1259,1610,5):
            line((x0,660),(x0,702),'#526671',.5)
        for y0 in (661,701):
            line((1253,y0),(1608,y0),trim,1)
        for x0 in [1305,1518]:
            panel((x0,666,x0+35,696),'#435762','#9aa7a9',1)
            line((x0+2,668),(x0+33,668),'#293d46',1)
        for x0 in range(1250,1614,15):
            line((x0,681),(min(x0+10,1615),681),'#f9d58e',1.5)
        # Deck numbers read from the stern looking forward.
        for left,ink in ((1262,WHITE),(1576,'#223540')):
            num=Image.new('RGBA',scale((44,29)))
            ImageDraw.Draw(num).text(scale((22,14)),'18',anchor='mm',font=font(27,'arialbd'),fill=ink)
            layer.alpha_composite(num.transpose(Image.Transpose.ROTATE_270),dest=scale((left,659)))
        # Island is on starboard, below the flight deck in this orientation.
        poly([(1438,706),(1448,702),(1514,702),(1524,707),(1519,719),
              (1503,723),(1447,723),(1438,719)],deep,trim)
        panel((1447,704,1515,719),steel,trim,3)
        panel((1451,707,1476,716),deep,trim,3)
        panel((1482,705,1507,718),'#a2adb0',WHITE,3)
        panel((1486,708,1503,715),'#435669',trim,2)
        for i in (1455,1462,1469):
            line((i,709),(i,714),steel)
        line((1494,701),(1494,724),trim,1)
        line((1487,711),(1501,711),WHITE,1)
        d.ellipse(scale((1491,708,1497,714)),fill=WHITE)
        text(1250,742,'STERN',17,WHITE,'l',75,'arialnb')
        text(1619,742,'BOW',17,WHITE,'r',65,'arialnb')
        line((1310,742),(1561,742),GOLD,1.5)
        poly([(1568,742),(1557,737),(1557,747)],GOLD)
        text(1439,776,'ISLAND ON STARBOARD',16,trim,limit=330,face='arialnb')
        if contact and contact['within_carrier_model_bounding_rectangle']:
            x,y=deck_point(fore,off)
            cx=max(1316,min(1560,x+28))
            line((cx,625),(x,y),GOLD,2)
            dot(x,y,9)
            tag(cx,601,137,'TOUCHDOWN',pos)
        else:
            text(1439,602,'Outside model bounds' if contact else 'No timed touchdown',19,GOLD)
        text(1439,815,'Schematic  •  Position relative to ship model origin',17,limit=405,face='arialn')

    else:
        d.rectangle(scale((1226,538,1653,843)),fill=BG)
        text(1438,564,ship,23,GOLD,limit=397)
        text(1438,658,'Deck diagram unavailable for this carrier',20,limit=395)
        text(1438,709,'TOUCHDOWN   '+pos,22,GOLD)
    text(30,882,f'SOURCE:  DCS WORLD   •   MEASURED TELEMETRY  ({len(t)} SAMPLES)',20,GOLD,'l',1170,'arialnb')
    text(1643,882,'FLIGHT ANALYSIS   /   RENDERER v1.5',20,GOLD,'r',420,'arialnb')
    text(30,905,'Lineup and height use the ship model and a provisional deck reference. A dash indicates unavailable data. DCS LAND does not confirm arrestment, wire or LSO grade.',16,WHITE,'l',1600,'arialn')
    overlay=layer.resize(base.size,Image.Resampling.LANCZOS)
    base.paste(overlay,(0,0),overlay)
    out=Path(destination)
    out.parent.mkdir(parents=True,exist_ok=True)
    base.save(out,format='PNG')
    print('Created',out,len(t),'samples',touch,land,off,fore,rms)

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument('json_file',type=Path)
    p.add_argument('output_png',type=Path)
    p.add_argument('pilot',nargs='?',default=None)
    p.add_argument('land_time',nargs='?',type=float,default=None,
                   help='Original v0.9 positional LAND-time compatibility')
    p.add_argument('--touch-time',type=float,default=None)
    p.add_argument('--land-time',dest='land_override',type=float,default=None)
    p.add_argument('--photo',type=Path,default=None,help='Optional genuine archival photograph (not supplied)')
    a=p.parse_args()
    with a.json_file.open(encoding='utf-8-sig') as fp:data=json.load(fp)
    render(data,a.output_png,a.pilot,a.land_override if a.land_override is not None else a.land_time,a.touch_time,a.photo)


if __name__=='__main__':main()





