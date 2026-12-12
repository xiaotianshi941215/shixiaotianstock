#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针：确认 GitHub Actions runner 能否直连东方财富接口。
只打印连通性与返回样例，不写任何数据。用完即删。"""
import time
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

CASES = [
    ("push2 板块列表 m:90 t:2",
     "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=1&np=1&fltt=2&invt=2"
     "&fid=f3&fs=m:90+t:2&fields=f12,f14,f3"),
    ("push2 概念列表 m:90 t:3",
     "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=1&np=1&fltt=2&invt=2"
     "&fid=f3&fs=m:90+t:3&fields=f12,f14,f3"),
    ("push2his 板块日K 90.BK1036",
     "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=90.BK1036"
     "&klt=101&fqt=1&lmt=20&fields1=f1,f2,f3&fields2=f51,f53"),
    ("push2 指数 ulist",
     "https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2"
     "&secids=1.000001,0.399001,0.399006&fields=f2,f3,f12,f14"),
    ("push2delay 备用域名",
     "https://push2delay.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=1&np=1&fltt=2&invt=2"
     "&fid=f3&fs=m:90+t:2&fields=f12,f14,f3"),
    ("82.push2 备用域名",
     "https://82.push2.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=1&np=1&fltt=2&invt=2"
     "&fid=f3&fs=m:90+t:2&fields=f12,f14,f3"),
    ("对照：同花顺现用源",
     "https://d.10jqka.com.cn/v6/line/48_881121/01/last.js"),
]

for name, url in CASES:
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Referer": "https://quote.eastmoney.com/"})
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read()
        dt = (time.time() - t0) * 1000
        print("[OK  ] %-28s %dms  %d bytes  %s" % (name, dt, len(body),
              body[:220].decode("utf-8", "ignore").replace("\n", " ")))
    except Exception as e:
        dt = (time.time() - t0) * 1000
        print("[FAIL] %-28s %dms  %s: %s" % (name, dt, type(e).__name__, e))

print("PROBE_DONE")
