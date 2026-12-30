#!/usr/bin/env python3
"""Create browser-safe, dependency-free SVG profile art from GitHub activity."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta, timezone
from html import escape
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "art"
NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)
BASE_Y = 372
DAYS = 30
WIDTH = 800
GRAPHQL = """query ProfileActivity($login:String!, $from:DateTime!, $to:DateTime!) {
  user(login:$login) {
    contributionsCollection(from:$from,to:$to) {
      contributionCalendar { weeks { contributionDays { date contributionCount } } }
    }
  }
}"""
RANK_PALETTES = [
    ("#f7d99b", "#c49c60", "#6d5439", "#ffe1a3"),
    ("#a6e4e3", "#70b9b7", "#37666d", "#b9f0ec"),
    ("#e1bdfb", "#b18bd4", "#66538b", "#eed2ff"),
]
BLUE = ("#b5d1f4", "#789bd0", "#35557c", "#b6dcf5")
LOW = ("#779bb4", "#456684", "#273d59", "#83acc9")
MID = ("#a6c6e1", "#5d91be", "#345675", "#9bd0ea")
GLYPHS = {str(i): f"p1{chr(99+i)}" for i in range(10)}
GLYPHS.update(dict(zip("ACTIVYNOWDELSRBGHMU",
    "p1t p1v p2c p21 p2e p2h p26 p27 p2f p1w p1x p24 p2b p2a p1u p1z p20 p25 p2d".split())))
GLYPHS.update(dict(zip("lastcomidg nrbuye k",
    ["p30","p2p","p37","p38","p2r","p33","p31","p2x","p2s","p2v",None,"p32","p36","p2q","p39","p3d","p2t",None,"p2z"])))
GLYPHS["·"]="p53"
GLYPHS["="]="p1p"
# Original font's glyph widths; remaining letters use standard advance.
ADVANCE = {"1":411,"i":211,"l":211,"m":771,"r":592,"t":682,"w":771,"I":411,"A":582,
           "c":562,"n":572,"s":592,"a":572," ":200,"·":231}
EXTRA = {
    "J":("00111","00010","00010","00010","00010","10010","01100"),
    "F":("11111","10000","10000","11110","10000","10000","10000"),
    "P":("11110","10001","10001","11110","10000","10000","10000"),
    "v":("00000","00000","10001","10001","10001","01010","00100"),
    "f":("00110","01000","01000","11110","01000","01000","01000"),
    "h":("10000","10000","10110","11001","10001","10001","10001"),
    "+":("00000","00100","00100","11111","00100","00100","00000"),
    "-":("00000","00000","00000","11111","00000","00000","00000"),
}

def tag(local): return f"{{{NS}}}{local}"
def text_el(el): return ET.tostring(el, encoding="unicode")

def fragment(el):
    """The parent SVG already supplies the namespace for imported artwork."""
    return text_el(el).replace(f' xmlns="{NS}"', '', 1).strip()

def compact_paths(svg):
    # A negative sign separates coordinates without rounding the traced artwork.
    return re.sub(r' d="[^"]+"', lambda m: m[0].replace(" -", "-"), svg)

def prune_unused_symbols(svg):
    """Keep only the glyphs and floor layouts used by this calendar."""
    root = xml(svg)
    used = {el.get("href") for el in root.iter(tag("use"))}
    defs = root.find(tag("defs"))
    for symbol in list(defs):
        name = symbol.get("id", "")
        if name.startswith(("activity-p", "activity-extra-", "activity-window-row-")) and f"#{name}" not in used:
            defs.remove(symbol)
    return text_el(root)

def xml(s): return ET.fromstring(s)
def esc(s): return escape(str(s), quote=True)
def shift(day,n): return day+timedelta(days=n)
def path(d, color, opacity=None):
    return f'<path fill="{color}" d="{d}"'+(f' opacity="{opacity}"' if opacity is not None else '')+'/>'
def rect(x,y,w,h,c,opacity=None):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{c}"'+(f' opacity="{opacity}"' if opacity is not None else '')+'/>'
def box(x,y,w,h): return f"M{x} {y}h{w}v{h}h-{w}z"
def gradient(id,top,mid,bottom):
    return f'<linearGradient id="{id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="{top}"/><stop offset=".45" stop-color="{mid}"/><stop offset="1" stop-color="{bottom}"/></linearGradient>'

def validate_days(rows, as_of, required=30):
    """Strictly validate source values and reject incomplete current data."""
    if not isinstance(rows,list): raise ValueError("Contribution days must be a list")
    result={}
    for row in rows:
        if not isinstance(row,dict): raise ValueError("Invalid contribution day")
        raw=row.get("date")
        if not isinstance(raw,str): raise ValueError("Invalid contribution date")
        day=date.fromisoformat(raw)
        count=row.get("contributionCount",row.get("count"))
        if type(count) is not int or count<0: raise ValueError("Invalid contribution count")
        if day>as_of: continue
        if day in result and result[day]!=count: raise ValueError("Conflicting contribution dates")
        result[day]=count
    for i in range(required):
        if shift(as_of,-i) not in result: raise ValueError("Contribution response is incomplete")
    return result

def fetch_activity(username, token, as_of):
    """Use GitHub's contribution calendar. No secrets reach rendered artifacts."""
    if not token: raise ValueError("Set GITHUB_TOKEN (or PROFILE_TOKEN in the workflow)")
    if not username: raise ValueError("Provide --username or GITHUB_REPOSITORY_OWNER")
    start=shift(as_of,-364)
    now=datetime.now(timezone.utc)
    end=min(datetime.combine(as_of,datetime.max.time(),timezone.utc),now)
    if end.date()!=as_of: raise ValueError("Cannot fetch a future date")
    payload=json.dumps({"query":GRAPHQL,"variables":{"login":username,
        "from":datetime.combine(start,datetime.min.time(),timezone.utc).isoformat(),
        "to":end.isoformat()}}).encode()
    req=urllib.request.Request("https://api.github.com/graphql",data=payload,headers={
        "Authorization":f"Bearer {token}","Content-Type":"application/json",
        "Accept":"application/vnd.github+json","User-Agent":"vector-profile-generator"})
    try:
        with urllib.request.urlopen(req,timeout=25) as response:
            obj=json.load(response)
    except (urllib.error.URLError,TimeoutError,json.JSONDecodeError) as exc:
        raise RuntimeError("GitHub contribution request failed; existing files were not replaced.") from None
    if not isinstance(obj,dict) or obj.get("errors"):
        raise RuntimeError("GitHub GraphQL returned errors; check username, token and API access.")
    try:
        weeks=obj["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        rows=[d for week in weeks for d in week["contributionDays"]]
    except (KeyError,TypeError):
        raise RuntimeError("GitHub returned no contribution calendar.") from None
    return validate_days(rows,as_of,required=30)

def fixture(pathname):
    data=json.loads(Path(pathname).read_text())
    as_of=date.fromisoformat(data["as_of"])
    return as_of,validate_days(data["days"],as_of)

def summary(days,as_of):
    visible=[(shift(as_of,i-29),days[shift(as_of,i-29)]) for i in range(30)]
    total=sum(n for _,n in visible)
    last=next((d for d in sorted(days,reverse=True) if d<=as_of and days[d]>0),None)
    cursor=as_of if days.get(as_of,0)>0 else shift(as_of,-1)
    streak=0
    while days.get(cursor,0)>0:
        streak+=1;cursor=shift(cursor,-1)
    streak_truncated=streak>0 and cursor not in days
    return visible,total,last,streak,streak_truncated

def ranks(visible):
    return {day:i+1 for i,(day,n) in enumerate(sorted(
        [(d,n) for d,n in visible if n>0],key=lambda e:(-e[1],e[0]))[:3])}

def pixel_text(s,x,y,size=.012,fill="#e5eefc",align="left",max_width=None):
    advances=[ADVANCE.get(c,592) for c in s]; extent=max(1,sum(advances)-50)
    if max_width is not None: size=min(size,max_width/extent)
    if align=="center":x-=extent*size/2
    if align=="right":x-=extent*size
    out=[f'<g transform="translate({x:.2f} {y:.2f}) scale({size:.5f})" fill="{fill}" aria-hidden="true">']
    pos=0
    for c,a in zip(s,advances):
        if c!=" ":
            if c in GLYPHS and GLYPHS[c]:
                out.append(f'<use href="#activity-{GLYPHS[c]}" x="{pos}"/>')
            elif c in EXTRA:
                out.append(f'<use href="#activity-extra-{ord(c)}" x="{pos}"/>')
            else: raise ValueError(f"Unsupported pixel glyph {c!r}")
        pos+=a
    out.append("</g>");return "".join(out)

def extra_glyphs():
    result=[]
    for c,pattern in EXTRA.items():
        d="".join(box(x*100,-700+y*100,100,100) for y,row in enumerate(pattern) for x,v in enumerate(row) if v=="1")
        result.append(f'<path id="activity-extra-{ord(c)}" d="{d}"/>')
    return "".join(result)

def panel_label():
    return ('<g id="activity-heading">'+rect(11,9,188,52,"url(#activity-heading-glow)")+
            rect(20,18,170,34,"#0d2034")+
            '<rect x="20" y="18" width="170" height="34" fill="none" stroke="#65c7dc" stroke-opacity=".34" stroke-width="4"/>'+
            '<rect x="20" y="18" width="170" height="34" fill="none" stroke="#8de6f2" stroke-width="1"/>'+
            path("M20 18h170v1H20zM20 18h1v34h-1zM184 47h6v5h-6z","#a9f1fa",.92)+
            pixel_text("ACTIVITY",32,41,.018,"#a7ecf5")+"</g>")

def paint_group(id,items):
    """Consolidate the same color paths into one SVG element per static layer."""
    return f'<g id="{id}" shape-rendering="crispEdges">'+"".join(path("".join(ds),c) for c,ds in items.items())+"</g>"

def pixel_materials():
    """Small reusable pixel clusters, not a uniform screen-wide noise overlay."""
    out=[]
    for name,seed,w,h,n in [("stone",543,37,43,42),("glass",879,31,37,32),("road",321,49,13,18)]:
        rng=random.Random(seed)
        light=[];shadow=[];glow=[]
        for k in range(n):
            x=rng.randrange(w-3);y=rng.randrange(h-2)
            target=(light,shadow,glow)[k%3]
            target.append(box(x,y,rng.choice((1,1,2,3)),rng.choice((1,1,2))))
        out.append(f'<pattern id="activity-texture-{name}" width="{w}" height="{h}" patternUnits="userSpaceOnUse" shape-rendering="crispEdges">'+
                   path("".join(light),"#d7e5ef",.17)+path("".join(shadow),"#071322",.20)+
                   path("".join(glow),"#85b9d2",.12)+"</pattern>")
    return "".join(out)

def pixel_clouds():
    """Overlapping irregular cloud contours echo the introduction's stepped shading."""
    rng=random.Random(277)
    out=['<g id="activity-pixel-clouds">',
         path("M355 83h34v-3h47v-8h49v5h57v-7h44v7h50v11h46v-5h53v14h65v13h-74v-5h-75v-7h-62v-6h-98v-7H355z","#1b3049",.6),
         path("M0 150h57v-7h85v-5h88v4h54v5H0z","#213b52",.36)]
    for base,color,opacity in [(111,"#17283d",.44),(137,"#1a3048",.46),(166,"#223a54",.46),
                               (193,"#28445e",.40),(220,"#355671",.28)]:
        # Layered broad contours, then broken highlights within their silhouette.
        x=0;y=base+rng.randint(-8,8);d=f"M0 {y}"
        flecks=[]
        while x<800:
            run=min(800-x,rng.randint(8,38))
            d+=f"h{run}"
            if rng.random()<.66:
                fy=y+rng.randint(3,13)
                flecks.append(box(x,fy,max(1,run-rng.randint(2,7)),rng.choice((1,2,3))))
            x+=run
            if x<800:
                target=max(base-13,min(base+14,y+rng.choice((-6,-4,-2,0,2,4,6))))
                if target!=y:d+=f"v{target-y}"
                y=target
        d+="V290H0z"
        out.append(path(d,color,opacity))
        if flecks:out.append(path("".join(flecks),"#6a849d",.075))
    return "".join(out)+"</g>"

# Native contour samples from the approved reference: dimensions are in art units.
MATERIAL_SIZE={"neon":(14,89),"distant":(15,72),"night":(16,78),"darknight":(12,78)}

def facade_pattern(id,material,x,y,w):
    sw,sh=MATERIAL_SIZE[material]
    return (f'<pattern id="{id}" patternUnits="userSpaceOnUse" x="{x}" y="{y}" width="{w}" '
            f'height="{sh}" viewBox="0 0 {sw} {sh}" preserveAspectRatio="none" shape-rendering="crispEdges">'
            f'<use href="#activity-material-{material}"/></pattern>')

def activity_bridge():
    """Distant suspension crossing behind the skyline, not a data building."""
    out=['<g id="activity-distant-bridge" opacity=".80">']
    out.append(path("M20 239h170v3H20zM66 203h2v39h-2zM120 205h2v37h-2z","#426278"))
    for d in ("M22 237Q50 228 67 203Q92 245 121 205Q148 233 179 239",
              "M31 237Q54 222 67 205Q92 238 121 207Q145 230 176 237"):
        out.append(f'<path d="{d}" fill="none" stroke="#94a7aa" stroke-width=".65" opacity=".62"/>')
    stems=[];bulbs=[]
    for x in range(25,180,5):
        if x<=67:y=237-int(34*((x-22)/45)**1.65)
        elif x<=121:y=203+int(32*(1-((x-94)/27)**2))
        else:y=205+int(34*(1-(1-(x-121)/58)**2))
        stems.append(box(x,y,1,max(1,239-y)))
        if x%10==5:bulbs.append(box(x,y,1,1))
    out.extend([path("".join(stems),"#7394a8",.45),path("".join(bulbs),"#f4ce91",.85),
                rect(66,201,2,2,"#e7a3a5"),rect(120,203,2,2,"#e7a3a5"),"</g>"])
    return "".join(out)

def distant_skyline():
    """Static city strata: each palette consolidates glass and structure paths."""
    layers=[]
    for layer,seed,base,range_h,widths,faces,lights in [
        ("far",91834,372,(84,159),(11,24),("#203b55","#274961","#1a344d","#293f56"),("#4a768b","#6399ac","#749bad")),
        ("middle",8152,372,(70,155),(13,26),("#13283e","#1a344d","#203b54","#172e47"),("#527a91","#7aadb9","#c3ac81")),
        ("near",2093,372,(38,127),(12,24),("#0c1a2c","#102238","#172d44","#1a3047"),("#7396ae","#b4cddc","#dbbd85")),
    ]:
        rng=random.Random(seed)
        crisp_rng=random.Random(seed+741)
        structure={};detail={};glass={};texture=[];painted=[]
        def add(target,c,d):target.setdefault(c,[]).append(d)
        x=-5
        while x<800:
            w=rng.randint(*widths);height=rng.randint(*range_h)
            top=base-height;face=rng.choice(faces);depth=rng.choice((2,3,4))
            if layer!="near" and rng.random()<.55:face=f"url(#activity-{layer}-face)"
            # Stepped crowns, projecting roof lips and shaded side faces.
            add(structure,face,box(x,top,w,height))
            texture.append(box(x,top,w,height))
            add(structure,"#101f31" if layer=="near" else "#19344b",f"M{x+w} {top}l{depth} -3v{height}l-{depth} 3z")
            add(detail,"#3c566c" if layer=="near" else "#557d91",f"M{x} {top}l{depth} -3h{w}l-{depth} 3z")
            if layer!="far":
                add(detail,"#415c70",box(x,top,1,height)+box(x,top,w,1))
            if height>82 and rng.random()<.65:
                cw=rng.randint(4,max(5,w-5));cx=x+(w-cw)//2;ch=rng.randint(3,10)
                add(structure,face,box(cx,top-ch,cw,ch))
                add(detail,"#476078",box(cx,top-ch,cw,1))
                if height>100 and rng.random()<.7:
                    stem=x+w//2
                    add(detail,"#70869b",box(stem,top-ch-8,1,8))
                    add(glass,"#bf7c87",box(stem-1,top-ch-10,2,2))
            edge="#273e55" if layer=="near" else "#3b5e75"
            add(detail,edge,box(x+1,top+2,1,height-2)+box(x+w-2,top+2,1,height-2))
            if w>=15:
                # Uneven panel seams and reflected strips, finer than the window grid.
                add(detail,"#496579" if layer=="far" else "#314b60",box(x+3,top+6,1,max(1,height-10)))
                for yy in range(top+11,base-4,13):
                    if rng.random()<.52:add(detail,edge,box(x+3,yy,rng.randint(3,w-5),1))
            style=rng.randrange(4)
            # Some entire façades use softly shaded, reference-derived pixel material.
            painted_face=rng.random()<.68
            if painted_face:
                painted.append(box(x+2,top+4,w-4,height-5))
                # Native pixel panes, not resampled pattern pixels.
                for yy in range(top+6,base-5,6):
                    for xx in range(x+3,x+w-2,5):
                        if crisp_rng.random()<(.22 if layer=="near" else .30):
                            add(glass,crisp_rng.choice(lights),box(xx,yy,2,2 if layer=="near" else 1))
                            if layer=="near" and crisp_rng.random()<.38:
                                add(glass,"#e6d5ac",box(xx,yy,1,1))
                if layer=="near":
                    for yy in range(top+8,base-7,11):
                        xx=x+3+rng.randrange(max(1,w-6))
                        if rng.random()<.43:add(glass,rng.choice(("#c7b88c","#a0becf","#698caa")),box(xx,yy,1,2))
            elif style==0 and layer!="near":
                # Curtain wall: floor bands plus interrupted individual panes.
                for y in range(top+5,base-4,4):
                    if rng.random()<.75:add(detail,edge,box(x+2,y,w-4,1))
                    for xx in range(x+3,x+w-3,4):
                        if rng.random()<.35:add(glass,rng.choice(lights),box(xx,y+1,2,1))
            else:
                step=5 if style==1 else 7
                for y in range(top+6,base-3,step):
                    for xx in range(x+3,x+w-2,5):
                        if rng.random()<(.28 if layer=="near" else .38):
                            add(glass,rng.choice(lights),box(xx,y,rng.choice((1,2,2,3)),2 if style!=1 else 1))
                            if rng.random()<.36:add(glass,"#e0d4af" if layer=="near" else "#8ec3d5",box(xx,y,1,1))
                if w>=17 and style in (2,3):
                    add(detail,edge,box(x+w//2,top+4,1,height-5))
            for yy in range(top+14,base-5,20 if style==0 else 25):
                if rng.random()<.7:add(detail,edge,box(x+1,yy,w-2,1))
            if height>80 and w>16 and rng.random()<.45:
                add(detail,"#102638",box(x+3,top+4,w-6,5))
                add(glass,rng.choice(lights),box(x+4,top+5,w-8,1))
            x+=w+rng.randint(4,10)
        layers.append(paint_group(f"activity-city-{layer}-structure",structure))
        layers.append(path("".join(texture),"url(#activity-texture-stone)",.65 if layer=="near" else .38))
        if painted:
            material={"far":"distant","middle":"darknight","near":"night"}[layer]
            pattern_id=f"activity-city-material-{layer}"
            layers.append("<defs>"+facade_pattern(pattern_id,material,0,0,MATERIAL_SIZE[material][0])+"</defs>")
            layers.append(path("".join(painted),f"url(#{pattern_id})",.32 if layer=="far" else .38))
        layers.extend(paint_group(f"activity-city-{layer}-{name}",items) for name,items in [("facades",detail),("windows",glass)])
        if layer=="far":
            layers.append(neon_towers())
            layers.append(activity_bridge())
            layers.append(rect(0,173,800,199,"url(#activity-haze)",.33))
        elif layer=="middle":
            layers.append(rect(0,218,800,154,"url(#activity-haze)",.15))
    return "".join(layers)

def neon_towers():
    """Varied curtain-wall landmarks with inset glass, mechanical floors and crowns."""
    rng=random.Random(613)
    out=['<g id="activity-neon-skyline" shape-rendering="crispEdges">']
    specs=[(1,200,12),(52,168,14),(82,196,12),(106,200,13),
           (166,181,12),(192,208,16),(224,170,17),(249,160,16),(294,185,18),
           (347,217,13),(414,216,14),(461,202,15),(505,207,14),
           (568,205,14),(620,196,13),(690,202,15),(747,179,16),(783,228,13)]
    for i,(x,top,w) in enumerate(specs):
        h=372-top;depth=3+(i%2);cx=x+w//2
        face="url(#activity-neon-face)" if i%4!=1 else "url(#activity-glass-face)"
        out.append(f'<g id="activity-neon-building-{i}">')
        out.extend([rect(x,top,w,h,face),rect(x,top,w,h,"url(#activity-texture-glass)",.85),
                    path(f"M{x+w} {top}l{depth} -3v{h}l-{depth} 3z","#1b354c"),
                    path(f"M{x} {top}l{depth} -3h{w}l-{depth} 3z","#527e90"),
                    rect(x,top,1,h,"#79bfcc",.48),rect(x+w-1,top,1,h,"#16334c"),
                    rect(x+2,top+3,w-4,1,"#8bc3cf",.75)])
        if i%4==0:
            out.extend([rect(x+3,top-5,w-6,5,"#28556b"),rect(x+3,top-5,w-6,1,"#5d96a6")])
        if i%3:
            out.extend([rect(cx,top-9,1,7,"#75a9bb"),rect(cx-1,top-11,3,2,"#c6868e",.8)])
        pattern_id=f"activity-neon-material-{i}"
        out.append("<defs>"+facade_pattern(pattern_id,"neon",x+2,top+5,w-4)+"</defs>")
        out.append(rect(x+2,top+5,w-4,h-5,f"url(#{pattern_id})",.28))
        out.append(rect(x+2,top+5,w-4,h-5,"url(#activity-facade-shadow)",.45))
        edge=[];marks=[];glass_bands=[];glints=[];glass_rng=random.Random(111+i)
        for yy in range(top+7,372-5,5):
            glass_bands.append(box(x+2,yy,w-4,1))
            for xx in range(x+3,x+w-3,4):
                if glass_rng.random()<.62:glints.append(box(xx,yy+1,glass_rng.choice((1,2,3)),1))
        if glass_bands:out.append(path("".join(glass_bands),"#79b6c5",.40))
        if glints:out.append(path("".join(glints),"#b1dce3",.64))
        for row,yy in enumerate(range(top+7,372-4,5)):
            if rng.random()<.43:edge.append(box(x+w+1,yy,1,2))
            if row%6==3:marks.append(box(x+1,yy,w-2,1))
        if edge:out.append(path("".join(edge),"#538897",.60))
        if marks:out.append(path("".join(marks),"#18364d",.50))
        if w>=16:
            out.append(path(box(cx,top+5,1,h-6),"#24465d",.75))
        out.append("</g>")
    out.append("</g>");return "".join(out)

# Static floor-row artwork: direct vector geometry, never a scaled pattern.
# Each floor is one native use instance, avoiding duplicated window paths in dense months.
FLOOR_LAYOUTS={
    2:("WW","WC","WD","CW","CC","CD","DW","DC","DD","WO","OW","CO"),
    3:("WWW","WWC","WCW","CWW","WCD","WDC","CWD","CDW","DWC","DCW","WDD","DWD","DDW","CCD","CDC","DCC","CCC","DOD","OWC","WOC"),
}

def window_row_defs():
    out=[]
    for cols,pane_w,pitch in ((2,4,6),(3,3,5),(3,4,5)):
        for layout in FLOOR_LAYOUTS[cols]:
            recess=[];sills=[];warm=[];cool=[];dim=[];cores=[];glints=[]
            for col,state in enumerate(layout):
                xx=col*pitch
                recess.append(box(xx,0,pane_w,4))
                sills.append(box(xx,4,pane_w,1))
                # Three-pixel-high cores match square reference windows.
                inner=box(xx+1,1,pane_w-1,3)
                if state=="W":
                    warm.append(inner)
                    if pane_w==4:cores.append(box(xx+1,1,2,1))
                elif state=="C":
                    cool.append(inner)
                    if pane_w==4:glints.append(box(xx+1,1,1,1))
                elif state=="D":dim.append(inner)
            out.append(f'<g id="activity-window-row-{cols}-{pane_w}-{layout}" shape-rendering="crispEdges">')
            for shapes,c,o in [(recess,"#1a3048",.67),(sills,"#bbd3e6",.42),
                               (warm,"#f5dba3",.97),(cool,"#c5e3ef",.95),(dim,"#67839e",.64),
                               (cores,"#fff1ce",.96),(glints,"#e6f5ff",.89)]:
                if shapes:out.append(path("".join(shapes),c,o))
            out.append("</g>")
    return "".join(out)

def sharp_facade(day,x,y,w,h,colors,count,rank):
    """Use reusable crisp floor-row geometry; preserve every data-dependent façade height."""
    hi,mid,lo,accent=colors
    rng=random.Random(day.isoformat()+"-facade")
    out=[f'<g id="activity-facade-{day.isoformat()}" shape-rendering="crispEdges">']
    fx=x+2;fy=y+5;fw=w-4;fh=max(1,h-16)
    out.append(rect(fx,fy,fw,fh,lo,.34))
    cols=2 if w<=18 or rank==3 else 3
    pane_w=4 if cols==2 or w>=22 else 3
    pitch=5 if cols==3 else 6
    start=x+(w-(pane_w+(cols-1)*pitch))//2
    bays="".join(box(start+i*pitch-1,fy,1,fh) for i in range(cols))
    if bays:out.append(path(bays,hi,.23))
    layouts=FLOOR_LAYOUTS[cols]
    # Rank one has predominantly warm rooms; all other façades mix occupancy and light.
    weights=[1+2*v.count("W") if rank==1 else 1+v.count("W") for v in layouts]
    bands=[]
    for row,yy in enumerate(range(fy+2,fy+fh-4,6)):
        layout=rng.choices(layouts,weights=weights,k=1)[0]
        out.append(f'<use href="#activity-window-row-{cols}-{pane_w}-{layout}" x="{start}" y="{yy}"/>')
        if row%4==3:bands.append(box(fx,yy+5,fw,1))
    if bands:out.append(path("".join(bands),lo,.30))
    out.append("</g>")
    return "".join(out)

def tower_height(count,peak):
    if count<=0:return 0
    # Monotone, soft compression above 11. Scale only exceptionally busy months.
    effective=count*20/max(20,peak)
    return max(40,round(36+17*min(11,effective)+4.1*max(0,effective-11)))

def tower(day,count,slot,peak,rank):
    center=24+26*slot
    rng=random.Random(day.isoformat())
    w=[16,18,20,22][rng.randrange(4)]
    side=5 if w<=18 else 6
    h=tower_height(count,peak)
    x=center-w//2;bottom=BASE_Y
    # The building's full facade height is count-dependent. Roof style varies
    # while remaining inside that height; antenna is non-data decoration.
    cap=0
    if h>200 and rank in (1,2):cap=35 if rank==1 else 18
    elif h>140:cap=min(26,max(12,h//9)) if rng.random()<.63 else 0
    elif h>65 and rng.random()<.55:cap=12
    slope=(rank==3 and h>180)
    if slope:cap=12
    y=bottom-h+cap
    front_h=bottom-y
    if rank:
        colors=RANK_PALETTES[rank-1];grad=f"activity-rank-{rank}"
    elif count<=2:colors=LOW;grad="activity-low"
    elif h>150:colors=BLUE;grad="activity-blue"
    else:colors=MID;grad="activity-mid"
    hi,mid,lo,accent=colors
    out=[f'<g id="day-{day.isoformat()}" data-date="{day.isoformat()}" data-count="{count}"'+(f' data-rank="{rank}"' if rank else '')+f' data-height="{h}" aria-label="{day.isoformat()}: {count} contributions"><title>{day.isoformat()}: {count} contributions</title>']
    # Local light bloom is a lightweight gradient, not a costly filter.
    if rank:
        out.extend([rect(x-9,bottom-h-11,w+side+18,h+17,f"url(#activity-rank-halo-{rank})"),
                    rect(x-5,y,5,front_h,f"url(#activity-rank-edge-{rank})"),
                    rect(x+w+side,y-4,5,front_h,f"url(#activity-rank-edge-{rank})",.68),
                    rect(x-6,bottom-h-7,w+side+12,18,f"url(#activity-rank-halo-{rank})")])
    # Recessed façade panels, dimensional roof trim and shadowed side planes.
    out.extend([path(box(x,y,w,front_h),f"url(#{grad})"),
                path(f"M{x+w} {y}l{side} -4v{front_h}l-{side} 4z",f"url(#{grad}-side)"),
                path(f"M{x} {y}l{side} -4h{w}l-{side} 4z",hi),
                path(box(x,y,w,front_h),"url(#activity-texture-stone)",.86),
                path(f"M{x+w} {y}l{side} -4v{front_h}l-{side} 4z","url(#activity-texture-glass)",.66),
                path(box(x,y,1,front_h),hi,.95 if rank else .74),path(box(x+w-1,y,1,front_h),"#182f48",.62),
                path(box(x+2,y+4,w-4,max(1,front_h-15)),"#132b46",.19),
                path(box(x+1,y+1,w-2,2),hi,.85),
                path(box(x+2,y+3,w-4,1),lo,.55),
                path(box(x+w+side-1,y-3,1,front_h-1),hi,.70 if rank else .40)])
    if slope:
        out.extend([path(f"M{x} {y}l{w} -12v12z",hi),
                    path(f"M{x+w} {y-12}l{side} -4v12l-{side} 4z",lo),
                    path(f"M{x} {y}l{w} -12v2l-{w} 12z","#e2e9f7",.8)])
    elif cap:
        cw=max(5,w-8);cx=center-cw//2;cy=bottom-h
        out.extend([path(box(cx,cy,cw,cap),f"url(#{grad})"),
                    path(f"M{cx+cw} {cy}l4 -3v{cap}l-4 3z",f"url(#{grad}-side)"),
                    path(f"M{cx} {cy}l4 -3h{cw}l-4 3z",hi),
                    path(box(cx,cy,cw,cap),"url(#activity-texture-glass)",.8),
                    path(box(cx,cy,1,cap),hi,.8),
                    path(box(cx+2,cy+3,max(1,cw-4),max(1,cap-5)),lo,.34),
                    path(box(cx,cy+cap-2,cw,2),hi,.62)])
        cap_lines="".join(box(cx+2,yy,max(1,cw-4),1) for yy in range(cy+5,y-3,5))
        if cap_lines:out.append(path(cap_lines,hi,.56))
        out.append(path(box(cx+1,cy+1,cw-2,1)+box(cx+1,cy+2,1,max(1,cap-4)),hi,.55))
        if cap>=12 and cw>=7:
            # Recessed mechanical louvres and a narrow bevel along the crown.
            out.append(path(box(cx+2,cy+3,cw-4,cap-6),lo,.34))
            vents="".join(box(cx+2,yy,cw-4,1) for yy in range(cy+4,y-3,3))
            if vents:out.append(path(vents,hi,.52))
            out.append(path(box(cx+cw-2,cy+2,1,cap-4),hi,.45))
    top=bottom-h
    if h>160:
        # Small rooftop antenna marks (decorative, not an additional data level).
        out.extend([rect(center,top-13,1,12,"#c4d4ea"),rect(center-5,top-19,11,11,"url(#activity-beacon-glow)"),rect(center-1,top-15,3,3,"#ffc0ae")])
    # Explicit native vector panes maintain their sharp edges at every display size.
    step=6 if w<=18 else 7
    out.append(sharp_facade(day,x,y,w,front_h,colors,count,rank))
    out.append(path(box(x+1,y+4,1,front_h-15),hi,.77))
    if rank:
        out.append(path(box(x+w-2,y+3,1,front_h-14)+box(x,y+1,w,1),hi,.90))
    side_dark=[];side_glints=[];side_div=[]
    for row,yy in enumerate(range(y+6,bottom-9,step)):
        side_dark.append(f"M{x+w+1} {yy}l{side-2} -2v4l-{side-2} 2z")
        if rng.random()<.66:side_glints.append(f"M{x+w+2} {yy}l{max(1,side-3)} -1v2l-{max(1,side-3)} 1z")
        if row%3==2:side_div.append(f"M{x+w} {yy+5}l{side} -4v1l-{side} 4z")
    if side_dark:out.append(path("".join(side_dark),"#152b44",.60))
    if side_glints:out.append(path("".join(side_glints),"#b7d9e6",.64))
    if side_div:out.append(path("".join(side_div),hi,.35))
    if h>=185 and w>=18:
        out.extend([rect(x+2,y+8,w-4,11,"#102441"),rect(x+4,y+11,w-8,2,accent),rect(x+4,y+15,w-11,2,hi)])
    out.extend([rect(x-1,bottom-11,w+2,2,hi,.7),
                rect(x,bottom-9,w,9,"#14283c"),rect(x+2,bottom-8,w-4,1,accent),
                rect(center-4,bottom-7,8,7,"#293e52"),
                rect(center-3,bottom-6,2,5,"#eac789",.85),
                rect(center+1,bottom-6,2,5,"#d5e3e6",.78),
                rect(x-2,bottom-1,w+side+3,1,hi,.76),rect(center-7,bottom-7,14,7,"url(#activity-street-glow)",.63),"</g>"])
    return "".join(out)

def lamp(slot,day):
    x=24+26*slot
    out=[f'<g id="day-{day.isoformat()}" data-date="{day.isoformat()}" data-count="0" data-height="0"><title>{day.isoformat()}: 0 contributions</title>',
         rect(x-1,345,2,27,"#90b2ca"),rect(x,346,1,25,"#456b83"),
         path(f"M{x-10} 345h20v1h-20zM{x-9} 346h1v4h-1zM{x+8} 346h1v4h-1z","#bbd0db"),
         rect(x-1,341,2,3,"#d0a6a5")]
    for dx in (-9,8):
        out.extend([rect(x+dx-6,344,13,13,"url(#activity-street-glow)",.80),rect(x+dx-1,348,3,2,"#f7dcaa")])
    out.extend([rect(x-10,370,20,2,"#314e64"),"</g>"])
    return "".join(out)

def tiles(visible,rank_by_day):
    out=['<g id="activity-calendar">',rect(0,372,800,98,"#233e5b"),rect(4,372,792,14,"#294763"),
        rect(4,372,792,2,"#6f9bc5"),rect(4,386,792,64,"#14253d"),rect(4,386,792,2,"#101b2c")]
    out.append(pixel_text(visible[0][0].strftime("%b").upper(),10,383,.010,"#e5eefc"))
    out.append(pixel_text(visible[-1][0].strftime("%b").upper(),790,383,.010,"#e5eefc","right"))
    for slot,(day,count) in enumerate(visible):
        center=24+26*slot
        rank=rank_by_day.get(day)
        fill = RANK_PALETTES[rank-1][1] if rank else "#1c3452" if count==0 else "#2b5475" if count<=2 else "#477aa7" if count<=5 else "#88bdf1"
        out.append(f'<g id="tile-{day.isoformat()}" data-date="{day.isoformat()}" data-count="{count}"'+(f' data-rank="{rank}"' if rank else '')+f'><title>{day.isoformat()}: {count} contributions</title>')
        out.extend([rect(center-11,396,22,22,fill),rect(center-11,396,22,2,"#fff",.28),rect(center-11,416,22,2,"#060d1c",.34)])
        if count:
            out.append(pixel_text(str(count),center,412,.011,"#0b1529" if rank or count>5 else "#e5eefc","center",19))
        if slot==29:
            out.append(f'<rect x="{center-12}" y="395" width="24" height="24" fill="none" stroke="#e9b46e" stroke-width="2"/>')
        out.append(pixel_text(day.strftime("%d"),center,436,.010,"#e9b46e" if slot==29 else "#a7b9d4","center"))
        out.append("</g>")
    out.append(pixel_text("TODAY",790,450,.010,"#e9b46e","right"))
    out.append(path("M758 445l3 5h-6z","#e9b46e"))
    if rank_by_day:
        out.append(pixel_text("TOP 3",536,464,.010,"#a7b9d4"))
        for i,colors in enumerate(RANK_PALETTES):
            xx=574+25*i
            out.append(rect(xx,455,9,9,colors[1]))
            out.append(pixel_text(str(i+1),xx+13,464,.010,"#dbe8f6"))
    out.append(pixel_text("LAST 30 DAYS · TALLER AND BRIGHTER = MORE CONTRIBUTIONS",10,464,.0105,"#a7b9d4"))
    out.append("</g>");return "".join(out)

def activity_css():
    return """<style>
    .activity-rain {animation:activity-rain-fall 11s steps(372) infinite;}
    .activity-flight-r {animation:activity-fly-r 42s steps(1800) infinite;}
    .activity-flight-l {animation:activity-fly-l 57s steps(1800) infinite;}
    .activity-flight-far {animation:activity-fly-r 68s steps(1800) infinite;}
    .activity-beacons {animation:activity-beacon 3.4s steps(1,end) infinite;}
    @keyframes activity-rain-fall {to {transform:translateY(372px);}}
    @keyframes activity-fly-r {from {transform:translateX(-900px);} to {transform:translateX(900px);}}
    @keyframes activity-fly-l {from {transform:translateX(900px);} to {transform:translateX(-900px);}}
    @keyframes activity-beacon {0%,85%,100% {opacity:.8;} 88%,94% {opacity:.2;}}
    @media(prefers-reduced-motion:reduce) {.activity-rain,.activity-flight-r,.activity-flight-l,.activity-flight-far,.activity-beacons {animation:none!important;}}
    </style>"""

def activity_svg(days,as_of,rank_colors=True):
    visible,total,last,streak,incomplete=summary(days,as_of)
    rank_by_day=ranks(visible) if rank_colors else {}
    peak=max(n for _,n in visible)
    title=f"GitHub activity, {total} contributions in the last 30 days, {streak}{'+' if incomplete else ''} day streak"
    out=[f'<svg xmlns="{NS}" viewBox="0 0 800 470" role="img" aria-labelledby="activity-title activity-description" shape-rendering="crispEdges"><title id="activity-title">{esc(title)}</title><desc id="activity-description">Each building and calendar tile represents one UTC date, oldest to newest. Tower height follows contribution count. Gold, teal and lavender indicate the three busiest positive days when ranking colors are enabled. {esc(visible[0][0])} through {esc(as_of)}.</desc>']
    glyph=ET.parse(ART/"pixel-glyphs.svg").getroot()
    defs="".join(fragment(e) for e in glyph)
    aircraft=fragment(ET.parse(ART/"aircraft.svg").getroot())
    materials="".join(fragment(e) for e in ET.parse(ART/"skyline-materials.svg").getroot())
    out.extend(["<defs>",defs,extra_glyphs(),aircraft,pixel_materials(),materials,window_row_defs(),
        '<clipPath id="activity-art-clip"><rect width="800" height="372"/></clipPath>',
        '<linearGradient id="activity-sky" x2="0" y2="1"><stop stop-color="#0a1121"/><stop offset=".4" stop-color="#101e33"/><stop offset="1" stop-color="#284660"/></linearGradient>',
        '<linearGradient id="activity-haze" x2="0" y2="1"><stop stop-color="#20637a" stop-opacity="0"/><stop offset="1" stop-color="#6595ae"/></linearGradient>',
        '<linearGradient id="activity-trail"><stop stop-color="#99b9d9" stop-opacity="0"/><stop offset="1" stop-color="#a7c8e9" stop-opacity=".45"/></linearGradient>',
        '<radialGradient id="activity-heading-glow"><stop stop-color="#45bcd8" stop-opacity=".23"/><stop offset=".65" stop-color="#45bcd8" stop-opacity=".15"/><stop offset="1" stop-color="#45bcd8" stop-opacity="0"/></radialGradient>',
        '<radialGradient id="activity-street-glow"><stop stop-color="#f8d79e" stop-opacity=".64"/><stop offset=".32" stop-color="#f8d79e" stop-opacity=".24"/><stop offset="1" stop-color="#f8d79e" stop-opacity="0"/></radialGradient>',
        '<radialGradient id="activity-beacon-glow"><stop stop-color="#ff9d8c" stop-opacity=".69"/><stop offset=".25" stop-color="#ff9d8c" stop-opacity=".36"/><stop offset="1" stop-color="#ff9d8c" stop-opacity="0"/></radialGradient>',
        gradient("activity-blue",*BLUE[:3]),gradient("activity-low",*LOW[:3]),gradient("activity-mid",*MID[:3]),gradient("activity-neon-face","#3c8a9d","#28566b","#1b354d"),
        gradient("activity-glass-face","#416579","#31566c","#20394f"),
        '<linearGradient id="activity-facade-shadow" x2="0" y2="1"><stop stop-color="#e4eaff" stop-opacity=".12"/><stop offset=".24" stop-color="#36536e" stop-opacity=".03"/><stop offset=".7" stop-color="#10283f" stop-opacity=".25"/><stop offset="1" stop-color="#122539" stop-opacity=".63"/></linearGradient>',
        '<radialGradient id="activity-city-glow" cx=".43" cy=".85" r=".66"><stop stop-color="#416e8d" stop-opacity=".57"/><stop offset=".65" stop-color="#2f526e" stop-opacity=".18"/><stop offset="1" stop-color="#203451" stop-opacity="0"/></radialGradient>',
        gradient("activity-far-face","#32556d","#25445d","#1b344d"),gradient("activity-middle-face","#254b65","#19344e","#102439")])
    for name,c in [("blue",BLUE),("low",LOW),("mid",MID)]+[(f"rank-{i}",c) for i,c in enumerate(RANK_PALETTES,1)]:
        if name.startswith("rank"):
            out.append(gradient(f"activity-{name}",*c[:3]))
            out.append(f'<linearGradient id="activity-rank-edge-{name[-1]}" x1="0" x2="1" y1="0" y2="0"><stop stop-color="{c[3]}" stop-opacity="0"/><stop offset="1" stop-color="{c[3]}" stop-opacity=".22"/></linearGradient>')
            out.append(f'<radialGradient id="activity-rank-halo-{name[-1]}" cx=".5" cy=".5" r=".5"><stop stop-color="{c[3]}" stop-opacity=".40"/><stop offset=".52" stop-color="{c[3]}" stop-opacity=".25"/><stop offset=".84" stop-color="{c[3]}" stop-opacity=".08"/><stop offset="1" stop-color="{c[3]}" stop-opacity="0"/></radialGradient>')
        out.append(gradient(f"activity-{name}-side",c[1],c[2],"#12283e"))
    out.extend(["</defs>",activity_css(),'<g id="activity-atmosphere" clip-path="url(#activity-art-clip)">',rect(0,0,800,372,"url(#activity-sky)")])
    out.append(pixel_clouds())
    out.append(rect(0,80,800,292,"url(#activity-city-glow)"))
    out.append(distant_skyline())
    # A single aircraft definition, three instances. Outer translate anchors the
    # reduced-motion/static scene to the reference positions.
    out.append('<g id="activity-aircraft-layer" shape-rendering="geometricPrecision">')
    for x,y,scale,cls,delay in [(296,149,.67,"activity-flight-r",-21),(52,187,-.46,"activity-flight-l",-28.5),(840,102,.27,"activity-flight-far",-34)]:
        out.append(f'<g transform="translate({x} {y})"><g class="{cls}" style="animation-delay:{delay}s"><g transform="scale({scale} {abs(scale)})"><use href="#activity-aircraft"/></g></g></g>')
    out.append("</g>")
    rain=[]
    rr=random.Random(15)
    for _ in range(40):
        x=rr.randrange(800);y=rr.randrange(370);hh=rr.choice([5,7,9])
        rain.extend([box(x,y,1,hh),box(x,y-372,1,hh)])
    out.append(f'<g id="activity-rain-layer" class="activity-rain" opacity=".34">{path("".join(rain),"#7da1c3")}</g>')
    out.append("</g>")
    out.append('<g id="activity-street-depth">'+rect(0,359,800,13,"url(#activity-haze)",.18)+rect(0,365,800,7,"#142940",.82)+rect(0,365,800,7,"url(#activity-texture-road)",.85)+rect(0,367,800,1,"#51758d",.65)+rect(0,371,800,1,"#7094b6",.80)+path("".join(box(x,369,14,1) for x in range(4,800,25)),"#7b9cad",.45)+'</g>')
    out.append('<g id="activity-day-buildings">')
    for slot,(day,n) in enumerate(visible):
        out.append(tower(day,n,slot,peak,rank_by_day.get(day)) if n else lamp(slot,day))
    out.append("</g>")
    beacons=[box(24+26*i-1,BASE_Y-tower_height(n,peak)-15,3,3) for i,(_,n) in enumerate(visible) if tower_height(n,peak)>160]
    if beacons:
        out.append('<g id="activity-beacon-lights" class="activity-beacons" opacity=".8">'+path("".join(beacons),"#f2b3a7")+"</g>")
    out.append(tiles(visible,rank_by_day))
    out.append(panel_label())
    age=(as_of-last).days if last else None
    last_line="no recent contributions" if age is None else "last contribution "+("today" if age==0 else f"{age}d ago")
    out.extend(['<g id="activity-summary">',rect(20,64,262,64,"#0b172a"),
        '<rect x="20" y="64" width="262" height="64" fill="none" stroke="#335778"/>',
        path("M20 64h262v1H20zM20 64h2v64h-2z","#77a1cc",.42),
        pixel_text("NOW",32,84,.013,"#e9b46e"),pixel_text(last_line,32,102,.012,"#e5eefc",max_width=238),
        pixel_text(f"{total} contributions · {streak}{'+' if incomplete else ''} day streak",32,119,.012,"#a7b9d4",max_width=238),
        "</g>","</svg>"])
    return compact_paths(prune_unused_symbols("".join(out)))

def about_svg():
    scene=ET.parse(ART/"about-scene.svg").getroot()
    motion=ET.parse(ART/"about-motion.svg").getroot()
    anchor=scene.find(f"./{tag('g')}[@id='about-motion-anchor']")
    insert_at=list(scene).index(anchor);scene.remove(anchor)
    defs=scene.find(tag("defs"))
    for e in motion.find(tag("defs")):defs.append(e)
    for e in motion:
        if e.tag==tag("defs"):continue
        scene.insert(insert_at,e);insert_at+=1
    return compact_paths(re.sub(r"(?m)^ +$", "", text_el(scene)))

def combined_svg(about,activity):
    a=xml(about);b=xml(activity)
    a.set("x","0");a.set("y","0");a.set("width","800");a.set("height","480")
    b.set("x","0");b.set("y","480");b.set("width","800");b.set("height","470")
    root=ET.Element(tag("svg"),{"viewBox":"0 0 800 950","role":"img","aria-label":"Monish S GitHub profile and 30-day activity skyline"})
    root.extend([a,b]);return text_el(root)

def static_svg(text):
    """CSS-free alternative retains the reference frame and all data."""
    r=xml(text)
    for parent in r.iter():
        for child in list(parent):
            if child.tag==tag("style"):parent.remove(child)
    for e in r.iter():
        if e.get("style","").startswith("animation-"):e.attrib.pop("style")
        e.attrib.pop("class",None)
    return text_el(r)

def validate_svg(svg):
    root=xml(svg)
    ids=[e.get("id") for e in root.iter() if e.get("id")]
    if len(ids)!=len(set(ids)):raise ValueError("Duplicate SVG id")
    known=set(ids)
    for e in root.iter():
        if e.tag in (tag("image"),tag("script"),tag("foreignObject")):raise ValueError("Unexpected SVG element")
        href=e.get("href")
        if href and (not href.startswith("#") or href[1:] not in known):raise ValueError("Unresolved SVG reference")
        for value in e.attrib.values():
            for target in re.findall(r"url\(([^)]+)\)",value):
                if not target.startswith("#") or target[1:] not in known:raise ValueError("Unresolved or external SVG paint reference")
    return root

def outputs(days,as_of,rank_colors=True, *, panels_only=False):
    about=about_svg();activity=activity_svg(days,as_of,rank_colors)
    all_files = {"about-dark.svg": about, "activity-dark.svg": activity}
    if not panels_only:
        all_files.update({
            "profile.svg": combined_svg(about, activity),
            "about-dark-static.svg": static_svg(about),
            "activity-dark-static.svg": static_svg(activity),
        })
    for svg in all_files.values():validate_svg(svg)
    return all_files

def write_outputs(directory,files):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    # Render/validate everything first. Each individual file is replaced atomically.
    for name,text in files.items():
        target=directory/name;data=text.encode()
        if target.exists() and target.read_bytes()==data:continue
        fd,temp=tempfile.mkstemp(dir=directory,prefix=".svg-")
        try:
            with os.fdopen(fd,"wb") as f:f.write(data)
            os.chmod(temp,0o644)
            os.replace(temp,target)
        finally:
            if os.path.exists(temp):os.unlink(temp)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture",type=Path,help="Offline JSON fixture (no network)")
    parser.add_argument("--username",default=os.environ.get("GITHUB_REPOSITORY_OWNER",""))
    parser.add_argument("--as-of",type=date.fromisoformat,help="UTC date; defaults to today")
    parser.add_argument("--out",type=Path,default=ROOT/"assets"/"sharp")
    parser.add_argument("--blue-only",action="store_true",help="Disable top-three accent colors")
    args=parser.parse_args(argv)
    try:
        if args.fixture:as_of,days=fixture(args.fixture)
        else:
            as_of=args.as_of or datetime.now(timezone.utc).date()
            days=fetch_activity(args.username,os.environ.get("GITHUB_TOKEN",""),as_of)
        result = outputs(days, as_of, not args.blue_only, panels_only=True)
        write_outputs(args.out, result)
        _,total,_,streak,_=summary(days,as_of)
        print(f"Generated {len(result)} SVGs for {as_of}: {total} contributions, {streak}-day streak.")
        return 0
    except (ValueError,RuntimeError,OSError) as exc:
        print(f"Profile generation failed: {exc}",file=sys.stderr);return 1

if __name__=="__main__":sys.exit(main())
