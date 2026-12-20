"""Browser regression checks using only mocked APIs; never creates a live report."""
import argparse
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[2]


class Handler(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass


def check(browser,base,width,language):
    context=browser.new_context(viewport={'width':width,'height':900})
    context.add_init_script(f"localStorage.setItem('civic-language', {json.dumps(language)});")
    submissions=[]
    analysis={'category':'Road','priority':'Low','score':20,'breakdown':[],
              'method':'Transparent keyword and policy rules','summary':'The road is broken.',
              'department':{'en':'Municipal engineering','bn':'পৌর প্রকৌশল'},
              'suggested_action':{'en':'Inspect the road.','bn':'রাস্তাটি পরিদর্শন করুন।'},'emergency':False}

    def api(route):
        path=urlsplit(route.request.url).path
        if path=='/api/auth/me':
            return route.fulfill(status=401,json={'detail':'Please sign in again'})
        if path=='/api/auth/recovery/options':
            return route.fulfill(json={'email_recovery':False,'admin_setup':False,'admin_reset':False})
        if path=='/api/public/summary':
            return route.fulfill(json={'total':0,'resolved':0,'in_progress':0,'awaiting_action':0,'categories':[]})
        if path=='/api/health':return route.fulfill(json={'status':'ok','classification':'rules'})
        if path=='/api/analyze':return route.fulfill(json=analysis)
        if path=='/api/location/search':
            return route.fulfill(json=[{'latitude':23.80,'longitude':90.36,'address':'Mirpur, Dhaka, Bangladesh'}])
        if path=='/api/complaints':
            body=route.request.post_data_json
            submissions.append(body)
            return route.fulfill(json={'id':'00000000-0000-4000-8000-000000000001','tracking_key':'browser-test-only',
                                       'analysis':dict(analysis,category='Water'),'category':'Water'})
        return route.fulfill(json=[])

    context.route('**/api/**',api)
    context.route('https://www.google.com/**',lambda route:route.fulfill(content_type='text/html',body='<p>Map preview</p>'))
    page=context.new_page()
    page.goto(base)
    description=page.locator('#complaint-description')
    expect(description).to_be_enabled()
    map_field=page.locator('.citizen-complaint-location')
    expect(map_field).to_be_visible()
    assert map_field.locator('xpath=ancestor::details').count()==0,'Mandatory pin is hidden in Optional'
    expect(page.locator('label[for="complaint-area"]')).to_contain_text('Required' if language=='en' else 'আবশ্যক')
    expect(page.locator('.citizen-optional')).not_to_have_attribute('open','')
    assert 'location' not in page.locator('.citizen-optional summary').inner_text().lower()
    category=page.locator('select[name="category"]')
    description.fill('The road is broken')
    page.locator('button[aria-controls="complaint-suggestion"]').click()
    expect(category).to_have_value('Road')
    expect(page.locator('#complaint-suggestion .citizen-triage')).to_be_visible()
    description.fill('pani nai')
    expect(category).to_have_value('')
    expect(page.locator('#complaint-suggestion .citizen-triage')).to_have_count(0)
    expect(description).to_have_attribute('minlength','5')
    page.locator('input[name="mobile"]').fill('01890123456')
    page.locator('.citizen-location-trigger').click()
    page.locator('#map-place-search').fill('Mirpur')
    page.locator('.citizen-map-actions button').nth(0).click()
    use=page.locator('.citizen-map-actions button').nth(1)
    expect(use).to_be_enabled()
    use.click()
    expect(page.locator('.citizen-map-dialog')).not_to_be_visible()
    page.locator('form:has(#complaint-description) button.citizen-submit').click()
    expect(page.locator('.citizen-receipt')).to_be_visible()
    assert len(submissions)==1,submissions
    assert submissions[0]['text']=='pani nai'
    assert submissions[0]['category'] is None
    assert submissions[0]['latitude']==23.80
    print(f'Browser checks passed: {language}, {width}px; visible required map, cleared stale category, short complaint submitted',flush=True)
    context.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',help='Use the deployed frontend; all API calls remain mocked')
    args=parser.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(ROOT/'dist')))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch()
            for language in ('en','bn'):
                for width in (390,1280):check(browser,args.base_url or f'http://127.0.0.1:{server.server_port}',width,language)
            browser.close()
    finally:
        server.shutdown();server.server_close()


if __name__=='__main__':main()
