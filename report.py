"""Generate a network-free explorer of the captured API responses."""
import sys,json
from pathlib import Path
data=json.loads(Path(sys.argv[1] if len(sys.argv)>1 else 'sample/run.json').read_text())
Path('report.html').write_text(Path('code/view.html').read_text().replace('__DATA__',json.dumps(data).replace('<','\\u003c')))
print(Path('report.html').resolve())
