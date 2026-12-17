"""Check the deployed place validator without creating a complaint or email."""
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get('CIVICAI_BASE_URL', 'https://civicai-bangladesh-live-tivv.onrender.com').rstrip('/')


def request(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def search(query):
    status, body = request('/api/location/search', {'query': query, 'language': 'en'})
    assert status == 200, (status, body)
    return body


def main():
    malibag = search('Malibag') or search('Malibagh')
    assert malibag, 'Malibag must exist in the deployed map index'
    wrong = malibag[0]
    case = {'text': 'norther university er samne rasta kharap',
            'latitude': wrong['latitude'], 'longitude': wrong['longitude']}
    for attempt in range(24):
        status, body = request('/api/location/validate', case)
        if status not in (404, 405, 502, 503):
            break
        time.sleep(15)
    assert status == 422 and body['detail'].startswith('Description location does not match'), (status, body)
    print('Northern University description with Malibag pin: rejected')
    universities = search('Northern University')
    assert universities, 'Northern University must exist in the deployed map index'
    for place in universities:
        status, body = request('/api/location/validate', dict(case, latitude=place['latitude'], longitude=place['longitude']))
        if status == 200 and body.get('status') == 'matched' and body.get('named_places_checked', 0) >= 1:
            print('Northern University description with matching university pin: matched')
            print('Location checks completed without creating complaints or emails')
            return
    raise AssertionError(('No indexed university pin matched', status, body))


if __name__ == '__main__':
    main()
