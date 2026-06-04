"""把 data/<課程>/考試總整理.md 轉成 PDF。

無 pandoc/wkhtmltopdf → 走「HTML（marked + KaTeX 渲染公式/Markdown）→ Microsoft Edge headless
列印成 PDF」。圖用 handout_assets/ 相對路徑（與 MD/HTML 同資料夾），CJK 用系統字型。

用法：
  python manage.py handout_pdf 生管教材
  python manage.py handout_pdf 生管教材 --budget 120000   # JS 渲染等待上限(ms)，大檔調高
"""

import subprocess
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

HTML_TPL = r"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<title>考試總整理</title>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.0/marked.min.js"></script>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"></script>
<style>
  body{font-family:"Microsoft JhengHei","PMingLiU",system-ui,sans-serif;line-height:1.65;
       max-width:1000px;margin:0 auto;padding:16px 24px;color:#1f2328;font-size:15px}
  #md img{max-width:100%;height:auto}
  h1{border-bottom:2px solid #bbb;padding-bottom:4px;page-break-before:always;margin-top:0}
  h1:first-of-type{page-break-before:avoid}
  h2{border-bottom:1px solid #e3e6ea;padding-bottom:2px;margin-top:22px}
  h2,h3,h4,img,figure,table,blockquote,pre{page-break-inside:avoid}
  table{border-collapse:collapse;margin:6px 0}
  td,th{border:1px solid #ccc;padding:3px 8px}
  blockquote{border-left:3px solid #ddd;margin:6px 0;padding:2px 12px;color:#6b7280;background:#fafafa}
  code{background:#eef0f3;padding:1px 5px;border-radius:5px;font-size:.92em}
  em{color:#555}
  @page{margin:14mm}
</style></head>
<body><div id="md"></div>
<script id="mdsrc" type="text/plain">{{MD}}</script>
<script>
(function(){
  function go(){
    if(!window.marked||!window.renderMathInElement){return setTimeout(go,120);}
    var raw=document.getElementById('mdsrc').textContent;
    var math=[];
    raw=raw.replace(/\$\$[\s\S]+?\$\$/g,function(m){math.push(m);return '@@KM'+(math.length-1)+'@@';});
    raw=raw.replace(/\$[^\$\n]+?\$/g,function(m){math.push(m);return '@@KM'+(math.length-1)+'@@';});
    var html=marked.parse(raw);
    html=html.replace(/@@KM(\d+)@@/g,function(_,i){return math[i];});
    var el=document.getElementById('md'); el.innerHTML=html;
    renderMathInElement(el,{delimiters:[{left:"$$",right:"$$",display:true},{left:"$",right:"$",display:false}],throwOnError:false});
    window.__rendered=true;
  }
  go();
})();
</script></body></html>
"""


class Command(BaseCommand):
    help = "考試總整理.md → PDF（Edge headless 列印，含公式與圖）。"

    def add_arguments(self, parser):
        parser.add_argument("course", help="課程名")
        parser.add_argument("--md", default=None, help="MD 路徑（預設 data/<課程>/考試總整理.md）")
        parser.add_argument("--budget", type=int, default=90000, help="等待 JS 渲染上限(ms)")

    def handle(self, *args, **opts):
        course = opts["course"]
        md_path = Path(opts["md"]) if opts["md"] else Path(settings.BASE_DIR) / "data" / course / "考試總整理.md"
        if not md_path.exists():
            raise CommandError(f"找不到 {md_path}（先跑 export_handout）。")
        edge = next((e for e in EDGE_CANDIDATES if Path(e).exists()), None)
        if not edge:
            raise CommandError("找不到 Microsoft Edge。")

        md = md_path.read_text(encoding="utf-8").replace("</script>", "<\\/script>")
        html_path = md_path.with_suffix(".html")
        html_path.write_text(HTML_TPL.replace("{{MD}}", md), encoding="utf-8")
        pdf_path = md_path.with_suffix(".pdf")
        if pdf_path.exists():
            try:
                pdf_path.unlink()
            except OSError:
                pass

        cmd = [edge, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
               f"--print-to-pdf={pdf_path}", f"--virtual-time-budget={opts['budget']}",
               html_path.as_uri()]
        self.stdout.write("Edge headless 列印中…（大檔約 1–2 分鐘）")
        try:
            subprocess.run(cmd, timeout=600, capture_output=True)
        except subprocess.TimeoutExpired:
            raise CommandError("Edge 列印逾時。")
        if pdf_path.exists() and pdf_path.stat().st_size > 0:
            self.stdout.write(self.style.SUCCESS(f"已輸出 {pdf_path}（{pdf_path.stat().st_size // 1024} KB）"))
        else:
            raise CommandError("Edge 未產生 PDF。可改用 --headless（舊模式）或確認 Edge 可用。")
