import json, time, urllib.request, urllib.error
base = "https://civicai-bangladesh-live-tivv.onrender.com"
def analyze(text, category):
    payload = json.dumps({"text": text, "category": category, "language": "Banglish"}).encode()
    req = urllib.request.Request(base + "/api/analyze", data=payload, headers={"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)
for attempt in range(20):
    try:
        status, result = analyze("resta kharep hoi a ace", "Road")
        if status == 200 and result.get("category") == "Road" and result.get("suggested_action"):
            break
    except (OSError, ValueError):
        pass
    time.sleep(15)
else:
    raise SystemExit("Updated suggestion endpoint did not become ready")
assert analyze("pani nai", "Road")[1].get("category") == "Water"
assert analyze("My employer did not pay my salary last month", "Road")[0] == 422
assert analyze("The market building is on fire and residents are trapped", "Road")[0] == 422
assert analyze("The road is broken", "Fire")[0] == 422
with urllib.request.urlopen(base + "/", timeout=30) as response:
    assert response.status == 200
print("Live checks passed: Road typo, category suggestion, unsupported description, invalid category, public homepage")
