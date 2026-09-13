import json
IDS = {'finance': [65, 73, 120, 196, 258], 'telecom': [13, 51, 138, 166]}
for d, f in IDS.items():
    data = json.load(open(f'output/submission/{d}.json', encoding='utf-8'))
    for it in data:
        if it['id'] in f:
            print(f"--- [{d}] id={it['id']} ---")
            print(it['sql'])
            print()