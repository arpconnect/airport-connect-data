import sys,collections,statistics
from visits import load
code=sys.argv[1]
feat=collections.defaultdict(collections.Counter); dl=collections.defaultdict(list)
for path in sys.argv[2:]:
    seq,polls,lo=load([path],lines={code})
    for (j,sp),s in seq.items():
        recs=[]
        for x in s:
            if x.measured() and x.rec is not None and (not recs or x.rec!=recs[-1].rec): recs.append(x)
        ser=[x for x in recs if x.exp is not None and x.exp<=x.rec+1 and x.rec-x.exp<=60]
        if len(ser)<2: continue
        for i,x in enumerate(ser):
            pos='dernier' if i==len(ser)-1 else ('premier' if i==0 else 'milieu')
            feat[pos][(x.vas,x.st)]+=1; dl[pos].append(round(x.rec-x.exp))
        # lecture après le dernier : la visite change-t-elle (état, vas) ?
        after=[x for x in s if x.rts>ser[-1].rts]
        if after: feat['lectures suivantes'][(after[-1].vas,after[-1].st, after[-1].rec==ser[-1].rec)]+=1
for pos in ('premier','milieu','dernier','lectures suivantes'):
    print(pos,dict(feat[pos].most_common(5)), 'rec-exp médiane',statistics.median(dl[pos]) if dl[pos] else '', collections.Counter(dl[pos]).most_common(6) if dl[pos] else '')
