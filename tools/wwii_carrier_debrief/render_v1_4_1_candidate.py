#!/usr/bin/env python3
"""vCTF58 WWII Carrier Recovery debrief — precision approach preview v1.4.1 (embedded event times).

USAGE
  python render_v1_3.py recovery.json output.png [pilot] [LAND_time_s]
  python render_v1_3.py recovery.json output.png --touch-time 182.757 --land-time 184.744
  python render_v1_3.py recovery.json output.png --photo genuine_period_photo.jpg

Flight track, height and lineup are plotted ONLY from recorder JSON.
Ship artwork is schematic; bounding rectangle reflects DCS MODEL extents.
Deck-height reference is provisional (aircraft model origin, not landing gear).
Optional v0.4 KIN samples support groundspeed and descent-rate panels.
Descriptive metrics are computed by the validated analysis_v0_1_candidate.py.
Contact position is interpolated at an explicitly supplied RUNWAY_TOUCH time.
No wire, verified arrestment, LSO grade, IAS or AoA is inferred.
Dependencies: matplotlib + numpy, as used by render_v0_9.py.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import math
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Polygon, Circle, FancyBboxPatch, FancyArrowPatch, Ellipse
from matplotlib.lines import Line2D
from matplotlib import patheffects as pe
from matplotlib.colors import to_rgba

# DCS whole-model bounds, *not* a physical flight-deck survey.
STERN, BOW = -130.569,154.314
PORT, STBD = -26.233,24.268
DECK_M = 19.251                 # provisional reference
FT = 3.280839895
NAVY='#071622'; NAVY2='#0b2334'; PANEL='#0d2839'; PANEL2='#12344a'
GOLD='#e6bd73'; GOLD2='#eaa42f'; WHITE='#edf4ee'; FAINT='#8eafb8'
CYAN='#86ded5'; TRACK='#f5efe0'; ORANGE='#ff9c61'; LINE='#44687a'
SEA='#0b2637'; GREEN='#6fe2a9'; RED='#ff8c78'


def analyze_recovery(data, touch_time=None, land_time=None):
    """Load the separately tested v0.1 descriptive analysis, unchanged.

    This is a preview-only dependency. Do not infer touchdown coordinates
    from a DCS LAND result flag if no RUNWAY_TOUCH timestamp was supplied.
    """
    base = Path(__file__).resolve().parent
    for filename in ('analysis_v0_1_candidate.py', 'analysis_v0_1.py'):
        source = base / filename
        if source.is_file():
            spec = importlib.util.spec_from_file_location('wwii_analysis_v01', source)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module.assess(data, touch_time, land_time)
    raise FileNotFoundError('The validated analysis_v0_1_candidate.py is required alongside render_v1_4_candidate.py')


def interpolated_ship_xy(tm, fore, lat, event_t):
    """Ship-relative position at a supplied DCS event, not nearest sample."""
    if event_t is None or not np.isfinite(event_t):
        return None
    if event_t < tm[0] or event_t > tm[-1]:
        return None
    return float(np.interp(event_t, tm, fore)), float(np.interp(event_t, tm, lat))


def telemetry(data):
    s=data['samples']
    if len(s)<3: raise ValueError('Need at least 3 telemetry samples')
    tm=[]; fw=[]; lr=[]; hm=[]
    for q in s:
        a,c=q['aircraft'],q['carrier']
        dx=a['x']-c['x']; dz=a['z']-c['z']
        fx,fz=c['forward']; rx,rz=c['right']
        tm.append(float(q['time']))
        fw.append(dx*fx+dz*fz)
        lr.append(dx*rx+dz*rz)
        hm.append(float(a['alt_m']))
    tm=np.asarray(tm,dtype=float)
    return tm-tm[0],np.asarray(fw),np.asarray(lr),(np.asarray(hm)-DECK_M)*FT



def velocity_series(data):
    """Read only REAL v0.4 KIN-derived values; legacy samples remain NaN.

    Values originate in world-frame DCS getVelocity(). Relative horizontal
    speed is the magnitude of (aircraft - carrier) horizontal velocity, not
    a ship-axis closing speed, cockpit IAS, or hook/arrestment measurement.
    """
    keys=('aircraft_groundspeed_kt','carrier_groundspeed_kt',
          'carrier_relative_speed_kt','aircraft_descent_rate_fpm')
    arr={key:np.full(len(data['samples']),np.nan,dtype=float) for key in keys}
    for i,sample in enumerate(data['samples']):
        kin=sample.get('kinematics')
        if not isinstance(kin,dict):
            continue
        for key in keys:
            value=kin.get(key)
            if value is None or isinstance(value,bool):
                continue
            try:
                val=float(value)
            except (TypeError,ValueError,OverflowError):
                continue
            if math.isfinite(val) and val >= 0:
                arr[key][i]=val
    return arr


def latest_finite(arr):
    valid=np.flatnonzero(np.isfinite(arr))
    return float(arr[valid[-1]]) if len(valid) else None


def no_kinetic_data(fig,x,y,w,h,what):
    """Truthful unavailable-data card, without fabricating velocity."""
    ax=fig.add_axes([x+.018,y+.025,w-.035,h-.070],zorder=10)
    ax.set_facecolor(PANEL)
    ax.set_xlim(0,1);ax.set_ylim(0,1);ax.axis('off')
    for t in np.arange(-1,2,.12):
        ax.plot([t,t+.5],[0,1],color=to_rgba(LINE,.20),lw=.6)
    ax.text(.50,.60,'NOT RECORDED',color=GOLD,ha='center',va='center',fontsize=14.5,fontweight='bold')
    ax.text(.50,.25,what+'  /  REQUIRES v0.4 KIN',color=FAINT,ha='center',va='center',fontsize=8)


def kinetic_panel(fig,x,y,w,h,title,tag,tt,series1,series2=None,desc=False,event_t=None):
    box(fig,x,y,w,h,title=title,tag=tag)
    if np.count_nonzero(np.isfinite(series1))<3:
        no_kinetic_data(fig,x,y,w,h,'DESCENT RATE' if desc else 'WORLD GROUNDSPEED')
        return
    ax=fig.add_axes([x+.053,y+.029,w-.073,h-.068],zorder=10)
    graph_style(ax,ytxt='FT/MIN' if desc else 'KNOTS')
    # Do not connect missing KIN samples by interpolation: NaN breaks the line.
    ax.plot(tt,series1,color=ORANGE if desc else CYAN,lw=2.35,
            label='Descent rate' if desc else 'Aircraft groundspeed')
    if series2 is not None and np.count_nonzero(np.isfinite(series2))>=3:
        ax.plot(tt,series2,color=GOLD,lw=1.7,ls=(0,(4,3)),
                label='Relative horizontal speed')
    ax.set_xlim(float(tt[0]),float(tt[-1]) if tt[-1]>tt[0] else float(tt[0])+1)
    if desc:ax.axhline(0,color=to_rgba(GOLD,.7),lw=.8)
    if event_t is not None and float(tt[0])<=event_t<=float(tt[-1]):
        ax.axvline(event_t,color=ORANGE,lw=1.0,ls=(0,(3,4)),alpha=.8)
    ax.tick_params(labelsize=7.0)
    if series2 is not None:
        ax.legend(loc='upper right',frameon=False,fontsize=6.6,labelcolor=WHITE)

def stext(fig,x,y,label,size=10,color=WHITE,bold=False,ha='left',va='center',z=15,alpha=1):
    return fig.text(x,y,str(label),fontsize=size,color=color,fontweight='bold' if bold else 'normal',
                    ha=ha,va=va,transform=fig.transFigure,zorder=z,alpha=alpha)


def line(fig,x1,y1,x2,y2,color=LINE,width=1,alpha=1,z=4):
    fig.add_artist(Line2D((x1,x2),(y1,y2),transform=fig.transFigure,color=color,lw=width,alpha=alpha,zorder=z))


def box(fig,x,y,w,h,title=None,tag=None,fill=PANEL,accent=True):
    fig.add_artist(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0.0015,rounding_size=0.007',
            transform=fig.transFigure,facecolor=fill,edgecolor=GOLD if accent else LINE,lw=1.08,zorder=4))
    if title:
        fig.add_artist(Rectangle((x+.007,y+h-.035),min(w-.014,.090),.004,transform=fig.transFigure,color=GOLD2,zorder=7))
        stext(fig,x+.012,y+h-.019,title,size=11.0,color=GOLD,bold=True)
    if tag:
        stext(fig,x+w-.012,y+h-.019,tag,size=7.7,color=FAINT,ha='right')


def graph_style(ax,xtxt=None,ytxt=None):
    ax.set_facecolor(PANEL)
    ax.grid(True,color=LINE,lw=.55,alpha=.34)
    ax.set_axisbelow(True)
    ax.tick_params(axis='both',which='both',labelsize=8.5,colors=FAINT,length=0,pad=6)
    for spine in ax.spines.values(): spine.set_visible(False)
    if xtxt: ax.set_xlabel(xtxt,color=FAINT,fontsize=8.5,labelpad=8)
    if ytxt: ax.set_ylabel(ytxt,color=FAINT,fontsize=8.5,labelpad=8)


def crest(fig,cx=.100,cy=.927):
    # Stylized unit crest; deliberately not an official USN qualification badge.
    fig.add_artist(Circle((cx,cy),.030,transform=fig.transFigure,facecolor=NAVY2,edgecolor=GOLD,lw=1.6,zorder=10))
    fig.add_artist(Circle((cx,cy),.023,transform=fig.transFigure,fill=False,edgecolor=to_rgba(GOLD,.5),lw=.75,zorder=10))
    pts=[]
    for j in range(10):
        ang=math.pi/2+j*math.pi/5
        r=.019 if j%2==0 else .008
        pts.append((cx+r*math.cos(ang),cy+r*math.sin(ang)))
    fig.add_artist(Polygon(pts,closed=True,transform=fig.transFigure,facecolor=GOLD,edgecolor=GOLD,zorder=11))
    for side in (-1,1):
        wing=np.asarray([(0,.012),(.015,.013),(.036,.011),(.059,.007),(.054,0),(.022,-.004)])
        wing[:,0]=cx+side*(.033+wing[:,0]);wing[:,1]+=cy
        fig.add_artist(Polygon(wing,transform=fig.transFigure,facecolor=to_rgba(GOLD,.9),edgecolor=GOLD,lw=.5,zorder=10))
        for dy in (-.001,.005):
            line(fig,cx+side*.044,cy+dy,cx+side*.087,cy+dy-.006,GOLD,.7,.55,z=11)


def faux_aircraft(ax):
    # Small vector planform silhouette; *not* claimed to be archival photography.
    ax.set_xlim(0,1); ax.set_ylim(0,1);ax.set_aspect('equal');ax.axis('off')
    y=.5
    # wing shape, Corsair-inspired gullwing planform (diagrammatic only)
    hull=np.asarray([
      [.12,.51],[.28,.52],[.35,.58],[.44,.61],[.46,.83],[.55,.92],[.59,.9],
      [.55,.59],[.72,.57],[.83,.54],[.92,.51],[.92,.49],[.83,.46],[.72,.43],
      [.55,.41],[.59,.10],[.55,.08],[.46,.17],[.44,.39],[.35,.42],[.28,.48],[.12,.49]
    ])
    ax.add_patch(Polygon(hull,facecolor=to_rgba('#c9d7d2',.85),edgecolor=GOLD,lw=1.1))
    ax.add_patch(Ellipse((.27,y),.13,.085,facecolor=NAVY2,edgecolor=WHITE,lw=.7))
    ax.plot([.065,.12],[y,y],color=WHITE,lw=3.5)
    ax.plot([.065,.065],[.39,.61],color=WHITE,lw=2.3)
    ax.add_patch(Circle((.67,.5),.017,color=GOLD))
    ax.text(.5,.03,'F4U  •  SCHEMATIC PLANFORM',color=FAINT,fontsize=9,ha='center')


def flight_deck(ax):
    # Carried at original scale in the hero plot (x = lateral, y = ahead).
    ax.add_patch(Rectangle((PORT,STERN),STBD-PORT,BOW-STERN,
             ec=to_rgba(GOLD,.7),fc=to_rgba(GOLD,.03),lw=1,ls=(0,(4,3)),zorder=7))
    poly=np.array([[-17,-129],[-23,-110],[-23,100],[-18,128],[-9,150],
                   [10,153],[21,126],[21,-107],[14,-130]])
    ax.add_patch(Polygon(poly,closed=True,facecolor='#355465',edgecolor='#c9d6d0',lw=1.5,zorder=8))
    ax.add_patch(Polygon(poly*.94,closed=True,fill=False,edgecolor=to_rgba(GOLD,.55),lw=.8,zorder=8))
    for y in np.arange(-105,135,12):
        ax.plot([-16,17],[y,y],color=to_rgba(WHITE,.12),lw=.65,zorder=9)
    ax.plot([0,0],[-115,140],ls=(0,(2,4)),lw=1.15,color=to_rgba(GOLD,.8),zorder=10)
    ax.add_patch(Rectangle((15,22),6,48,fc='#b8c8c0',ec=GOLD,lw=.7,zorder=12))
    for y in (14,-65):
        ax.add_patch(Rectangle((-12,y),24,13,facecolor=to_rgba(NAVY2,.35),edgecolor=to_rgba(WHITE,.6),lw=.6,zorder=11))
    ax.text(38,147,'MODEL BOW',color=GOLD,fontsize=8,weight='bold')
    ax.text(38,-130,'MODEL STERN',color=GOLD,fontsize=8,weight='bold')
    ax.annotate('SHIP HEADING',xy=(0,174),xytext=(0,248),
          color=GOLD,fontsize=8,ha='center',weight='bold',
          arrowprops={'arrowstyle':'-|>','color':GOLD,'lw':1.3})




def flight_deck_horizontal(ax):
    """Draw model-extent reference and a *schematic* Essex-like straight deck.

    Real DCS model bounds are measured. All deck markings, wire positions,
    centerline paint, island and catwalk artwork are illustrative ONLY.
    X: fore / aft; Y: port / starboard, meters, equal aspect.
    """
    # Shadow/wake is decorative, never a contact/telemetry indicator.
    ax.plot([-170,-137],[-8,-8],color=to_rgba(CYAN,.19),lw=1.2,zorder=4)
    ax.plot([-170,-137],[8,8],color=to_rgba(CYAN,.19),lw=1.2,zorder=4)
    ax.plot([-185,-138],[0,0],color=to_rgba(WHITE,.15),lw=1.5,ls=(0,(3,4)),zorder=4)
    # DCS carrier model bounding envelope: these are the *measured* extents.
    ax.add_patch(Rectangle((STERN,PORT),BOW-STERN,STBD-PORT,
           ec=to_rgba(GOLD,.86),fc=to_rgba(GOLD,.018),lw=1,ls=(0,(4,3)),zorder=7))
    # Schematic hull and flight-deck contours, 1:1 axis geometry.
    hull=np.array([[-131,-13],[-111,-23],[105,-23],[133,-16],[154,-8],
                   [153,8],[130,17],[103,22],[-108,22],[-131,13]])
    ax.add_patch(Polygon(hull,closed=True,facecolor='#1d3a49',edgecolor=to_rgba('#d1d5c7',.70),lw=1.5,zorder=8))
    deck=np.array([[-125,-15],[-107,-20],[112,-20],[144,-10],
                   [144,10],[107,19],[-109,19],[-126,12]])
    ax.add_patch(Polygon(deck,closed=True,facecolor='#40535b',edgecolor=to_rgba('#f2ead6',.92),lw=1.25,zorder=9))
    ax.plot([-116,135],[0,0],color=to_rgba(GOLD,.8),lw=1.0,ls=(0,(6,4)),zorder=10)
    # Landing-area guide stripes + arresting gear artwork (NOT observed wire locations).
    for x in (-95,-86,-77,-68,-59,-50):
        ax.plot([x,x],[-16.5,17.5],color=to_rgba('#eedfb3',.66),lw=.75,zorder=11)
    for x in (-38,14,65,110):
        ax.plot([x,x],[-8,8],color=to_rgba(WHITE,.30),lw=.75,zorder=11)
    # Deck-edge catwalks and island are schematic (not surveyed).
    for xx in (-108,-70,-32,38,85):
        ax.add_patch(Rectangle((xx,-23.5),21,2.5,fc='#7c9796',ec=None,zorder=10))
    ax.add_patch(Rectangle((16,18.4),54,6.2,fc='#b3c8be',ec=to_rgba(GOLD,.8),lw=.7,zorder=12))
    ax.add_patch(Rectangle((27,24.6),11,3.7,fc='#718b94',ec=GOLD,lw=.5,zorder=12))
    ax.add_patch(Rectangle((46,24.6),6,5.1,fc='#dae3d6',ec=GOLD,lw=.5,zorder=12))
    ax.plot([49,49],[29,38],color=to_rgba(WHITE,.7),lw=.8,zorder=12)
    # Distinctive but unmeasured deck elevators.
    for xx in (-24,89):
        ax.add_patch(Rectangle((xx,-13.5),18,26,facecolor=to_rgba(NAVY2,.28),edgecolor=to_rgba(WHITE,.42),lw=.7,zorder=10))


def background(fig):
    # Deterministic dark nautical texture with fine lines, no outside assets.
    nx,ny=1400,800
    xx=np.linspace(0,1,nx)[None,:];yy=np.linspace(0,1,ny)[:,None]
    wave=(np.sin(32*xx+18*yy)+np.sin(88*xx-7*yy)+np.cos(39*yy+9*xx))*.0025
    col=np.dstack([np.broadcast_to(.026+wave,(ny,nx)),
                   np.broadcast_to(.078+wave*1.2,(ny,nx)),
                   np.broadcast_to(.12+wave*1.4,(ny,nx))])
    fig.figimage(col,origin='lower',xo=0,yo=0,zorder=-8,resize=True)
    for j in range(12):
        x=.024+j*.083
        line(fig,x,.112,x,.855,color='#365567',width=.35,alpha=.14,z=0)


def clip_string(s,n=32):
    return str(s) if len(str(s))<=n else str(s)[:n-1]+'…'


def _persisted_event_time(data, name):
    """Read measured event seconds saved by v2.3; never infer missing events."""
    record = data.get('event_times_s')
    if not isinstance(record, dict):
        return None
    value = record.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    samples = data.get('samples') or []
    if not samples:
        return None
    first, last = float(samples[0]['time']), float(samples[-1]['time'])
    return value if first <= value <= last else None


def render(data,destination,pilot_override=None,land_time=None,touch_time=None,photo=None):
    # Explicit CLI overrides retain priority, so old recovered log timestamps
    # remain usable. When no override is supplied, v2.3 JSON is self-contained.
    if touch_time is None:
        touch_time = _persisted_event_time(data, 'RUNWAY_TOUCH')
    if land_time is None:
        land_time = _persisted_event_time(data, 'LAND')
    tm,fore,lat,height=telemetry(data)
    analysis=analyze_recovery(data, touch_time, land_time)
    kin=velocity_series(data)
    result=str(data.get('result','unclassified'))
    pilot=str(pilot_override or data.get('pilot') or 'Unknown pilot')
    carrier=str(data.get('carrier_name') or 'Carrier').upper()
    airplane=str(data.get('aircraft_type') or 'F4U-1D')
    duration=float(tm[-1])
    idx_last=np.flatnonzero(tm>=max(0,duration-35))
    idx_after=np.flatnonzero(tm>=max(0,duration-35))
    if len(idx_after)<3: idx_after=np.arange(len(tm))
    contact_time=touch_time if touch_time is not None else (land_time if land_time is not None else None)
    event_idx=(int(np.argmin(np.abs(tm-contact_time))) if contact_time is not None else len(tm)-1)
    event_label=('DCS RUNWAY TOUCH' if touch_time is not None else 'DCS LAND' if land_time is not None else 'RECORD END')
    known_contact=touch_time is not None or land_time is not None
    event_xy=interpolated_ship_xy(tm,fore,lat,contact_time)
    touch=analysis['contact_at_touch']
    windows=analysis.get('pre_contact_windows') or []
    rms={int(w['window_s']): w['lineup']['rms_offset_ft'] for w in windows if w.get('lineup')}
    def short(value, unit='', precision=1):
        return f'{value:.{precision}f}{unit}' if value is not None else 'Not recorded' 
    # Interpolated ship MODEL stern crossing, not physical ramp clearance.
    cross=None
    for i in range(1,len(tm)):
        if tm[i]<duration-60: continue
        if fore[i-1]<STERN<=fore[i] and abs(fore[i]-fore[i-1])>1e-9:
            f=(STERN-fore[i-1])/(fore[i]-fore[i-1]);cross=float(height[i-1]+f*(height[i]-height[i-1]))
    contact_lat=touch['lateral_ft'] if touch else None
    status={
        'land_event_unverified':('DCS LAND',GREEN,'ARRESTMENT UNVERIFIED'),
        'deck_stopped_unverified':('DECK STOP',CYAN,'NOT A VERIFIED TRAP'),
        'deck_touch_unverified':('DECK TOUCH',GOLD,'OUTCOME UNVERIFIED'),
    }.get(result,('NOT CLASSIFIED',ORANGE,result.replace('_',' ').upper()))
    # For full-circuit flight track, show only truthful measurements, no invented pattern or waypoints.
    plt.rcParams.update({'font.family':'DejaVu Sans','axes.unicode_minus':False})
    fig=plt.figure(figsize=(21,11.8125),facecolor=NAVY)
    background(fig)
    fig.add_artist(Rectangle((.010,.010),.980,.98,transform=fig.transFigure,fill=False,
                     ec=to_rgba(GOLD,.6),lw=1.4,zorder=30))
    # HEADER
    crest(fig)
    stext(fig,.201,.971,'vCTF58   /   U.S. NAVAL AVIATION   /   1944-STYLE DEBRIEF',size=11.5,color=GOLD,bold=True)
    stext(fig,.201,.927,'WWII CARRIER RECOVERY DEBRIEF',size=24,color=WHITE,bold=True)
    stext(fig,.202,.883,f'{airplane} CORSAIR   •   {carrier}   •   MEASURED DCS FLIGHT PATH',size=10.5,color=CYAN)
    line(fig,.020,.855,.981,.855,GOLD,1.15,.85)
    # Right header asset panel
    box(fig,.818,.871,.161,.110,fill=NAVY2,accent=True)
    if photo and Path(photo).is_file():
        photax=fig.add_axes([.823,.876,.151,.099],zorder=10)
        im=plt.imread(str(photo));photax.imshow(im,cmap='gray',aspect='auto');photax.axis('off')
        stext(fig,.825,.874,'ARCHIVAL PHOTO • NOT THIS RECOVERY',6.2,WHITE,True)
    else:
        photax=fig.add_axes([.838,.879,.119,.087],zorder=10);faux_aircraft(photax)
    # LEFT FILE CARD
    lx=.021;lw=.189
    box(fig,lx,.450,lw,.386,title='PILOT RECORD')
    stext(fig,lx+.014,.795,'PILOT',size=9.5,color=GOLD,bold=True)
    stext(fig,lx+.014,.758,clip_string(pilot,24),size=9.5,color=WHITE,bold=True)
    line(fig,lx+.013,.731,lx+lw-.013,.731,GOLD,.65,.5)
    stext(fig,lx+.014,.707,'AIRCRAFT',size=9,color=GOLD,bold=True)
    stext(fig,lx+.014,.681,airplane,size=14.5,color=WHITE,bold=True)
    stext(fig,lx+.014,.649,'CARRIER',size=9,color=GOLD,bold=True)
    stext(fig,lx+.014,.624,carrier,size=14.5,color=WHITE,bold=True)
    line(fig,lx+.013,.600,lx+lw-.013,.600,GOLD,.65,.5)
    stext(fig,lx+.014,.576,'RECOVERY EVENT',size=9,color=GOLD,bold=True)
    stext(fig,lx+.014,.536,status[0],size=20,color=status[1],bold=True)
    stext(fig,lx+.014,.501,status[2],size=8.5,color=WHITE,bold=True)
    stext(fig,lx+.014,.467,'LSO GRADE  —   /   WIRE  —',size=8.5,color=FAINT)
    box(fig,lx,.154,lw,.278,title='PRECISION FILE')
    # Analysis v0.1 explicitly labels contact as interpolation at a known
    # DCS RUNWAY_TOUCH event. No event time -> no asserted contact metrics.
    values=[('TRACK DURATION',f'{duration:.1f} sec'),
            ('TELEMETRY SAMPLES',str(len(tm))),
            ('TOUCH LINEUP',f"{touch['lateral_ft']:+.2f} ft*" if touch else 'No timestamp'),
            ('TOUCH FORE / AFT',f"{touch['fore_m']:+.1f} m*" if touch else 'No timestamp'),
            ('RMS  /  15 SEC',short(rms.get(15),' ft',2)),
            ('RMS  /   5 SEC',short(rms.get(5),' ft',2)),
            ('RMS  /   3 SEC',short(rms.get(3),' ft',2)),
            ('IAS / AoA / WIRE','Not recorded')]
    for i,(label,value) in enumerate(values):
        y=.392-i*.029
        stext(fig,lx+.013,y,label,size=7.8,color=FAINT)
        stext(fig,lx+lw-.012,y,value,size=8.3,color=(CYAN if i in (2,5,6) and touch else WHITE),
              ha='right',bold=(i in (0,2,6)))
        if i<7: line(fig,lx+.013,y-.013,lx+lw-.013,y-.013,LINE,.35,.6)
    # HERO ACTUAL TRACK
    hx=.225; hw=.559;hy=.430;hh=.404
    box(fig,hx,hy,hw,hh,title='01  /  ACTUAL RECOVERY TRACK — TOP VIEW',tag='CARRIER HEADING RIGHT  •  1:1 AXIS SCALE')
    ax=fig.add_axes([hx+.035,hy+.057,hw-.057,hh-.103],zorder=10)
    graph_style(ax,'ASTERN (−)   /   AHEAD (+)    [m]','PORT (−)   /   STARBOARD (+)    [m]')
    # Navigational plotting-board texture; not telemetry or reference pattern.
    for yy in np.arange(-1100,230,160):
        ax.plot([-1600,900],[yy,yy],color=to_rgba(CYAN,.035),lw=2,zorder=1)
    ax.text(-1500,115,'PLOTTING BOARD   •   ACTUAL RECORDED TRACK',
            color=to_rgba(GOLD,.9),fontsize=7.3,weight='bold',zorder=16)
    flight_deck_horizontal(ax)
    ax.plot(fore,lat,color=to_rgba(TRACK,.87),lw=2.35,zorder=13,solid_capstyle='round')
    ax.plot(fore[idx_last],lat[idx_last],color=CYAN,lw=3.3,zorder=14,solid_capstyle='round')
    ax.scatter([fore[0]],[lat[0]],color=GOLD,s=57,marker='o',edgecolors=NAVY,lw=1.5,zorder=17)
    ax.scatter([fore[-1]],[lat[-1]],color=GREEN,s=56,marker='s',edgecolors=NAVY,lw=1,zorder=17)
    if event_xy is not None:ax.scatter([event_xy[0]],[event_xy[1]],color=ORANGE,marker='X',s=104,edgecolors=NAVY,lw=1,zorder=19)
    # Arrowheads along the true flightpath (direction only).
    for q in np.linspace(int(.20*len(tm)),int(.78*len(tm)),5,dtype=int):
        q=max(1,min(q,len(tm)-2))
        dx=float(fore[q+1]-fore[q-1]);dy=float(lat[q+1]-lat[q-1]);mag=math.hypot(dx,dy)
        if mag>5:
            ax.annotate('',xy=(fore[q]+dx/mag*34,lat[q]+dy/mag*34),xytext=(fore[q],lat[q]),
                    arrowprops=dict(arrowstyle='-|>',color=GOLD,lw=1.35,mutation_scale=11),zorder=16)
    # Measured extremes, never invented WWII pattern waypoint claims.
    widest=int(np.argmin(lat))
    deepest=int(np.argmin(fore))
    if widest != deepest:
        ax.scatter([fore[widest]],[lat[widest]],s=31,color=GOLD,edgecolors=NAVY,lw=.9,zorder=18)
        ax.annotate('MAX PORT OFFSET',xy=(fore[widest],lat[widest]),
            xytext=(fore[widest]-520,lat[widest]+160),fontsize=8.1,color=GOLD,weight='bold',
            arrowprops=dict(arrowstyle='-',color=GOLD,lw=.85),zorder=18,
            bbox=dict(boxstyle='round,pad=.4',fc=NAVY2,ec=GOLD,lw=.7))
    ax.set_aspect('equal',adjustable='box')
    ax.set_xlim(min(fore.min()-180,-1360),max(fore.max()+200,900))
    ax.set_ylim(min(lat.min()-135,-1080),max(lat.max()+155,235))
    ax.annotate('TRACK START',xy=(fore[0],lat[0]),xytext=(fore[0]+230,lat[0]+180),
        fontsize=8,weight='bold',color=GOLD,arrowprops=dict(arrowstyle='-',color=GOLD,lw=.8),zorder=18,
        bbox=dict(boxstyle='round,pad=.4',fc=NAVY2,ec=GOLD,lw=.7))
    deepest=int(np.argmin(fore))
    ax.scatter(fore[deepest],lat[deepest],s=22,color=GOLD,zorder=18)
    ax.annotate('FARTHEST ASTERN',xy=(fore[deepest],lat[deepest]),xytext=(fore[deepest]+120,lat[deepest]+215),
        fontsize=7.7,color=GOLD,arrowprops=dict(arrowstyle='-',color=GOLD,lw=.8),zorder=18,
        bbox=dict(boxstyle='round,pad=.4',fc=NAVY2,ec=GOLD,lw=.6))
    ax.legend(handles=[Line2D([0],[0],color=TRACK,lw=2.2,label='Recorded flight path'),
                 Line2D([0],[0],color=CYAN,lw=3,label='Final 35 seconds'),
                 Line2D([0],[0],marker='X',color='none',markerfacecolor=ORANGE,markersize=9,label='Interpolated DCS event')],
                 loc='lower right',facecolor=NAVY2,edgecolor=LINE,labelcolor=WHITE,fontsize=8,framealpha=.95)
    # RIGHT TWO DETAIL CARDS
    rx=.797;rw=.182
    box(fig,rx,.628,rw,.206,title='02  /  APPROACH DETAIL')
    # The view focuses on final ~250 m astern and is carrier relative.
    # Nothing here represents surveyed deck dimensions or actual wires.
    st=fig.add_axes([rx+.012,.667,rw-.024,.125],zorder=10)
    graph_style(st)
    flight_deck_horizontal(st)
    reference_time=touch_time if touch_time is not None else duration
    close_idx=np.flatnonzero((tm >= max(0,reference_time-8)) &
                              (tm <= min(duration, reference_time+1.0)))
    if len(close_idx)>1:
        st.plot(fore[close_idx],lat[close_idx],color=CYAN,lw=2.6,zorder=16)
    if event_xy is not None:
        st.scatter([event_xy[0]],[event_xy[1]],c=ORANGE,marker='X',s=73,zorder=18)
    st.set_xlim(-260,110); st.set_ylim(-49,49)
    st.set_aspect('equal',adjustable='box')
    st.set_xticks([-200,-100,0,100]);st.set_yticks([-25,0,25]);st.tick_params(labelsize=7)
    stext(fig,rx+.013,.644,'SHIP-MODEL GEOMETRY  /  WIRE ART IS SCHEMATIC',size=6.0,color=FAINT)
    box(fig,rx,.430,rw,.182,title='03  /  EVENT EVIDENCE')
    entries=[
        ('RUNWAY TOUCH','Timestamp' if touch_time is not None else 'Not available'),
        ('DCS LAND','Timestamp' if land_time is not None else ('Result only' if result=='land_event_unverified' else 'Not confirmed')),
        ('TOUCH LINEUP', f"{touch['lateral_ft']:+.2f} ft*" if touch else 'Not determined'),
        ('ARREST / GRADE','Unverified / None'),
    ]
    for k,(a,b) in enumerate(entries):
        yy=.560-k*.031
        stext(fig,rx+.012,yy,a,size=7.25,color=FAINT)
        stext(fig,rx+rw-.012,yy,b,size=7.25,color=CYAN if k==2 and touch else WHITE,ha='right')
    # BOTTOM FOUR ANALYSIS PANELS.  Legacy v0.3 has NO kinetic values.
    bx=.225; left_w=.370; right_x=.608; right_w=.371
    top_y=.274; top_h=.139; low_y=.126; low_h=.130
    box(fig,bx,top_y,left_w,top_h,title='04  /  GROOVE HEIGHT',
        tag='AIRCRAFT MODEL ORIGIN  •  PROVISIONAL')
    ga=fig.add_axes([bx+.056,top_y+.029,left_w-.075,top_h-.068],zorder=10)
    graph_style(ga,ytxt='HEIGHT [FT]')
    ga.plot(tm[idx_after],height[idx_after],color=CYAN,lw=2.5)
    ga.fill_between(tm[idx_after],height[idx_after],np.min(height[idx_after])-10,color=CYAN,alpha=.09)
    ga.axhline(0,color=GOLD,lw=.9,ls=(0,(4,3)),alpha=.65)
    if known_contact:ga.axvline(tm[event_idx],color=ORANGE,lw=1.0,ls=(0,(4,3)))
    ga.set_xlim(tm[idx_after[0]],tm[-1]);ga.tick_params(labelsize=7)
    kinetic_panel(fig,right_x,top_y,right_w,top_h,
        '05  /  APPROACH SPEED', 'WORLD GS + HORIZONTAL RELATIVE GS',
        tm[idx_after],kin['aircraft_groundspeed_kt'][idx_after],
        kin['carrier_relative_speed_kt'][idx_after],event_t=contact_time)
    box(fig,bx,low_y,left_w,low_h,title='06  /  FINAL LINEUP',tag='SHIP ORIGIN CENTERLINE  •  LAST 35 S')
    la=fig.add_axes([bx+.056,low_y+.026,left_w-.075,low_h-.066],zorder=10)
    graph_style(la,ytxt='OFFSET [FT]')
    la.plot(tm[idx_after],lat[idx_after]*FT,color=TRACK,lw=2.3)
    la.fill_between(tm[idx_after],lat[idx_after]*FT,0,color=TRACK,alpha=.06)
    la.axhline(0,color=GOLD,lw=.9,ls=(0,(4,3)),alpha=.75)
    if known_contact:la.axvline(tm[event_idx],color=ORANGE,lw=1.0,ls=(0,(4,3)))
    la.set_xlim(tm[idx_after[0]],tm[-1]);la.tick_params(labelsize=7)
    if touch:
        la.text(.012,.98, f"PRE-TOUCH RMS   15s {rms.get(15,0):.1f}   /   5s {rms.get(5,0):.1f}   /   3s {rms.get(3,0):.1f} ft",
                transform=la.transAxes,fontsize=6.2,color=GOLD,va='top',
                bbox={'facecolor':NAVY2,'alpha':.88,'edgecolor':'none','pad':1.6})
    kinetic_panel(fig,right_x,low_y,right_w,low_h,
        '07  /  VERTICAL DESCENT', 'ACTUAL VERTICAL VELOCITY  •  FT/MIN',
        tm[idx_after],kin['aircraft_descent_rate_fpm'][idx_after],
        desc=True,event_t=contact_time)
    # FOOTER
    line(fig,.022,.102,.979,.102,GOLD,1,.6)
    stext(fig,.025,.082,'SOURCE / DCS WORLD  •  RECORDER v0.3 / v0.4  •  ACTUAL TELEMETRY',9.0,GOLD,True)
    stext(fig,.025,.060,'Touch coordinates are event-time interpolations when RUNWAY_TOUCH time is supplied. Ship model origin is not a surveyed landing centerline.',7.9,FAINT)
    stext(fig,.025,.040,'Deck/wire artwork is schematic. Flight model origin is not gear clearance. v0.4 KIN is WORLD velocity, never IAS/AoA or a wire/LSO grade.',7.9,FAINT)
    stext(fig,.978,.081,'FLIGHT ANALYSIS  /  DESIGN 1.4',8.4,GOLD,True,ha='right')
    output=Path(destination);output.parent.mkdir(parents=True,exist_ok=True)
    fig.savefig(output,dpi=145,facecolor=NAVY,bbox_inches=None)
    plt.close(fig)
    if output.stat().st_size<20000:raise RuntimeError('Rendered image unexpectedly small')
    print(f'Created: {output} ({output.stat().st_size:,} bytes / {len(tm)} telemetry samples)')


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
