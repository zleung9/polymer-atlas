"""Read-only source directory inventory; run on a host that can read the archive."""
import json
import os
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve()
result = []
for folder in sorted(root.iterdir()):
    if not folder.is_dir():
        continue
    docs = []
    for current, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        depth = len(Path(current).relative_to(folder).parts)
        if depth >= 2:
            dirs[:] = []
        for name in files:
            if name.lower().startswith(('readme', 'description')) and name.lower().endswith(('.md', '.txt')):
                p = Path(current) / name
                if p.stat().st_size < 100000:
                    docs.append({'path': str(p.relative_to(root)), 'text': p.read_text(errors='replace')})
    result.append({'directory': folder.name, 'children': sorted(p.name for p in folder.iterdir())[:80], 'docs': docs[:12]})
print(json.dumps(result, ensure_ascii=False, indent=2))
