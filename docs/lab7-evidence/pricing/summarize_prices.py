import json,sys,re
f,pat=sys.argv[1],(sys.argv[2] if len(sys.argv)>2 else '')
d=json.load(open(f,encoding='utf-8'))
for s in d.get('PriceList',[]):
    p=json.loads(s) if isinstance(s,str) else s
    a=p['product'].get('attributes',{})
    for t in p.get('terms',{}).get('OnDemand',{}).values():
        for pd in t['priceDimensions'].values():
            line=f"{a.get('usagetype')} | {pd['unit']} | ${pd['pricePerUnit'].get('USD')} | {pd['description']} | range {pd.get('beginRange')}-{pd.get('endRange')} | eff {t.get('effectiveDate')}"
            if re.search(pat,line,re.I): print(line)
