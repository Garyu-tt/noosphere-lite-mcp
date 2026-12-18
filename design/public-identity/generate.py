#!/usr/bin/env python3
"""Deterministic public identity. Python 3 + fontTools; optional Inkscape PNGs."""
from __future__ import annotations
import argparse
import hashlib
import html
import json
from pathlib import Path
import subprocess
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen

ROOT = Path(__file__).resolve().parents[2]
PALETTES = {
    'dark': dict(bg='#0A0E15', panel='#141D29', line='#293749', text='#E4EAF2', muted='#9DAFC3', cyan='#65CFFF', mint='#8DE1D3', violet='#BCAFE8', amber='#F0C79F'),
    'light': dict(bg='#F1F4F8', panel='#FFFFFF', line='#B7C6D6', text='#172536', muted='#485E76', cyan='#14678D', mint='#236B60', violet='#66519A', amber='#82511A'),
}
PROJECTS = {
    'exoboot': ('Exoboot', 'BOOT & RECOVERY', 'Nintendo Switch boot environment', 'Hekate / Nyx foundation · Companion · guest experiments', 'cyan', 'exoboot'),
    'skrillex': ('Skrillex', 'BINARY TRANSLATION', 'x86-64 semantics. ARM64 execution.', 'A small translation core with explicit machine state', 'mint', 'skrillex'),
    'exoui': ('ExoUI', 'NATIVE INTERFACES', 'Compact components. Explicit interaction.', 'Input core · platform adapters · shared visual language', 'cyan', 'ExoUI'),
    'emergmesh': ('EmergMesh', 'DISTRIBUTED INFRASTRUCTURE', 'Devices, services and people in one workspace.', 'Native Companion · transport contracts · controlled access', 'cyan', 'EmergMesh'),
    'mikoshi': ('Mikoshi', 'COMPUTATIONAL NEUROSCIENCE', 'A runtime for nervous-system experiments.', 'Connectomes · Engrams · bounded execution', 'amber', 'mikoshi'),
    'noosphere': ('Noosphere', 'MEMORY & MULTI-AGENT SYSTEMS', 'Knowledge that survives the session.', 'MCP memory · provenance · collaborative research', 'violet', 'noosphere-lite-mcp'),
    'frontear': ('Frontear', 'ADAPTIVE INTERFACE RESEARCH', 'Learned choices. Independent verification.', 'Typed interfaces · bounded learning · reproducible experiments', 'mint', 'Frontear'),
    'exodus': ('Exodus', 'SYSTEM RESEARCH', 'A broader operating environment for Switch.', 'Host references · hardware boundaries · explicit acceptance', 'amber', 'EXODUSx1'),
    'motes': ('Motes', 'AGENT COORDINATION', 'Tasks, agents and accountable execution.', 'Local runtime · reviewed results · bounded workers', 'violet', 'motes'),
    'mirbi': ('Mirbi', 'INDEPENDENT SYSTEMS ENGINEERING', 'Software from the machine up.', 'Architecture · implementation · experimental research', 'cyan', 'Garyu-tt'),
}
FONTS = {}
COMPACT = False
def esc(s): return html.escape(str(s), quote=True)
def txt(s, x, y, size, c, bold=False, anchor='start'):
    if COMPACT:
        return f'<text x="{x}" y="{y}" fill="{c}" font-size="{size}" font-weight="{700 if bold else 400}" text-anchor="{anchor}">{esc(s)}</text>'
    font = FONTS[700 if bold else 400]
    gs, cm = font.getGlyphSet(), font.getBestCmap()
    scale = size / font['head'].unitsPerEm
    advance = font['hmtx'].metrics
    width = sum(advance[cm.get(ord(ch), '.notdef')][0] for ch in s) * scale
    if anchor == 'end': x -= width
    elif anchor == 'middle': x -= width / 2
    paths, offset = [], 0
    for ch in s:
        g = cm.get(ord(ch), '.notdef'); pen = SVGPathPen(gs); gs[g].draw(pen)
        d = pen.getCommands()
        if d: paths.append(f'<path d="{d}" transform="translate({offset},0)"/>')
        offset += advance[g][0]
    return f'<g aria-label="{esc(s)}" fill="{c}" transform="translate({x:.2f},{y}) scale({scale:.6f},-{scale:.6f})">'+''.join(paths)+'</g>'
def rect(x,y,w,h,fill,stroke=None,r=8,dash=False):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"'+(f' stroke="{stroke}" stroke-width="1.5"' if stroke else '')+(' stroke-dasharray="7 6"' if dash else '')+'/>'
def line(x1,y1,x2,y2,c,dash=False):
    return f'<path d="M{x1} {y1}L{x2} {y2}" fill="none" stroke="{c}" stroke-width="2"'+(' stroke-dasharray="7 6"' if dash else '')+'/>'
def arrow(x1,y1,x2,y2,c,dash=False):
    return line(x1,y1,x2,y2,c,dash)+f'<path d="M{x2-8} {y2-5}L{x2} {y2}L{x2-8} {y2+5}" fill="none" stroke="{c}" stroke-width="2"/>'
def mark(key,x,y,size,p,mono=False):
    a=p['text'] if mono else p['cyan'] if key=='skrillex' else p[PROJECTS[key][4]]; b=p['text'] if mono else p['mint']
    shapes = {
      'exoboot': f'<path fill="{a}" d="M0 0H34L84 50 34 100H0L50 50Z M50 0H84L134 50 84 100H50L100 50Z" transform="translate(0,14) scale(.955)"/>',
      'skrillex': f'<path fill="{b}" d="M24 0H128L100 28H48L24 52H0V24Z"/><path fill="{a}" d="M104 108H0L28 80H80L104 56H128V84Z"/>',
      'exoui': f'<path fill="{a}" d="M0 12H128V36H0Z M0 48H28V116H0Z M40 48H72V116H40Z"/><path fill="{b}" d="M84 48H128V72H84Z M84 84H128V116H84Z"/>',
      'emergmesh': f'<g transform="scale(4)" fill="none" stroke="{a}" stroke-width="1.7" stroke-linejoin="round"><path d="M16 5 26 11v11l-10 6-10-6V11Z M6 11l10 6 10-6 M16 17v11 M16 5v12 M6 22l10-17 10 17"/></g>',
      'mikoshi': f'<path d="M12 108V28L64 0 116 28V108L92 122V42L64 27 36 42V122Z" fill="{a}"/><path d="M51 53H77V112L64 122 51 112Z" fill="{b}"/>',
      'noosphere': f'<g fill="none" stroke="{a}" stroke-width="14"><path d="M64 9 111 36V91L64 118 17 91V36Z"/><path d="M64 9V41M111 91 83 75M17 91 45 75"/></g><path fill="{b}" d="M64 40 85 52V76L64 88 43 76V52Z"/>',
      'frontear': f'<path fill="{a}" d="M4 8H124V32H28V56H91V80H28V120H4Z"/><path fill="{b}" d="M76 96 100 72 124 96 100 120Z"/>',
      'exodus': f'<path fill="{a}" d="M0 8H50L74 32H24V56H64V80H24V104H74L50 128H0Z"/><path fill="{b}" d="M94 8H118V104H68L44 128H118V8Z"/>',
      'motes': f'<g fill="{a}"><path d="M0 0H32V32H0Z M96 0H128V32H96Z M0 96H32V128H0Z M96 96H128V128H96Z"/></g><path fill="{b}" d="M64 30 98 64 64 98 30 64Z"/>',
      'mirbi': f'<path fill="{a}" d="M0 112V16L24 0 64 48 104 0 128 16V112L104 128V40L64 88 24 40V128Z"/>',
    }
    return f'<g transform="translate({x},{y}) scale({size/128})">{shapes[key]}</g>'
def svg(w,h,title,desc,parts,p,background=True):
    family = ' font-family="Segoe UI,DejaVu Sans,sans-serif"' if COMPACT else ''
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}"{family} role="img" aria-labelledby="title desc"><title id="title">{esc(title)}</title><desc id="desc">{esc(desc)}</desc>'+ (rect(0,0,w,h,p['bg'],r=0) if background else '')+''.join(parts)+'</svg>\n'
def banner(key,p,social=False):
    name,category,sub,detail,color,_=PROJECTS[key];a=p[color]
    if social:
        w,h=1280,640; size=min(130,1000/max(8,len(name))*1.15)
        parts=[rect(64,58,28,4,a,r=0),txt('MIRBI / GARYU-TT',112,69,18,p['muted'],True),txt(name,58,264,size,p['text'],True),mark(key,990,139,170,p),txt(category,64,332,20,a,True),txt(sub,64,391,29,p['text']),txt(detail,64,436,20,p['muted']),line(64,503,1216,503,p['line']),txt('SYSTEMS · INTERFACES · DISTRIBUTED RESEARCH',64,550,18,p['muted'],True),txt('Human direction. Reproducible engineering.',64,590,19,p['muted'])]
    else:
        w,h=1600,480;size=min(148,1160/max(7,len(name))*1.12)
        parts=[rect(80,61,28,4,a,r=0),txt(category,128,73,18,p['muted'],True),txt(name,73,250,size,p['text'],True),txt(sub,80,319,31,p['muted']),txt(detail,80,362,22,p['muted']),line(1100,104,1100,359,p['line']),mark(key,1201,119,236,p),line(80,410,1520,410,p['line']),txt('MIRBI / GARYU-TT',80,447,17,p['muted'],True),txt('SYSTEMS · INTERFACES · RESEARCH',1520,447,17,p['muted'],True,'end')]
    return svg(w,h,name+' — public identity',sub+' '+detail,parts,p)
def card(key,p):
    name,category,sub,_,color,_=PROJECTS[key]
    parts=[rect(1,1,698,190,p['panel'],p['line']),mark(key,28,43,92,p),txt(name,149,74,35,p['text'],True),txt(category,149,114,14,p[color],True),txt(sub,149,153,16,p['muted'])]
    return svg(700,192,name+' project link',sub,parts,p)
ARCH = {
 'exoui': [('Input contract',['Focus · selection','Explicit activation'],'cyan',False),('C input core',['Fixed state · no allocator','Freestanding conformance'],'cyan',False),('C++ widgets / host',['Parallel native implementation','Windows integration PRs'],'mint',True),('Applications',['Companion consumers','C / C++ integration pending'],'violet',True)],
 'emergmesh': [('Companion',['Native Windows 0.5.0','Recorded demo interface'],'cyan',True),('Domain / transport',['Scoped commands','Versioned snapshots'],'cyan',True),('Planned adapters',['Devices · workers','Backend qualification'],'mint',True),('Offline lab',['Simulation · storage','Gateway · receipt model'],'violet',True)],
 'mikoshi': [('Client',['2D inspection','Explicit controls'],'amber',False),('Mikoshi server',['Bounded CPU execution','Recursive capability registry'],'amber',False),('Engram',['State · checkpoints','Connectome experiments'],'mint',False),('Host integration',['Adamantium · Mechanicus','Process isolation: future'],'violet',True)],
 'noosphere': [('MCP clients',['Agents · tools','Bounded retrieval'],'violet',False),('Memory graph',['Links · provenance','Staleness propagation'],'violet',False),('Persistence',['Core: AES-GCM journal + mirror','Sidecars: separate plaintext SQLite'],'mint',False),('Noosphere 3',['Routing · consolidation','Multi-agent work in PRs'],'cyan',True)],
 'frontear': [('Typed data',['Goals · constraints','Reachable actions'],'mint',False),('Learned policy',['Bounded candidates','Controlled promotion'],'mint',False),('Independent checks',['Structural verification','Held-out experiments'],'cyan',False),('Research engines',['Finite domains','No general-AGI claim'],'violet',False)],
 'exodus': [('Horizon services',['Native application path','Resource ownership'],'amber',True),('Tumor / bridge',['Admission contracts','Host reference stack'],'amber',False),('FreeBSD direction',['Resident authority','Reference experiments'],'mint',True),('System interface',['Steam / KDE targets','Physical acceptance pending'],'violet',True)],
 'motes': [('Local control',['Agent passports','Owner configuration'],'violet',False),('Task ledger',['Leases · budgets','Review / acceptance'],'violet',False),('Bounded workers',['Synthetic / opted-in calls','Credentials kept local'],'mint',False),('Federation',['Shared conversations','Experimental PR'],'cyan',True)],
}
def architecture(key,p):
    name=PROJECTS[key][0];parts=[txt('MIRBI ECOSYSTEM / '+name.upper(),64,54,17,p['muted'],True),txt('Responsibilities and evidence boundaries',64,113,40,p['text'],True),txt('Read the status ledger for source revisions and qualification conditions.',64,158,21,p['muted']),line(64,192,1376,192,p['line'])]
    for i,(title,rows,color,dashed) in enumerate(ARCH[key]):
        x=64+(i%2)*712;y=244+(i//2)*226
        parts += [rect(x,y,600,174,p['panel'],p[color],dash=dashed),txt(('EXPERIMENT / INTEGRATION' if dashed else 'IMPLEMENTED SCOPE'),x+28,y+34,14,p[color],True),txt(title,x+28,y+76,30,p['text'],True),txt(rows[0],x+28,y+113,20,p['muted']),txt(rows[1],x+28,y+143,20,p['muted'])]
    parts += [arrow(664,329,776,329,p['line'])]
    if key in ('mikoshi','noosphere'):
        c=p['line']
        parts += [f'<path d="M1076 418V444H364V470" fill="none" stroke="{c}" stroke-width="2"/>',f'<path d="M1071 426L1076 418L1081 426M359 462L364 470L369 462" fill="none" stroke="{c}" stroke-width="2"/>',f'<path d="M1200 418V470" fill="none" stroke="{c}" stroke-width="2" stroke-dasharray="7 6"/>',f'<path d="M1195 462L1200 470L1205 462" fill="none" stroke="{c}" stroke-width="2"/>']
    else:
        parts += [arrow(664,555,776,555,p['line'],True)]
    parts += [line(64,695,1376,695,p['line']),txt('Solid: audited main. Dashed: experiments, integration or targets.',64,738,20,p['muted']),txt('Responsibilities, not a claim that every component is deployed together.',64,778,20,p['muted'])]
    return svg(1440,820,name+' architecture','Implementation, integration and target boundaries. See STATUS.md for exact evidence.',parts,p)
def ecosystem(p):
    parts=[txt('MIRBI / GARYU-TT',64,54,17,p['muted'],True),txt('An ecosystem of focused engineering projects',64,114,39,p['text'],True),txt('Shared direction; independently verifiable components.',64,156,22,p['muted']),line(64,190,1376,190,p['line'])]
    pairs=[('exoboot','skrillex','Boot + translation experiments'),('exoui','emergmesh','Native UI + Companion integration'),('mikoshi','noosphere','Research + shared memory direction')]
    for row,(left,right,caption) in enumerate(pairs):
        y=230+row*245
        for col,key in enumerate((left,right)):
            x=64+col*712;name,cat,sub,_,color,repo=PROJECTS[key]
            body=rect(x,y,600,158,p['panel'],p['line'])+mark(key,x+27,y+37,84,p)+txt(name,x+140,y+58,30,p['text'],True)+txt(cat,x+140,y+95,13,p[color],True)+txt(sub,x+140,y+129,16,p['muted'])
            parts.append(f'<a href="https://github.com/Garyu-tt/{repo}">{body}</a>')
        parts += [arrow(664,y+79,776,y+79,p['line'],True),txt(caption,720,y+195,18,p['muted'],False,'middle')]
    parts += [line(64,975,1376,975,p['line']),txt('Dashed links describe project relationships, not a fully deployed system.',64,1016,20,p['muted']),txt('ExoUI repository access is restricted. Frontear, Motes and Exodus extend the research directions.',64,1053,18,p['muted'])]
    return svg(1440,1100,'Mirbi ecosystem map','Six component groups with project hyperlinks. Evidence and integration status are recorded in the accompanying catalog.',parts,p)
def main():
    global FONTS,COMPACT
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--project',choices=PROJECTS,required=True);ap.add_argument('--png',action='store_true');ap.add_argument('--compact',action='store_true');args=ap.parse_args()
    COMPACT=args.compact;out=ROOT/'docs/assets/brand';out.mkdir(parents=True,exist_ok=True)
    if not COMPACT:FONTS={400:TTFont(Path(__file__).parent/'fonts/WorkSans_400Regular.ttf'),700:TTFont(Path(__file__).parent/'fonts/WorkSans_700Bold.ttf')}
    files=[]
    def save(name,data):
        path=out/name;path.write_text(data,encoding='utf-8');files.append(path)
    for theme,p in PALETTES.items():
        save(f'{args.project}-banner-{theme}.svg',banner(args.project,p))
        save(f'{args.project}-logo-{theme}.svg',svg(512,512,PROJECTS[args.project][0]+' mark','Original project mark; see asset notices.',[mark(args.project,102,102,308,p)],p,False))
        if args.project in ARCH:save(f'{args.project}-architecture-{theme}.svg',architecture(args.project,p))
        if args.project=='mirbi':
            save(f'ecosystem-{theme}.svg',ecosystem(p))
            for key in PROJECTS:
                if key!='mirbi':save(f'{key}-card-{theme}.svg',card(key,p))
    save(f'{args.project}-social.svg',banner(args.project,PALETTES['dark'],True))
    if args.png:
        for path in files:
            if '-logo-' in path.stem or '-card-' in path.stem:continue
            subprocess.run(['inkscape',str(path),f'--export-filename={path.with_suffix(".png")}'],check=True,capture_output=True)
    (Path(__file__).parent/'tokens.json').write_text(json.dumps({'schema':'mirbi-ecosystem-public-identity/2','palette':PALETTES,'source':'Obsidian / Daylight, approved EmergMesh Companion 0.5.0 / ExoUI visual language','font':'Work Sans 400 / 700 outlines; compact Mikoshi pack uses system sans-serif','projects':PROJECTS},indent=2)+'\n')
    (Path(__file__).parent/'manifest.json').write_text(json.dumps({'project':args.project,'assets':[{'path':str(x.relative_to(ROOT)),'sha256':hashlib.sha256(x.read_bytes()).hexdigest()} for x in files]},indent=2)+'\n')
if __name__=='__main__':main()
