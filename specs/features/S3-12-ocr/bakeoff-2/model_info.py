import json
import sys
import urllib.request

ids = sys.argv[1:]
for i in ids:
    try:
        m = json.load(urllib.request.urlopen(f"https://huggingface.co/api/models/{i}", timeout=30))
    except Exception as e:
        print(f"{i}: NOT FOUND ({e})")
        continue
    tags = m.get("tags", [])
    lic = next((t[8:] for t in tags if t.startswith("license:")), "?")
    params = (m.get("safetensors") or {}).get("total")
    base = [t[11:] for t in tags if t.startswith("base_model:") and ":" not in t[11:]]
    print(f"{i} | {lic} | {round(params/1e9,2) if params else '?'}B | {m.get('library_name')} | "
          f"{m.get('config',{}).get('model_type') if m.get('config') else ''} | "
          f"{'gguf' if 'gguf' in tags else ''} | remote_code={'custom_code' in tags} | base={base[:1]} | {m.get('createdAt','')[:10]}")
