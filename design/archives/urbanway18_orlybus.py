# Iveco Urbanway 18 (17,91 m), livrée RATP/IDFM de la ligne OrlyBus — profil côté portes, avant à droite.
# Unités : cm ; sol à y = GY. Cotes constructeur : longueur, essieux, porte-à-faux, roues.
# Portes, vitres, soufflet, bandes : relevés sur la photo de profil du n°4472 (Commons, 24-06-2024), calés sur l'empattement.
L=1791; A3=317; A2=984.5; A1=1520; GY=336; R=47.8
BS=A3+373; BE=A3+541
def y(h): return round(GY-h,1)
o=[]; a=o.append
a('''<defs>
<linearGradient id="gB" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F6F4EC"/><stop offset="0.75" stop-color="#E9E6DC"/><stop offset="1" stop-color="#CFCBC0"/></linearGradient>
<linearGradient id="gBand" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#C6C3BA"/><stop offset="1" stop-color="#AFACA3"/></linearGradient>
<linearGradient id="gRoof" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="#D6D3CA"/></linearGradient>
<linearGradient id="gJ" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#58CDB2"/><stop offset="1" stop-color="#2C9A83"/></linearGradient>
<linearGradient id="gG" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3A4B47"/><stop offset="0.5" stop-color="#1C2725"/><stop offset="1" stop-color="#101716"/></linearGradient>
<linearGradient id="gDG" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#CDEEDD"/><stop offset="1" stop-color="#8CCBB2"/></linearGradient>
<linearGradient id="gF" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2A2A2A"/><stop offset="1" stop-color="#0C0C0C"/></linearGradient>
<linearGradient id="gFr" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5A4E43"/><stop offset="0.5" stop-color="#2E2722"/><stop offset="1" stop-color="#4A4037"/></linearGradient>
<linearGradient id="gFold" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3F3A34"/><stop offset="0.45" stop-color="#B9B1A3"/><stop offset="0.6" stop-color="#8E877B"/><stop offset="1" stop-color="#2F2B27"/></linearGradient>
<radialGradient id="gT" cx="0.5" cy="0.5" r="0.5"><stop offset="0.55" stop-color="#101010"/><stop offset="0.8" stop-color="#2E2E2E"/><stop offset="1" stop-color="#0A0A0A"/></radialGradient>
<radialGradient id="gRim" cx="0.4" cy="0.35" r="0.75"><stop offset="0" stop-color="#F2F2EF"/><stop offset="0.6" stop-color="#BDBDB8"/><stop offset="1" stop-color="#7C7B76"/></radialGradient>
<radialGradient id="gSh" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="#000" stop-opacity="0.7"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>
</defs>''')
# ombre au sol
a(f'<ellipse cx="{L/2}" cy="{GY+3}" rx="{L/2+30}" ry="11" fill="url(#gSh)"/>')
# caissons de toit (climatisation) : arrière au-dessus de l'essieu 3, avant au-dessus de l'essieu 1
for x0,x1 in ((A3-100,A3+190),(A1-230,A1+130)):
    a(f'<path d="M{x0+18} {y(306.6)}H{x1-18}Q{x1} {y(306.6)} {x1} {y(295)}V{y(289)}H{x0}V{y(295)}Q{x0} {y(306.6)} {x0+18} {y(306.6)}Z" fill="url(#gRoof)" stroke="#8F8C84" stroke-width="0.8"/>')
    a(f'<path d="M{x0+12} {y(304.6)}H{x1-12}" stroke="#FFFFFF" stroke-width="1" opacity="0.9"/>')
    a('<path d="'+''.join(f'M{x0+40+k*90} {y(305)}V{y(290)}' for k in range(int((x1-x0-60)//90)+1))+'" stroke="#A5A29A" stroke-width="0.8"/>')
    for k in range(int((x1-x0-60)//90)):
        gx=x0+52+k*90
        a(f'<rect x="{gx}" y="{y(302)}" width="66" height="8" rx="2" fill="#8E8B84"/>'+'<path d="'+''.join(f'M{gx+4+j*6} {y(301)}v6' for j in range(10))+'" stroke="#4E4C47" stroke-width="1.3"/>')
    a(f'<rect x="{x0}" y="{y(290.5)}" width="{x1-x0}" height="2" fill="#000" opacity="0.18"/>')
# caisses : toit blanc, filet jade, bandeau noir, flanc crème, bande grise, bas de caisse
def shell(x0,x1,front=False,rear=False):
    rf=26 if front else 3; rr=14 if rear else 3
    a(f'<path d="M{x0+rr} {y(291)}H{x1-rf}Q{x1} {y(291)} {x1} {y(266)}V{y(42)}Q{x1} {y(27)} {x1-16} {y(27)}H{x0+12}Q{x0} {y(27)} {x0} {y(40)}V{y(278)}Q{x0} {y(291)} {x0+rr} {y(291)}Z" fill="url(#gB)" stroke="#111" stroke-width="1.4"/>')
    w=x1-x0
    a(f'<rect x="{x0+1}" y="{y(291)}" width="{w-(rf if front else 2)}" height="10" fill="url(#gRoof)"/>')
    a(f'<rect x="{x0+1}" y="{y(281)}" width="{w-(10 if front else 2)}" height="13" fill="url(#gJ)"/>')
    a(f'<path d="M{x0+1} {y(280.4)}H{x1-8}" stroke="#BFF2E3" stroke-width="0.9" opacity="0.8"/>')
    a(f'<rect x="{x0+1}" y="{y(268)}" width="{w-2}" height="{268-126}" fill="url(#gF)"/>')
    a(f'<path d="M{x0+1} {y(126)}H{x1-1}" stroke="#FFFFFF" stroke-width="1.2" opacity="0.9"/>')
    a(f'<rect x="{x0+1}" y="{y(92)}" width="{w-2}" height="17" fill="url(#gBand)"/>')
    a(f'<path d="M{x0+1} {y(75)}H{x1-1}" stroke="#7F7C74" stroke-width="0.9"/><path d="M{x0+1} {y(73.8)}H{x1-1}" stroke="#FFFFFF" stroke-width="0.8" opacity="0.7"/>')
    a(f'<rect x="{x0+1}" y="{y(36)}" width="{w-2}" height="9" fill="#000" opacity="0.18"/>')
shell(0,BS,rear=True); shell(BE,L,front=True)
# soufflet plissé
a(f'<rect x="{BS-2}" y="{y(293)}" width="{BE-BS+4}" height="{293-30}" fill="#2B2825"/>')
n=24; fw=(BE-BS)/n
for k in range(n): a(f'<rect x="{BS+k*fw:.1f}" y="{y(292)}" width="{fw:.1f}" height="{292-34}" fill="url(#gFold)"/>')
a(f'<rect x="{BS-2}" y="{y(293)}" width="{BE-BS+4}" height="7" fill="#1A1816"/><rect x="{BS-2}" y="{y(40)}" width="{BE-BS+4}" height="10" fill="#1A1816"/>')
a(f'<rect x="{BS-3}" y="{y(293)}" width="5" height="{293-30}" fill="#141414"/><rect x="{BE-2}" y="{y(293)}" width="5" height="{293-30}" fill="#141414"/>')
# vitres : joint noir, vitrage teinté, vasistas, reflet
def win(x0,x1,hop=True):
    a(f'<rect x="{x0}" y="{y(240)}" width="{x1-x0}" height="{240-130}" rx="7" fill="#070707"/>')
    a(f'<rect x="{x0+3}" y="{y(237)}" width="{x1-x0-6}" height="{237-133}" rx="5" fill="url(#gG)" stroke="#4A5653" stroke-width="0.7"/>')
    if hop:
        a(f'<rect x="{x0+7}" y="{y(234)}" width="{x1-x0-14}" height="19" rx="4" fill="#0B1110" stroke="#56635F" stroke-width="0.8"/>')
    a(f'<path d="M{x0+(x1-x0)*0.55:.1f} {y(212)}l26 0l-42 76l-26 0Z" fill="#FFFFFF" opacity="0.06"/><path d="M{x0+(x1-x0)*0.55+34:.1f} {y(212)}l9 0l-42 76l-9 0Z" fill="#FFFFFF" opacity="0.05"/>')
# portes louvoyantes : cadre bronze, deux vantaux, vitre haute, panneau bas teinté jade, bouton
def door(x0,x1,buttons=True):
    a(f'<rect x="{x0-3}" y="{y(247)}" width="{x1-x0+6}" height="{247-30}" fill="#0A0A0A"/>')
    m=(x0+x1)/2
    for u,v in ((x0,m-0.8),(m+0.8,x1)):
        a(f'<rect x="{u}" y="{y(244)}" width="{v-u}" height="{244-33}" rx="2.5" fill="url(#gFr)"/>')
        a(f'<rect x="{u+5}" y="{y(239)}" width="{v-u-10}" height="{239-124}" rx="2" fill="url(#gG)" stroke="#6B5E52" stroke-width="0.7"/>')
        a(f'<rect x="{u+5}" y="{y(120)}" width="{v-u-10}" height="{120-39}" rx="2" fill="url(#gG)" stroke="#6B5E52" stroke-width="0.7"/>')
        a(f'<path d="M{u+5} {y(78)}H{v-5}" stroke="#4A5653" stroke-width="0.9"/>')
        a(f'<path d="M{u+24} {y(232)}l12 0l-20 56l-12 0Z" fill="#FFFFFF" opacity="0.08"/>')
    if buttons:
        a(f'<circle cx="{m-9}" cy="{y(124)}" r="4.6" fill="#1E7F6B"/><circle cx="{m-9}" cy="{y(124)}" r="3.2" fill="#6FE0C4"/><circle cx="{m+9}" cy="{y(124)}" r="4.6" fill="#1E7F6B"/><circle cx="{m+9}" cy="{y(124)}" r="3.2" fill="#6FE0C4"/>')
    a(f'<rect x="{x0-3}" y="{y(33)}" width="{x1-x0+6}" height="4.5" fill="#8C8A84"/>')
# arrière : capot moteur, grille, feu
a(f'<rect x="1.5" y="{y(268)}" width="88" height="{268-126}" fill="#0B0B0B"/>')
a(f'<rect x="24" y="{y(222)}" width="42" height="52" rx="3" fill="#1D1D1D" stroke="#3A3A3A" stroke-width="0.8"/>')
a('<path d="'+''.join(f'M27 {y(h)}H63' for h in range(175,221,5))+'" stroke="#4A4A4A" stroke-width="1.4"/>')
a(f'<path d="M3.5 {y(238)}V{y(96)}" stroke="#C62B22" stroke-width="5" stroke-linecap="round"/><path d="M3 {y(236)}V{y(150)}" stroke="#FF7A6E" stroke-width="1.2" opacity="0.7"/>')
win(A3-206,A3-91); win(A3-82,A3+66)
# girouette latérale à diodes
def giro(x0,x1,dest):
    # afficheur à diodes sur toute la largeur du haut de vitre
    u=x0+6; w=x1-x0-12
    a(f'<rect x="{u}" y="{y(235)}" width="{w}" height="22" rx="3" fill="#050505" stroke="#3B3B3B" stroke-width="0.8"/>')
    a(f'<rect x="{u+4}" y="{y(232)}" width="24" height="16" rx="2" fill="#B5202A"/>')
    a(f'<text x="{u+30+(w-30)/2}" y="{y(218)}" text-anchor="middle" font-size="{min(13.5,round((w-38)/(len(dest)*0.56),1))}" font-weight="700" fill="#FF9A1F" font-family="Arial, Helvetica, sans-serif">{dest}</text>')
giro(A3-82,A3+66,'Denfert-Rochereau')
door(A3+151,A3+281)
# montant avant du soufflet (côté caisse avant) et vitres
a(f'<rect x="{BE+6}" y="{y(240)}" width="40" height="{240-130}" rx="5" fill="#070707"/><rect x="{BE+12}" y="{y(175)}" width="28" height="38" rx="3" fill="#1C1C1C" stroke="#444" stroke-width="0.8"/><circle cx="{BE+26}" cy="{y(152)}" r="6" fill="#2A2A2A" stroke="#555" stroke-width="0.8"/>')
win(A2-76,A2+86); door(A2+112,A2+242)
win(A2+254,A2+430); win(A2+438,A1+74)
giro(A2+438,A1+74,'Orly 4')
door(A1+84,A1+214,buttons=False)
# face avant vue de côté : angle de caisse, montant jade, pare-brise galbé, bandeau jade sous pare-brise, bouclier
FX=A1+218   # fin de la porte 1
a(f'<path d="M{FX} {y(291)}H{L-30}Q{L-6} {y(289)} {L-4} {y(262)}L{L-1} {y(60)}Q{L} {y(30)} {L-18} {y(27)}H{FX}Z" fill="url(#gB)" stroke="#111" stroke-width="1.2"/>')
a(f'<path d="M{FX} {y(291)}H{L-30}Q{L-9} {y(289)} {L-6} {y(270)}H{FX}Z" fill="url(#gJ)"/>')
a(f'<path d="M{FX+13} {y(270)}H{L-8}Q{L-4.5} {y(262)} {L-4} {y(250)}L{L-2.4} {y(140)}H{FX+13}Z" fill="url(#gG)"/>')

a(f'<path d="M{FX+28} {y(246)}l10 0l-26 96l-10 0Z" fill="#FFFFFF" opacity="0.09"/><path d="M{L-9} {y(246)}L{L-7} {y(146)}" stroke="#FFFFFF" stroke-width="1.2" opacity="0.3"/>')
a(f'<rect x="{FX}" y="{y(291)}" width="13" height="{291-126}" fill="url(#gJ)"/><path d="M{FX+1.2} {y(290)}V{y(128)}" stroke="#A8F0DD" stroke-width="0.9" opacity="0.8"/><path d="M{FX+12.4} {y(270)}V{y(140)}" stroke="#1E6F5E" stroke-width="0.9"/>')
a(f'<path d="M{FX} {y(140)}H{L-2.4}L{L-2} {y(124)}H{FX}Z" fill="url(#gJ)"/><path d="M{FX} {y(139.4)}H{L-3}" stroke="#A8F0DD" stroke-width="0.8" opacity="0.8"/>')
a(f'<path d="M{FX} {y(75)}H{L-1}" stroke="#7F7C74" stroke-width="0.9"/>')
a(f'<rect x="{L-25}" y="{y(101)}" width="22" height="21" rx="6" fill="#DADAD6" stroke="#333" stroke-width="0.9"/><circle cx="{L-14}" cy="{y(90.5)}" r="6" fill="#F7F7F2" stroke="#666" stroke-width="0.8"/><circle cx="{L-15.5}" cy="{y(92)}" r="1.8" fill="#FFFFFF"/>')
a(f'<circle cx="{L-13}" cy="{y(57)}" r="4.2" fill="#EDEDE8" stroke="#555" stroke-width="0.8"/>')
a(f'<path d="M{L-40} {y(40)}H{L-4}" stroke="#55534E" stroke-width="2.2"/>')
# pictogrammes d'accessibilité (disques bleus) sur l'angle avant
for h in (112,97):
    a(f'<circle cx="{FX+12}" cy="{y(h)}" r="6.2" fill="#1F5FBF" stroke="#FFFFFF" stroke-width="0.8"/><circle cx="{FX+12}" cy="{y(h+2.6)}" r="1.3" fill="#FFF"/><path d="M{FX+12} {y(h+0.8)}v4.2" stroke="#FFF" stroke-width="1.4" stroke-linecap="round"/>')
# pas de rétroviseur (choix de Julien du 12 novembre 2026)


# marquages du bandeau : numéro de parc, mention de l'autorité (texte simple)
for x in (A3-196,BE+10):
    a(f'<rect x="{x}" y="{y(262)}" width="30" height="12" rx="1.5" fill="#F2F2F2"/><text x="{x+15}" y="{y(252.4)}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#111" font-family="Arial, Helvetica, sans-serif">4472</text>')
for x,anc in ((A3-8,"middle"),(A2-70,"start")):
    a(f'<text x="{x}" y="{y(249.5)}" text-anchor="{anc}" font-size="15" font-weight="700" fill="#FFFFFF" font-family="Arial, Helvetica, sans-serif">île<tspan font-weight="400">de</tspan>France <tspan font-size="10.5" font-weight="400">mobilités</tspan></text>')
# filet décoratif blanc du bandeau noir
for x0,x1 in ((A3-70,BS-12),(A2-150,A1+70)):
    a(f'<path d="M{x0} {y(265.6)}H{x1}" stroke="#FFFFFF" stroke-width="0.7" opacity="0.6"/>')
a(f'<text x="{A2+345}" y="{y(99)}" text-anchor="middle" font-size="22" font-weight="700" fill="#D2342A" font-family="Arial, Helvetica, sans-serif">OrlyBus</text>')
# marquages de flanc en texte simple

a(f'<text x="{A2-2}" y="{y(109.5)}" text-anchor="middle" font-size="14" font-weight="700" letter-spacing="0.5" fill="#2B2B2B" font-family="Arial, Helvetica, sans-serif">Paris <tspan fill="#D2342A">←→</tspan> Aéroport <tspan fill="#D2342A" font-size="11" letter-spacing="1.6">DIRECT</tspan></text>')
# joints de carrosserie (ombre + reflet), trappes, feux de gabarit, autocollant
seams=(90,A3-80,A3+146,A3+286,BE+50,A2-88,A2+108,A2+246,A2+340,A2+434,A1+80,A1+218)
a('<path d="'+''.join(f'M{x} {y(125)}V{y(29)}' for x in seams)+'" stroke="#8E8B83" stroke-width="0.9"/>')
a('<path d="'+''.join(f'M{x+1} {y(125)}V{y(29)}' for x in seams)+'" stroke="#FFFFFF" stroke-width="0.7" opacity="0.7"/>')
for x,w in ((A3-190,62),(A2+268,56),(A2+372,60)):
    a(f'<rect x="{x}" y="{y(70)}" width="{w}" height="34" rx="3" fill="none" stroke="#8E8B83" stroke-width="0.9"/><rect x="{x+w-9}" y="{y(55)}" width="5" height="5" rx="1" fill="#55534E"/>')
for x in (70,A3+98,A3+300,BE+26,A2+92,A2+326,A1-96):
    a(f'<rect x="{x}" y="{y(60)}" width="11" height="5.5" rx="1.5" fill="#F08A24" stroke="#9A5512" stroke-width="0.5"/>')
# passages de roue (jonc sombre) et roues
for ax in (A3,A2,A1):
    a(f'<path d="M{ax-66} {y(27)}V{y(50)}A66 56 0 0 1 {ax+66} {y(50)}V{y(27)}Z" fill="#141414"/>')
    a(f'<path d="M{ax-66} {y(28)}V{y(50)}A66 56 0 0 1 {ax+66} {y(50)}V{y(28)}" fill="none" stroke="#5B5954" stroke-width="3.2"/>')
    a(f'<path d="M{ax-62.5} {y(50)}A62.5 52.5 0 0 1 {ax+62.5} {y(50)}" fill="none" stroke="#000" stroke-width="2" opacity="0.6"/>')
    cy=GY-R
    a(f'<circle cx="{ax}" cy="{cy}" r="{R}" fill="url(#gT)"/><circle cx="{ax}" cy="{cy}" r="{R-5}" fill="none" stroke="#3A3A3A" stroke-width="0.8"/><circle cx="{ax}" cy="{cy}" r="30.5" fill="#1B1B1B"/>')
    a(f'<circle cx="{ax}" cy="{cy}" r="28.5" fill="url(#gRim)" stroke="#5F5E59" stroke-width="1"/>')
    import math
    if ax==A3:
        a('<g fill="#3C3B37">'+''.join(f'<ellipse cx="{ax+20.5*math.cos(t):.1f}" cy="{cy+20.5*math.sin(t):.1f}" rx="3.6" ry="2.3" transform="rotate({math.degrees(t)+90:.0f} {ax+20.5*math.cos(t):.1f} {cy+20.5*math.sin(t):.1f})"/>' for t in [k*math.pi/5 for k in range(10)])+'</g>')
    else:
        a(f'<circle cx="{ax}" cy="{cy}" r="24" fill="none" stroke="#8C8B86" stroke-width="1.2"/><circle cx="{ax}" cy="{cy}" r="19" fill="#B4B3AE" opacity="0.6"/>')
    a(f'<circle cx="{ax}" cy="{cy}" r="13" fill="#6F6E69" stroke="#3F3E3A" stroke-width="1"/><circle cx="{ax}" cy="{cy}" r="8" fill="#55544F"/><circle cx="{ax-3}" cy="{cy-3}" r="3" fill="#FFFFFF" opacity="0.25"/>')
    a(f'<path d="M{ax-R+3} {GY-1}H{ax+R-3}" stroke="#000" stroke-width="3" opacity="0.5"/>')
# sol
a(f'<path d="M-40 {GY}H{L+60}" stroke="#4A4843" stroke-width="1.5"/>')
svg=f'<svg role="img" aria-label="Iveco Urbanway 18 en livrée OrlyBus, profil côté portes, à l\'échelle" viewBox="-45 18 1890 336" width="1000" xmlns="http://www.w3.org/2000/svg">'+''.join(o)+'</svg>'
open(__import__('os').path.join(__import__('os').path.dirname(__import__('os').path.abspath(__file__)),'urbanway18_orlybus.svg'),'w').write(svg); print(len(svg))
