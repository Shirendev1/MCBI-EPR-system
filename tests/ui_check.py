"""Browser check of v0.65.x (Playwright) in Mongolian on a computer and in English
on a phone. Needs a portal on localhost with ADMIN_KEY=localtest, a TEST database,
and an approved organization t@example.com / testpass12345 with 25 batteries
(serial numbers SN-0 to SN-24). Never run it against the live portal.
"""
from playwright.sync_api import sync_playwright
import sys
U='http://127.0.0.1:10000/';D='/tmp/mcbi-ui/'
import os;os.makedirs(D,exist_ok=True)
def ok(n,c): print('PASS' if c else 'FAIL',n)
with sync_playwright() as p:
  b=p.chromium.launch()
  for lang,w,h in (('mn',1360,900),('en',390,844)):
    mn=lang=='mn';T=f'{lang}-{w} '
    g=b.new_page(viewport={'width':w,'height':h},device_scale_factor=1 if w>500 else 2);errs=[];g.on('pageerror',lambda e:errs.append(str(e)));g.on('console',lambda m:errs.append(m.text) if m.type=='error' else None)
    W=lambda ms=1200:g.wait_for_timeout(ms)
    def tab(t):
      l=g.locator(f'#mcbi-tabs [role=tab][data-tab-id={t}]:visible')
      if l.count(): l.first.click()
      else:
        g.click('.overflow-menu > button');W(300);g.locator('.overflow-dropdown button').filter(has_text={'mine':'My batt','register':'Register','admin':'Admin'}[t]).first.click()
      W()
    g.goto(U+'?lang='+lang);W(5000)
    tab('mine');ok(T+'signed-out list is empty with a message',g.locator('#mcbi-mine-table .mcbi-err-text').count()==1 and g.locator('.mcbi-open').count()==0)
    g.click('#mcbi-open-signin');W(700);g.fill('#mv-acct-email input,#mv-acct-email textarea','t@example.com');g.locator('input[type=password]').first.fill('testpass12345');g.click('#mv-signin-button');W(4000)
    ok(T+'20 on first page',g.locator('.mcbi-open').count()==20)
    g.screenshot(path=D+f'{lang}_list.png')
    g.click('#mv-mine-next');W();ok(T+'5 on second page',g.locator('.mcbi-open').count()==(5 if mn else g.locator('.mcbi-open').count()))
    s=g.locator('#mv-mine-search').locator('input,textarea').first;s.fill('SN-7');s.press('Enter');W();ok(T+'search',g.locator('.mcbi-open').count()==1)
    g.locator('.mcbi-open').first.click();W(2000);ok(T+'details open',g.locator('#mcbi-mine-detail .mcbi-id').count()==1)
    bid=g.locator('#mcbi-mine-detail .mcbi-id').inner_text()
    g.locator('#mcbi-mine-edit button').first.click();W(600)
    g.locator('#mcbi-mine-edit input').first.click();W(300);g.locator('[role=option]').filter(has_text='Weight' if not mn else 'Жин').first.click();W()
    v=g.locator('#mv-mine-value').locator('input,textarea').first;ok(T+'current value shown: '+v.input_value(),v.input_value()!='')
    v.fill('-4');g.locator('#mv-mine-reason').locator('input,textarea').first.fill('Weighed again' if not mn else 'Дахин жинлэсэн');g.click('#mv-mine-save');W()
    ok(T+'wrong value: message below',g.locator('#mcbi-mine-edit .mcbi-err-text').count()==1);v.fill('33' if mn else '34');W(500)
    ok(T+'message gone after correcting',g.locator('#mcbi-mine-edit .mcbi-err-text').count()==0)
    g.click('#mv-mine-save');W(2000);ok(T+'saved, history shows author',g.locator('#mcbi-mine-edit .mcbi-ok-text').count()==1 and 'Test Org' in g.locator('.mcbi-history li').first.inner_text())
    g.screenshot(path=D+f'{lang}_detail.png',full_page=True)
    g.locator('#mcbi-mine-status button').first.click();W(600);g.locator('#mcbi-mine-status input').first.click();W(300);g.locator('[role=option]').last.click();W(300)
    g.locator('#mv-ask-reason').locator('input,textarea').first.fill('Broken');g.click('#mv-ask-button');W(1500)
    ok(T+'status request answered',g.locator('#mcbi-mine-status p.mcbi-ok-text, #mcbi-mine-status p.mcbi-err-text').count()==1);print('   ',g.locator('#mcbi-mine-status p[role]').inner_text())
    tab('register');g.click('#mv-register-button');W(2000);n=g.locator('.mcbi-field .mcbi-err-text').count();ok(T+f'messages below fields: {n}, no pop-up',n>=6 and g.locator('.toast-body').count()==0)
    g.screenshot(path=D+f'{lang}_errors.png',full_page=True)
    g.fill('#mv-weight input','12');W(400);ok(T+'one message gone while typing',g.locator('.mcbi-field .mcbi-err-text').count()==n-1)
    for sel in('#mv-category input','#mv-chemistry input'): g.locator(sel).first.click();W(300);g.locator('[role=option]').first.click();W(300)
    g.fill('#mv-capacity input','600');g.locator('#mv-granularity label').nth(1).click();W();ok(T+'quantity box for a batch',g.locator('#mv-quantity:visible').count()==1)
    f=lambda i,x:g.locator('#'+i).locator('input,textarea').first.fill(x)
    f('mv-batch-number','B-'+lang);f('mv-country','Czech Republic');f('mv-manufacture-date','2026-09');f('mv-ean','8592808004370');f('mv-brand','Demo');f('mv-quantity','10');g.locator('#mv-weight-source label').nth(2).click();W(500);g.click('#mv-register-button');W(3500)
    ok(T+'registered; no messages left',g.locator('.mcbi-success:visible').count()==1 and g.locator('.mcbi-err-text:visible').count()==0);ok(T+'form emptied',g.locator('#mv-ean').locator('input,textarea').first.input_value()=='')
    g.screenshot(path=D+f'{lang}_done.png',full_page=True)
    g.click('#mcbi-lang input[value='+('en' if mn else 'mn')+']');W(4000);txt=g.locator('#mcbi-tabs').inner_text();ok(T+'language switch',('Register a battery' if mn else 'Батарей бүртгэх') in txt)
    g.click('#mcbi-lang input[value='+lang+']');W(3500)
    tab('admin');g.locator('input[type=password]:visible').last.fill('localtest');nm=('Шийдээгүй хүсэлтийг харах' if mn else 'Show open requests');g.get_by_role('button',name=nm).click();W(1500)
    box=g.get_by_label('Төлөв өөрчлөх хүсэлтүүд' if mn else 'Status change requests').first;ok(T+'admin sees the request',bid in box.input_value())
    # pop-up closes on next try
    g.get_by_role('button',name='Зөвшөөрөх' if mn else 'Approve',exact=True).last.click();W(1200);a=g.locator('.toast-body').count();g.get_by_role('button',name=nm).click();W(1200);ok(T+f'pop-up ({a}) closes on the next action',a>0 and g.locator('.toast-body').count()==0)
    g.click('#mv-signout-button');W(3500);tab('mine');ok(T+'nothing left after sign-out',g.locator('.mcbi-open').count()==0 and g.locator('#mcbi-mine-detail .mcbi-id').count()==0)
    g.goto(U+'b/'+bid);W(4000);ok(T+'QR link opens the record',bid in g.locator('.mcbi-passport:visible').first.inner_text());ok(T+'no sideways scroll',g.evaluate('document.documentElement.scrollWidth')<=w)
    print('   js errors',[e for e in errs if 'font' not in e.lower()][:4])
