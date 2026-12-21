"""Browser check of v0.65.1: registering with and without a serial number, the
same model twice, "in use", unknown weight, QR lookup. Same set-up as ui_check.py.
"""
import os
from playwright.sync_api import sync_playwright
U='http://127.0.0.1:10000/';D='/tmp/mcbi-ui/';os.makedirs(D,exist_ok=True)
def ok(n,c): print('PASS' if c else 'FAIL',n)
with sync_playwright() as p:
  b=p.chromium.launch()
  for lang,w,h in (('mn',390,844),('en',1360,900)):
    mn=lang=='mn';T=f'{lang}-{w} '
    g=b.new_page(viewport={'width':w,'height':h},device_scale_factor=2 if w<500 else 1);errs=[];g.on('pageerror',lambda e:errs.append(str(e)))
    W=lambda ms=1000:g.wait_for_timeout(ms);box=lambda i:g.locator('#'+i).locator('input,textarea').first
    g.goto(U+'?lang='+lang);W(5000);g.click('#mcbi-open-signin');W(700);g.fill('#mv-acct-email input,#mv-acct-email textarea','t@example.com');g.locator('input[type=password]').first.fill('testpass12345');g.click('#mv-signin-button');W(4000)
    g.get_by_role('button',name='+ Батарей бүртгэх' if mn else '+ Register battery').click();W()
    def pick(i,n): g.locator(f'#{i} input').first.click();W(300);g.locator('[role=option]').nth(n).click();W(300)
    def register(serial=None,status=None,source=0,weight='18',shot=None):
      pick('mv-category',0);pick('mv-chemistry',5)
      g.locator('#mv-weight-source label').nth(source).click();W(900)
      if weight: box('mv-weight').fill(weight)
      box('mv-capacity').fill('95');g.locator('#mv-capacity-unit label').nth(1).click();box('mv-voltage').fill('12')
      g.locator('#mv-granularity label').nth(2).click();W(1300);box('mv-model-id').fill('BA SL 100P');box('mv-ean').fill('8592808004370')
      if serial: box('mv-serial-number').fill(serial)
      else: g.locator('#mv-no-serial input').click();W(900)
      if status is not None: pick('mv-status',status)
      else: box('mv-country').fill('Czech Republic');box('mv-manufacture-date').fill('2026-09')
      W(400)
      if shot: g.screenshot(path=D+shot,full_page=True)
      state=(box('mv-serial-number').is_disabled(),box('mv-weight').is_disabled())
      g.click('#mv-register-button');W(3500)
      card=g.locator('.mcbi-passport:visible')
      text=card.first.inner_text() if g.locator('.mcbi-success:visible').count() else ''
      bid=g.locator('.mcbi-passport:visible .mcbi-id').first.inner_text() if text else None
      if bid: g.click('#mv-register-another')
      W(2000);return bid,text,state
    a,ta,_=register(serial='SER-'+lang);ok(T+'with a serial number',a and 'SER-'+lang in ta)
    c,tc,st=register(status=1,source=3,weight=None,shot=f'0651_{lang}_form.png')
    miss='Байхгүй / тодорхойгүй' if mn else 'None / not known';use='Ашиглалтад байгаа' if mn else 'In use';unk='Тодорхойгүй' if mn else 'Unknown'
    ok(T+'without a serial number: '+str(c),c and miss in tc);ok(T+'serial and weight boxes closed when not known',st==(True,True));ok(T+'in use, not waste',use in tc and ('Хаягдал' if mn else 'Waste') not in tc);ok(T+'weight unknown',unk in tc)
    ok(T+'boxes open again for the next battery',not box('mv-weight').is_disabled())
    d,td,_=register(status=1,source=1);ok(T+'same model again gets another ID',d and d!=c);ok(T+'weight from the manufacturer',('үйлдвэрлэгчийн' if mn else 'from the manufacturer') in td)
    g.click('#mv-register-button');W(1800);ok(T+'form is empty after saving',g.locator('.mcbi-field .mcbi-err-text').count()>=7)
    for x in (a,c,d):
      g.goto(U+'b/'+x);W(4000);t=g.locator('.mcbi-passport:visible').first.inner_text();ok(T+'QR link '+x,x in t and (x==a or 'In use' in t or 'Ашиглалтад байгаа' in t))
    g.screenshot(path=D+f'0651_{lang}_qr.png');ok(T+'no sideways scroll',g.evaluate('document.documentElement.scrollWidth')<=w);print('   js errors',errs)
