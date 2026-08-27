
from collections import namedtuple
import gzip
import io
import os
import gradio as gr

from . import shared

# with open("./assets/ChuanhuChat.js", "r", encoding="utf-8") as f, \
#     open("./assets/external-scripts.js", "r", encoding="utf-8") as f1:
#     customJS = f.read()
#     externalScripts = f1.read()


def get_html(filename):
    path = os.path.join(shared.chuanhu_path, "web_assets", "html", filename)
    if os.path.exists(path):
        with open(path, encoding="utf8") as file:
            return file.read()
    return ""

def webpath(fn):
    if fn.startswith(shared.assets_path):
        web_path = os.path.relpath(fn, shared.chuanhu_path).replace('\\', '/')
    else:
        web_path = os.path.abspath(fn)
    return f'file={web_path}?{os.path.getmtime(fn)}'

ScriptFile = namedtuple("ScriptFile", ["basedir", "filename", "path"])

_merged_js = {}

def merged_javascript():
    """All custom scripts concatenated (in the same sorted order they were
    previously loaded in) so boot pays one request instead of one per file."""
    if not _merged_js:
        import hashlib
        parts = []
        for script in list_scripts("javascript", ".js"):
            with open(script.path, encoding="utf8") as file:
                parts.append(f"// source: {script.filename}\n" + file.read())
        body = "\n;\n".join(parts).encode("utf8")
        _merged_js["body"] = body
        _merged_js["etag"] = hashlib.md5(body).hexdigest()
    return _merged_js


def javascript_html():
    merged = merged_javascript()
    # Deferred: parsing (and first paint) no longer waits on the script, and
    # it still executes before DOMContentLoaded, which is what the custom
    # scripts key their initialization on.
    head = f'<script type="text/javascript" src="/chuanhu-boot.js?{merged["etag"]}" defer></script>\n'
    for script in list_scripts("javascript", ".mjs"):
        head += f'<script type="module" src="{webpath(script.path)}"></script>\n'
    return head

def css_html():
    # Inline the shared stylesheets so first paint does not wait on one CSS
    # round trip per file (all url() references inside them are data URIs).
    head = ""
    for cssfile in list_scripts("stylesheet", ".css"):
        with open(cssfile.path, encoding="utf8") as file:
            head += f'<style data-source="{cssfile.filename}">{file.read()}</style>'
    return head


def externalize_config(body):
    """Strip the inlined boot config so the client fetches it from the config
    endpoint instead: the document shrinks by hundreds of KB and parses long
    before the app needs the config. Only safe when auth is off, because the
    config endpoint requires a session once auth is enabled."""
    import re
    try:
        from .config import authflag
    except Exception:
        return body
    if authflag:
        return body
    return re.sub(rb'<script>window\.gradio_config = .*?</script>', b'', body, count=1, flags=re.S)


_entry_css_cache = {}

def inline_entry_css(body):
    """Replace the render-blocking entry stylesheet link with its contents."""
    import re
    match = re.search(rb'<link rel="stylesheet"[^>]*href="\./(assets/[^"]+\.css)"[^>]*>', body)
    if not match:
        return body
    rel = match.group(1).decode("utf8")
    tag = _entry_css_cache.get(rel)
    if tag is None:
        path = os.path.join(os.path.dirname(gr.__file__), "templates", "frontend", *rel.split("/"))
        try:
            with open(path, "rb") as file:
                tag = b"<style>" + file.read() + b"</style>"
        except OSError:
            tag = match.group(0)
        _entry_css_cache[rel] = tag
    return body.replace(match.group(0), tag, 1)

def list_scripts(scriptdirname, extension):
    scripts_list = []
    scripts_dir = os.path.join(shared.chuanhu_path, "web_assets", scriptdirname)
    if os.path.exists(scripts_dir):
        for filename in sorted(os.listdir(scripts_dir)):
            scripts_list.append(ScriptFile(shared.assets_path, filename, os.path.join(scripts_dir, filename)))
    scripts_list = [x for x in scripts_list if os.path.splitext(x.path)[1].lower() == extension and os.path.isfile(x.path)]
    return scripts_list


def boot_shell_html():
    """A static copy of the chatbot placeholder header, painted from the HTML
    document itself so the largest text is on screen long before the app
    bundle mounts. Removed as soon as the app renders."""
    slogan, logo = "", ""
    try:
        from .presets import MODEL_METADATA, MODELS, DEFAULT_MODEL
        placeholder = MODEL_METADATA.get(MODELS[DEFAULT_MODEL], {}).get("placeholder", {})
        slogan = placeholder.get("slogan", "") or ""
        logo = placeholder.get("logo", "") or ""
    except Exception:
        return ""
    if not slogan:
        return ""
    img = (
        f'<img src="/{logo}" alt="" style="width:72px;height:72px;margin:20px auto;border-radius:8px;display:block;" />'
        if logo else ""
    )
    return (
        '<style>#boot-shell{position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;'
        'background:var(--bg,#fff);color:var(--col,#1f2937);}'
        '@media (prefers-color-scheme: dark){#boot-shell{background:var(--bg-dark,#0b0f19);color:var(--col-dark,#f3f4f6);}}'
        '#boot-shell h1{font-size:1.7em;font-weight:600;text-align:center;margin:20px;'
        "font-family:'Montserrat',ui-sans-serif,system-ui,sans-serif;}</style>"
        f'<div id="boot-shell"><div style="text-align:center;">{img}<h1>{slogan}</h1></div></div>'
        '<script>(function(){var s=document.getElementById("boot-shell");if(!s)return;'
        'function rm(){if(s&&s.parentNode){s.parentNode.removeChild(s);}s=null;}'
        'function deferRm(){requestAnimationFrame(function(){requestAnimationFrame(rm);});}'
        'var a=document.querySelector("gradio-app");'
        'if(a){a.addEventListener("render",deferRm);}'
        'var mo=new MutationObserver(function(){'
        'if(document.querySelector("#chatbot-placeholder-pl,#chuanhu-chatbot,.gradio-container .form")){mo.disconnect();deferRm();}});'
        'mo.observe(a||document.body,{childList:true,subtree:true});'
        'setTimeout(rm,20000);})();</script>'
    )


def reload_javascript():
    js = javascript_html()
    js += '<script async type="module" src="https://cdnjs.cloudflare.com/ajax/libs/marked/15.0.6/marked.min.js"></script>'
    # Third-party stylesheets load without blocking first paint: neither the
    # spinner nor the lightbox is needed before the app renders.
    js += '<script async type="module" src="https://cdnjs.cloudflare.com/ajax/libs/spin.js/4.1.2/spin.min.js"></script><link type="text/css" href="https://cdnjs.cloudflare.com/ajax/libs/spin.js/4.1.2/spin.min.css" rel="stylesheet" media="print" onload="this.media=\'all\'" />'
    js += '<script async src="https://cdnjs.cloudflare.com/ajax/libs/fancyapps-ui/5.0.36/fancybox/fancybox.umd.js"></script><link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/fancyapps-ui/5.0.36/fancybox/fancybox.min.css" media="print" onload="this.media=\'all\'" />'
    
    meta = """
        <meta name="apple-mobile-web-app-title" content="川虎 Chat">
        <meta name="apple-mobile-web-app-capable" content="yes">
        <meta name="mobile-web-app-capable" content="yes">
        <meta name="application-name" content="川虎 Chat">
        <meta name='viewport' content='width=device-width, initial-scale=1.0, user-scalable=no, viewport-fit=cover'>
        <meta name="theme-color" content="#ffffff">

        <link rel="apple-touch-icon-precomposed" href="/file=web_assets/icon/mask-icon-512.png" crossorigin="use-credentials">
        <link rel="apple-touch-icon" href="/file=web_assets/icon/mask-icon-512.png" crossorigin="use-credentials">
        
        <link rel="manifest" href="/file=web_assets/manifest.json" crossorigin="use-credentials">
    """
    css = css_html()
    boot_shell = boot_shell_html()

    def template_response(*args, **kwargs):
        res = GradioTemplateResponseOriginal(*args, **kwargs)
        res.body = externalize_config(res.body)
        res.body = inline_entry_css(res.body)
        res.body = res.body.replace(b'</head>', f'{meta}{js}</head>'.encode("utf8"))
        # res.body = res.body.replace(b'</head>', f'{js}</head>'.encode("utf8"))
        res.body = res.body.replace(b'</body>', f'{boot_shell}{css}</body>'.encode("utf8"))
        res.init_headers()
        # Short freshness window: repeat visits within a minute reuse the
        # cached document without a revalidation round trip. Set after
        # init_headers(), which rebuilds the header list.
        res.headers["Cache-Control"] = "private, max-age=60"
        return res

    gr.routes.templates.TemplateResponse = template_response

GradioTemplateResponseOriginal = gr.routes.templates.TemplateResponse


try:
    import brotli
except ImportError:
    brotli = None

COMPRESSIBLE_TYPES = (
    "text/html",
    "text/css",
    "text/javascript",
    "application/javascript",
    "application/json",
    "application/manifest+json",
    "image/svg+xml",
    "text/plain",
)
COMPRESS_MIN_SIZE = 500
COMPRESS_MAX_SIZE = 10 * 1024 * 1024
# Compressed bytes for immutable static assets, keyed by (path, etag, codec),
# so each file is compressed once per content version instead of per request.
_gzip_cache = {}
_GZIP_CACHE_MAX_ENTRIES = 512


def _compress(body, codec, cacheable):
    if codec == "br":
        # Densest setting for reusable static bytes; a faster quality for
        # dynamic responses compressed on every request.
        return brotli.compress(body, quality=11 if cacheable else 5)
    buf = io.BytesIO()
    with gzip.GzipFile(mode="wb", fileobj=buf, compresslevel=9, mtime=0) as f:
        f.write(body)
    return buf.getvalue()


class GzipCompressionMiddleware:
    """Compress compressible responses, preferring the densest codec the
    client supports (brotli over gzip). Streaming responses (SSE) are passed
    through untouched so chat streaming latency is unaffected."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        req_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        accept_encoding = req_headers.get("accept-encoding", "")
        if brotli is not None and "br" in accept_encoding:
            codec = "br"
        elif "gzip" in accept_encoding:
            codec = "gzip"
        else:
            codec = None
        if codec is None or "range" in req_headers:
            return await self.app(scope, receive, send)

        start_message = None
        body_chunks = []
        buffering = False
        passthrough = False
        started_passthrough = False
        cache_key = None

        def headers_of(message):
            return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message.get("headers", [])}

        async def send_wrapper(message):
            nonlocal start_message, buffering, passthrough, started_passthrough, cache_key
            if message["type"] == "http.response.start":
                start_message = message
                headers = headers_of(message)
                ctype = headers.get("content-type", "").split(";")[0].strip()
                clen = headers.get("content-length")
                too_big = clen is not None and int(clen) > COMPRESS_MAX_SIZE
                too_small = clen is not None and int(clen) < COMPRESS_MIN_SIZE
                if (
                    message.get("status", 200) != 200
                    or "content-encoding" in headers
                    or ctype not in COMPRESSIBLE_TYPES
                    or too_big
                    or too_small
                ):
                    passthrough = True
                    return
                etag = headers.get("etag")
                if etag:
                    cache_key = (scope.get("path", ""), etag, codec)
                    cached = _gzip_cache.get(cache_key)
                    if cached is not None:
                        await self._send_compressed(send, start_message, cached, codec)
                        passthrough = True
                        started_passthrough = True
                        return
                buffering = True
                return
            if message["type"] == "http.response.body":
                if passthrough:
                    if not started_passthrough:
                        started_passthrough = True
                        await send(start_message)
                    await send(message)
                    return
                body_chunks.append(message.get("body", b""))
                if message.get("more_body"):
                    if sum(len(c) for c in body_chunks) > COMPRESS_MAX_SIZE:
                        # Too large to buffer: fall back to passing it through.
                        passthrough = True
                        started_passthrough = True
                        await send(start_message)
                        for chunk in body_chunks[:-1]:
                            await send({"type": "http.response.body", "body": chunk, "more_body": True})
                        await send(message)
                    return
                body = b"".join(body_chunks)
                compressed = _compress(body, codec, cache_key is not None)
                if len(compressed) >= len(body):
                    await send(start_message)
                    await send({"type": "http.response.body", "body": body})
                    return
                if cache_key is not None and len(_gzip_cache) < _GZIP_CACHE_MAX_ENTRIES:
                    _gzip_cache[cache_key] = compressed
                await self._send_compressed(send, start_message, compressed, codec)
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)

    @staticmethod
    async def _send_compressed(send, start_message, compressed, codec):
        headers = [
            (k, v)
            for k, v in start_message.get("headers", [])
            if k.decode("latin-1").lower() not in ("content-length", "content-encoding", "vary")
        ]
        headers.append((b"content-encoding", codec.encode("latin-1")))
        headers.append((b"content-length", str(len(compressed)).encode("latin-1")))
        headers.append((b"vary", b"Accept-Encoding"))
        await send({"type": "http.response.start", "status": start_message.get("status", 200), "headers": headers})
        await send({"type": "http.response.body", "body": compressed})


def setup_http_compression():
    """Register the compression middleware on the FastAPI app gradio creates."""
    original_create_app = gr.routes.App.create_app

    def create_app_with_compression(*args, **kwargs):
        from starlette.responses import Response

        app = original_create_app(*args, **kwargs)

        @app.get("/chuanhu-boot.js")
        async def chuanhu_boot_js():
            merged = merged_javascript()
            return Response(
                content=merged["body"],
                media_type="text/javascript",
                headers={"etag": f'"{merged["etag"]}"'},
            )

        app.add_middleware(GzipCompressionMiddleware)
        return app

    gr.routes.App.create_app = staticmethod(create_app_with_compression)