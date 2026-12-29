import asyncio,json,os,threading
from functools import partial
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
from playwright.async_api import async_playwright
ROOT=Path(__file__).resolve().parents[1]
BASE=""
async def main():
 async with async_playwright() as p:
  exe=os.environ.get("CHROMIUM_EXECUTABLE")
  browser=await p.chromium.launch(**({"executable_path":exe} if exe else {}),args=["--no-sandbox"])
  page=await browser.new_page(accept_downloads=True)
  external=[]
  async def route(r):
   if r.request.url.startswith(BASE): await r.continue_()
   else: external.append(r.request.url); await r.abort()
  await page.route("**/*",route)
  await page.goto(BASE)
  cases=[
   ("판매가 19,000원\n배송비 3,000원\n무료 배송은 제공되지 않습니다.\n할인 또는 사은품은 제공되지 않습니다.","19,000원",[]),
   ("판매가 49,000원\n정가 69,000원\n배송비 3,000원\n사은품은 미제공입니다.","49,000원",[]),
   ("배송비 3,000원\n무료 배송은 불가합니다.","",[]),
   ("판매가 19,000원 ~ 25,000원","19,000원 ~ 25,000원",[]),
   ("판매가 19,000원\n판매가 21,000원","",[]),
   ("판매가 19,000원\n10% 할인은 제공하지 않습니다.","19,000원",[]),
   ("판매가 19,000원\n무료 배송으로 보내드립니다.","19,000원",['무료 배송으로 보내드립니다']),
   ("판매가 3만원\n설치비 5천원","30,000원",[]),
   ("월 요금 4만 9,000원\n등록비 12,000원","월 49,000원",[]),
   ("판매가 19,000원 3,000원 배송비 포함","",[]),
   ("판매가 19,000원\n3만원 이상 무료 배송 조건","19,000원",[]),
   ("판매가 3,000원 (제휴카드 적용 시)","",[]),
   ("판매가 19,000원\n신규 고객 10% 할인","19,000원",[]),
   ("월 요금 3,000원부터","월 3,000원부터",[])
  ]
  for i,(txt,price,ben) in enumerate(cases):
   data=await page.evaluate("(text)=>App.ads.analyze({text,rawTitle:'테스트 상품'})",txt)
   assert data["price"]==price,(i,data["price"],price)
   assert data["benefits"]==ben,(i,data["benefits"],ben)
   if "무료 배송은 " in txt or "무료 배송 조건" in txt or "신규 고객" in txt: assert not data["discount"],(i,data["discount"])
   print("PRICE/BEN",i,"PASS",data["price"],json.dumps(data["benefits"],ensure_ascii=False))
  assert await page.evaluate("()=>App.ads.priceShort({price: '월 3,000원부터'})") == "월 3,000원부터"
  print("PRICE label qualifiers PASS")
  # Test legacy product lookup preserves on-disk data until an explicit save
  legacy=await page.evaluate("""()=>{
    const old={id:'old',title:'테스트',text:'판매가 19,000원\\n배송비 3,000원\\n무료 배송은 제공되지 않습니다.',price:'3,000원 ~ 19,000원',benefits:['무료 배송은 제공되지 않습니다.'],cautions:[],keywords:[],forWhom:[],howTo:[],category:'생활·기타'};
    localStorage.setItem('admk1.products',JSON.stringify([old]));
    return [App.ads.products.get('old'),JSON.parse(localStorage.getItem('admk1.products'))[0]];
  }""")
  assert legacy[0]['price']=='19,000원' and legacy[0]['benefits']==[] and legacy[1]['price']=='3,000원 ~ 19,000원'
  print("LEGACY read safety preserves old raw", "PASS")
  # privacy cases; ensure no external calls and cancellation
  dialogs=[]
  async def dismiss(d):
   dialogs.append(d.message);await d.dismiss()
  page.on('dialog',dismiss)
  for u in ["https://example.com/?token=SECRET", "https://user:pass@example.com","https://127.0.0.1/","https://example.com/#secret","https://example.com/"]:
   reason=await page.evaluate("u=>App.ads.readPage(u).then(()=>null,e=>e.message)",u)
   assert reason and not external,(u,reason,external)
  assert len(dialogs)==1,dialogs
  print("PRIVACY no outgoing request on block/cancel", "PASS")
  # public sanitized address with consent may use outgoing proxy, use mocked routes (no network).
  page.remove_listener('dialog',dismiss)
  dialogs.clear()
  async def accept(d):
   dialogs.append(d.message);await d.accept()
  page.on('dialog',accept)
  await page.unroute("**/*",route)
  async def mock(r):
   if r.request.url.startswith(BASE): await r.continue_()
   else:
    external.append(r.request.url)
    await r.fulfill(status=200,content_type="text/plain",body="Markdown Content:\n"+"공개 상품에 대한 테스트 설명입니다. "*15)
  await page.route("**/*",mock)
  out=await page.evaluate("()=>App.ads.readPage('https://example.com/product')")
  assert out["ok"] and len(dialogs)==1 and len(external)==1
  print("PRIVACY consent allows one mock fetch","PASS",external)
  # explicit copy disclaimer selection / output
  await page.goto(BASE+"#/cafe")
  await page.locator("#cf-load").select_option("old")
  await page.locator("#cf-run").click()
  await page.locator("#cf-copybody").click()
  assert "경제적 이해관계" in await page.locator("#toast").inner_text()
  await page.locator("#cf-relationship").select_option("affiliate")
  assert "[제휴 광고]" in await page.locator("#app").inner_text()
  print("CAFE disclosure/unknown-copy blocking","PASS")
  # detail CTA input gate and true link
  await page.goto(BASE+"#/detail"); await page.locator("#dt-name").fill("테스트")
  await page.locator("#dt-down").click()
  assert "구매 링크" in await page.locator("#toast").inner_text()
  await page.locator("#dt-url").fill("https://example.com/p")
  await page.locator("#dt-ship").fill("배송비 3,000원")
  await page.locator("#dt-return").fill("확인된 정책 참조")
  async with page.expect_download() as d: await page.locator("#dt-down").click()
  obj=await d.value
  text=open(await obj.path()).read()
  assert 'href="https://example.com/p"' in text and "배송비 3,000원" in text and "결제 후 2~3일" not in text
  print("DETAIL CTA + input validation","PASS")
  await browser.close()
if __name__ == "__main__":
 server=ThreadingHTTPServer(("127.0.0.1",0),partial(SimpleHTTPRequestHandler,directory=str(ROOT)))
 BASE=f"http://127.0.0.1:{server.server_port}/"
 thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
 try: asyncio.run(main())
 finally: server.shutdown();server.server_close()
