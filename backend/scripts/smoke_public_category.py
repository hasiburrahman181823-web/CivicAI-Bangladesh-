import json, time, urllib.request, urllib.error
base = "https://civicai-bangladesh-live-tivv.onrender.com"
def analyze(text, category):
    payload = json.dumps({"text": text, "category": category, "language": "Banglish"}).encode()
    req = urllib.request.Request(base + "/api/analyze", data=payload, headers={"Content-Type":"application/json"})
    for retry in range(2):
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            body = json.load(error)
            if error.code == 429 and retry == 0:
                time.sleep(min(60, int(error.headers.get('Retry-After','60'))))
                continue
            return error.code, body
for attempt in range(20):
    try:
        status, result = analyze("There is no pothole here and the road is fine.", "Road")
        if status == 422:
            break
    except (OSError, ValueError):
        pass
    time.sleep(15)
else:
    raise SystemExit("Updated suggestion endpoint did not become ready")
assert analyze("pani nai", "Road")[1].get("category") == "Water"
assert analyze("resta kharep hoi a ace", "Road")[1].get("category") == "Road"
assert analyze("rastar batita jole na", "Road")[1].get("category") == "Electricity"
assert analyze("There is no garbage on the street, but the water supply has stopped.", "Waste")[1].get("category") == "Water"
assert analyze("My employer did not pay my salary last month", "Road")[0] == 422
assert analyze("The market building is on fire and residents are trapped", "Road")[0] == 422
assert analyze("The road is broken", "Fire")[0] == 422
with urllib.request.urlopen(base + "/", timeout=30) as response:
    assert response.status == 200
print("Live checks passed: denied Road issue rejected, active Water over denied Waste, Banglish streetlight, short Water report, Road typo, unsupported reports, homepage")
