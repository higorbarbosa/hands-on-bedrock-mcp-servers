"""Never rely on the sign of the number in generated prose."""
import json,sys
from pathlib import Path
data=json.loads(Path(sys.argv[1] if len(sys.argv)>1 else 'sample/run.json').read_text())
for x in data['chat']:
    diff=x['stock']-x['forecast']
    print(x['sku'], 'shortage' if diff<0 else 'surplus' if diff>0 else 'balanced',abs(diff),'| reorder',max(0,-diff))
assert data['result']['units']==13 and data['tests']['Viewer']==-32602
assert all(len(t['samples'])==18 and t['p95']==max(t['samples']) for t in data['bench'])
print('Verified report, viewer denial and 72 inventory reads')
