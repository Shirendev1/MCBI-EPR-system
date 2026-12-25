"""Browser check of v0.66, the one-shop pilot, end to end: sign-up, approval,
registration, QR without sign-in, sale, returned battery, export, sample passport.

Needs a portal on localhost with ADMIN_KEY=localtest and a TEST database.
Never run it against the live portal.
    python tests/ui_check_066.py mn 390      (or: en 1360)
"""
import csv, json, os, re, sys, time
from urllib.request import urlopen
import cv2
from playwright.sync_api import sync_playwright

LANG, W = sys.argv[1], int(sys.argv[2]); MN = LANG == 'mn'
U = 'http://127.0.0.1:10000/'; D = '/tmp/mcbi-ui/'; os.makedirs(D, exist_ok=True)
MAIL = f'shop{int(time.time())}@example.com'; PW = 'shop-password-123'
bad = 0
def ok(name, cond, note=''):
    global bad; bad += not cond
    print('PASS' if cond else 'FAIL', f'{LANG}-{W}', name, note)
def L(mn, en): return mn if MN else en
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv('CHROME') or None, args=['--no-sandbox'])
    size = {'width': W, 'height': 844 if W < 500 else 900}
    g = b.new_page(viewport=size, device_scale_factor=2 if W < 500 else 1, accept_downloads=True)
    errs = []; g.on('pageerror', lambda e: errs.append(str(e)))
    wait = lambda ms=1000: g.wait_for_timeout(ms)
    box = lambda i: g.locator('#' + i).locator('input,textarea').first
    shot = lambda n: g.screenshot(path=f'{D}{LANG}_{n}.png', full_page=True)
    def tab(i, name):
        l = g.locator(f'#mcbi-tabs [role=tab][data-tab-id={i}]:visible')
        if l.count(): l.first.click()
        else:
            g.click('.overflow-menu > button'); wait(300)
            g.locator('.overflow-dropdown button').filter(has_text=name).first.click()
        wait()
    def pick(loc, text):
        loc.locator('input').first.click(); wait(300)
        g.locator('[role=option]').filter(has_text=text).first.click(); wait(300)

    g.goto(U + '?lang=' + LANG); wait(5000)
    # 1. sign-up and approval
    g.click('#mv-join-button'); wait(1500)
    ok('1 "Join the pilot" opens the sign-up', g.get_by_text(L('ажлын нэг өдөрт', 'within one working day')).is_visible())
    f = lambda label, v: g.get_by_label(label).first.fill(v)
    f(L('Байгууллагын нэр *', 'Organization name *'), 'Тест аккумулятор дэлгүүр')
    g.locator('label:visible').filter(has_text=L('Байгууллагын имэйл *', 'Organization email *')).locator('input,textarea').first.fill(MAIL)
    g.locator('input[type=password]:visible').first.fill(PW)
    g.get_by_label(L('Байгууллагын төрөл *', 'Organization type *')).first.click(); wait(300)
    g.locator('[role=option]').filter(has_text=L('Дэлгүүр / борлуулагч', 'Retailer / distributor')).first.click()
    f(L('Улс *', 'Country *'), 'Mongolia')
    g.locator('input[type=checkbox]:visible').first.check()
    shot('1_signup')
    g.get_by_role('button', name=L('Байгууллага бүртгүүлэх', 'Submit organization request')).last.click(); wait(2000)
    tab('admin', L('Админ', 'Admin'))
    g.locator('input[type=password]:visible').last.fill('localtest')
    g.get_by_role('button', name=L('Байгууллагуудыг харах', 'Show organizations')).click(); wait(1500)
    rows = g.get_by_label(L('Байгууллагууд', 'Organizations')).first.input_value()
    line = next((x for x in rows.splitlines() if MAIL in x), '')
    ok('1 admin sees the retailer request', L('Дэлгүүр / борлуулагч', 'Retailer / distributor') in line, line)
    g.get_by_label(L('Зөвшөөрөх байгууллагын ID', 'Organization ID to approve')).fill(re.search(r'\d+', line).group())
    g.get_by_role('button', name=L('Байгууллага зөвшөөрөх', 'Approve organization')).click(); wait(1500)
    res = g.get_by_label(L('Зөвшөөрлийн үр дүн', 'Approval result')).input_value()
    ok('1 approved', 'Тест аккумулятор' in res, res)
    # 2. sign in, register, QR
    g.click('#mcbi-open-signin'); wait(700); box('mv-acct-email').fill(MAIL)
    g.locator('input[type=password]').first.fill(PW); g.click('#mv-signin-button'); wait(3500)
    tab('register', L('Бүртгэх', 'Register'))
    pick(g.locator('#mv-category'), 'SLI'); pick(g.locator('#mv-chemistry'), L('Хар тугалга', 'Lead-acid'))
    box('mv-weight').fill('15'); g.locator('#mv-weight-source label').nth(1).click()
    box('mv-capacity').fill('60'); g.locator('#mv-capacity-unit label').nth(1).click(); box('mv-voltage').fill('12')
    g.locator('#mv-granularity label').nth(2).click(); wait(1200)
    serial = 'UB-' + str(int(time.time())); box('mv-serial-number').fill(serial); box('mv-brand').fill('Demo')
    box('mv-country').fill('South Korea'); box('mv-manufacture-date').fill('2026-09')
    g.locator('#mv-sale-acc button').first.click(); wait(600)
    # a buyer type without a date must be refused, below the field
    pick(g.locator('#mv-buyer-type'), L('Хувь хүн', 'Individual'))
    g.click('#mv-register-button'); wait(2000)
    ok('2 buyer type without a sale date is refused', g.locator('.mcbi-field:has(#mv-sold-on) .mcbi-err-text').count() == 1)
    shot('2_register')
    pick(g.locator('#mv-buyer-type'), '—')   # undo the choice
    g.click('#mv-register-button'); wait(3500)
    ok('2 battery registered (in stock, not sold)', g.locator('.mcbi-success:visible').count() == 1)
    bid = g.locator('.mcbi-passport:visible .mcbi-id').first.inner_text()
    link = next(x for x in (e.input_value() for e in g.locator('input:visible, textarea:visible').all()) if '/b/MCBI-' in x)
    with g.expect_download() as d: g.get_by_text(L('QR шошго татах (PNG)', 'Download QR label (PNG)')).first.click()
    qr = f'{D}{LANG}_label.png'; d.value.save_as(qr)
    read = cv2.QRCodeDetector().detectAndDecode(cv2.imread(qr))[0]
    ok('2 the QR label contains the public link', read == link and bid in read, read)
    # 3. sale, returned battery
    tab('mine', L('Миний батарей', 'My batteries'))
    began = time.time()
    s = box('mv-mine-search'); s.fill(serial[-6:]); s.press('Enter'); wait(900)
    g.locator('.mcbi-open').first.click(); g.wait_for_selector('#mcbi-sale', state='visible'); wait(700)
    day = box('mv-sale-day').input_value()
    ok('3 sale date is already today', day.startswith('20') and len(day) == 10, day)
    g.click('#mv-sale-save'); wait(1200)
    ok('3 empty buyer type is refused', g.locator('#mcbi-sale .mcbi-err-text').count() == 1)
    g.locator('#mv-sale-buyer label').first.click(); g.locator('#mv-sale-terms label').first.click(); shot('3_sale')
    g.click('#mv-sale-save'); g.wait_for_selector('#mcbi-sale .mcbi-ok-text')
    ok('3 sale recorded, shop filled in by itself', 'Тест аккумулятор' in g.locator('#mcbi-sale').inner_text(), f'{time.time()-began:.0f} s by script')
    ok('3 sale form gone after saving', not g.locator('#mv-sale-save').is_visible())
    wait(1500); g.locator('#mv-return-to label').first.click(); g.click('#mv-return-save'); wait(3000)
    ok('3 old battery handed to a recycler', L('Дахин боловсруулагч', 'Recycler') in g.locator('#mcbi-sale').inner_text(),
       g.locator('#mcbi-sale .mcbi-sale-line').nth(1).inner_text())
    ok('3 both are in the history', g.locator('.mcbi-history li').count() == 3)
    shot('3_done')
    g.click('#mcbi-lang input[value=' + L('en', 'mn') + ']'); wait(5000)
    ok('3 panel follows the language', ('Sold ' if MN else 'зарсан') in g.locator('#mcbi-sale').inner_text())
    g.click('#mcbi-lang input[value=' + LANG + ']'); wait(5000)
    # 2+3 in a private window
    q = b.new_context(viewport=size, locale=L('mn-MN', 'en-US')).new_page(); q.goto(link); q.wait_for_timeout(5500)
    text = q.locator('.mcbi-passport:visible').first.inner_text()
    ok('2 QR link opens the passport without sign-in', bid in text and q.locator('#mcbi-open-signin').is_visible())
    every = q.content() + json.dumps(json.load(urlopen(f'{U}api/v1/batteries/{bid}')))
    ok('3 sale and buyer are not public', not re.search('Тест аккумулятор|soldOn|buyerType|shop1|returnedOn|UB-1', every))
    q.screenshot(path=f'{D}{LANG}_2_public.png', full_page=True)
    g.click('#mv-clear-button') if g.locator('#mv-clear-button').is_visible() else None
    # 4. export
    tab('register', L('Бүртгэх', 'Register'))
    g.get_by_role('button', name=L('Олон батарей', 'Register many')).click(); wait(700)
    g.get_by_role('button', name=L('Миний батарейнууд (CSV татах)', 'Download my batteries (CSV)')).click(); wait(2500)
    with g.expect_download() as d: g.locator('a[download]:visible').last.click()
    path = f'{D}{LANG}_export.csv'; d.value.save_as(path)
    row = next(csv.DictReader(open(path, encoding='utf-8-sig')))
    ok('4 export has the new fields', row['sold_on'] == day and row['buyer_type'] == 'individual' and row['return_terms'] == 'offered'
       and row['returned_to'] == 'recycler' and row['returned_battery'] == 'exchange' and 'Тест' in row['shop'],
       {k: row[k] for k in ('sold_on','shop','buyer_type','return_terms','returned_on','returned_to','returned_battery')})
    g.click('#mv-signout-button'); wait(3500); tab('mine', L('Миний батарей', 'My batteries'))
    ok('nothing left after sign-out', not g.locator('#mcbi-sale').is_visible() and bid not in g.locator('body').inner_text())
    # 5. sample
    q.goto(U + '?lang=' + LANG); q.wait_for_timeout(5500)
    q.locator('.mcbi-sample-card').screenshot(path=f'{D}{LANG}_sample.png')
    got = cv2.QRCodeDetector().detectAndDecode(cv2.resize(cv2.imread(f'{D}{LANG}_sample.png'), None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST))[0]
    ok('5 homepage QR can be read', got.endswith('/b/MCBI-SAMPLE'), got)
    tiles = q.locator('.mcbi-tiles').inner_text()
    q.goto(got); q.wait_for_timeout(5500)
    ok('5 sample passport opens without sign-in', 'ЖИШЭЭ / SAMPLE' in q.locator('.mcbi-sample:visible').inner_text())
    q.screenshot(path=f'{D}{LANG}_5_sample.png', full_page=True)
    q.goto(U + '?lang=' + LANG); q.wait_for_timeout(5000)
    q.locator('#mcbi-tabs [role=tab][data-tab-id=find]:visible').first.click(); q.wait_for_timeout(800)
    ok('5 Find is prefilled', q.locator('#mv-lookup-id').locator('input,textarea').first.input_value() == 'MCBI-SAMPLE')
    q.click('#mv-lookup-button'); q.wait_for_timeout(1500)
    ok('5 Find shows the sample', q.locator('.mcbi-sample:visible').count() == 1)
    # voice button and width
    r = q.evaluate("""() => { const v = document.querySelector('#mcbi-voice .mv-fab');
        return [getComputedStyle(v).position, v.closest('#mcbi-topbar') !== null,
                true,
                document.documentElement.scrollWidth <= innerWidth] }""")
    ok('voice button sits in the top bar; no sideways scroll', r[0] != 'fixed' and r[1] and r[3])
    ok('no script errors', not errs, errs[:3])
print('FAILED' if bad else 'ALL PASSED', bad); sys.exit(bool(bad))
