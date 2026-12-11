"""Le même enregistrement du véhicule met-il à jour le quai et les suivants ? Après le dernier enregistrement à quai,
quand le quai suivant reçoit-il un enregistrement plus récent ? python3 downstream_rec.py CODE TRANCHES…"""
import sys, statistics, collections
from visits import load, journeys
from holds import records, at_stop_series
code=sys.argv[1]
same=tot=0; d_held=[]; d_norm=[]; nodown=collections.Counter()
for path in sys.argv[2:]:
    seq,polls,lo=load([path],lines={code})
    bj=journeys(seq)
    for j,qs in bj.items():
        ks=sorted(qs)
        for a in ks:
            sp,s=qs[a]
            if any(x.st=='cancelled' for x in s): continue
            ser=at_stop_series(records(s))
            if not ser: continue
            nxt=[b for b in ks if a<b<=a+3]
            if not nxt: nodown['pas de quai suivant lu']+=1; continue
            sp2,s2=qs[nxt[0]]
            recs2=sorted({x.rec for x in s2 if x.rec is not None})
            # partage des enregistrements pendant la série à quai
            for r in ser:
                tot+=1; same+= any(abs(r2-r[0])<=2 for r2 in recs2)
            L=ser[-1][0]
            after=[r2 for r2 in recs2 if r2>L+2]
            if not after: nodown['aucun enregistrement plus récent au suivant']+=1; continue
            (d_held if len(ser)>=2 else d_norm).append(after[0]-L)
print(code,'enregistrements à quai retrouvés au quai suivant (même horodatage ±2 s) :',same,'/',tot, dict(nodown))
for name,v in (('arrêts prolongés',d_held),('arrêts normaux',d_norm)):
    if len(v)>=10:
        q=statistics.quantiles(v,n=10)
        print(f'  {name}: 1er enregistrement plus récent au quai suivant, après le dernier à quai : médiane {statistics.median(v):.0f} s, p10 {q[0]:.0f}, p90 {q[-1]:.0f} (n={len(v)})')
