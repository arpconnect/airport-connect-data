"""Règle D (affichage à partir du 2e enregistrement à quai, tant que le dernier date de T s au plus) : part du temps
d'affichage d'un bus retenu où sa présence est confirmée (un enregistrement à quai ultérieur existe) ou incertaine
(après le dernier enregistrement : parti ou non)."""
import sys,collections
from visits import load
from holds import records, at_stop_series
code=sys.argv[1]; paths=sys.argv[2:]
Ts=(45,60,75,90,120)
conf=collections.Counter(); unc=collections.Counter(); flick=collections.Counter(); holds=0; held_s=0
for path in paths:
    seq,polls,lo=load([path],lines={code})
    for (j,sp),s in seq.items():
        if any(x.st=='cancelled' for x in s): continue
        ser=at_stop_series(records(s))
        if len(ser)<2: continue
        holds+=1; recs=[r[0] for r in ser]; L=recs[-1]; held_s+=L-recs[1]
        for T in Ts:
            # affiché de recs[1] à L+T, sauf trous quand l'écart entre deux enregistrements dépasse T
            for a,b in zip(recs[1:],recs[2:]):
                g=b-a
                conf[T]+=min(g,T)
                if g>T: flick[T]+=1
            unc[T]+=T
print(code,f'{holds} arrêts prolongés ; durée confirmée entre le 2e et le dernier enregistrement : {held_s/60:.0f} min')
for T in Ts:
    print(f'  T={T:3}s : affiché confirmé {conf[T]/60:5.0f} min, incertain après le dernier enregistrement {unc[T]/60:4.0f} min '
          f'({unc[T]/(conf[T]+unc[T]):4.0%} du temps affiché), coupures pendant un arrêt {flick[T]}')
